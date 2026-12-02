"""Durable hook composition (DE22, Pi 1.5.0 ``HookRunner`` and ``HookApi``).

A built-in task phase asks the hooks of the selected extensions in extension
order (:func:`~.agent.agent_hooks`). Each handler is called with its hook's
arguments, a :class:`HookApi` and the phase's :class:`TaskContext`; a
handler may be a function or a coroutine function. Composition follows Pi
``hooks.each``:

* A handler that raises is reported with its extension's name and the next
  one runs, except while the invocation is cancelled: then the error
  propagates and ends the phase, so a cancelled phase commits nothing a hook
  decided (cancel propagates). ``asyncio.CancelledError`` always propagates.
* What a value means is the hook's own rule (the first ``block`` of
  ``beforeTool`` wins, each ``afterTool`` replaces the result, ...); the
  phase passes a closure that composes it.

Hooks run off the Session line. A hook's decisions are kept only by the
commit that consumes them, so a crash before that commit runs every hook of
the phase again (replay before the consuming commit). A value a rerun must
reproduce belongs in a first-writer memo (:meth:`HookApi.memo`), which the
task and its hooks share and which survives the crash. Hooks are not
exactly-once: an effect a hook causes outside the Session happens again on
replay unless the hook guards it itself (see ``docs/durable-hooks.md``).

Only hook names native adapted (:data:`ADAPTED_HOOKS`) run. A selected
extension whose handlers for a built-in task are not a mapping of exact hook
names to callables, or that names a hook native does not run durably, makes
the phase refuse (:class:`UnadaptedHook`) before it does anything else, so an
unadapted hook never silently runs or is silently skipped in durable
execution or recovery.
"""

from __future__ import annotations

import asyncio
import inspect
import weakref
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from .agent import Agent, agent_hooks
from .codec import OwnedJson
from .records import OMITTED, EntryRecord
from .scheduler import UnsupportedTaskExecution
from .storage import Cursor, Page

if TYPE_CHECKING:
    from .generation_agent import AgentSource
    from .scheduler import TaskContext, TaskRuntime
    from .tasks import Task

# Every hook Pi 1.5 defines for a built-in task (``types.ts``).
PI_HOOKS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "pi.generation": frozenset(
            {
                "beforeRequest",
                "beforeProviderRequest",
                "afterResponse",
                "onYield",
                "afterTools",
                "afterRun",
            }
        ),
        "pi.tool": frozenset({"beforeTool", "afterTool"}),
        "pi.compaction": frozenset({"beforeCompact"}),
    }
)
# The hooks native runs durably. Any other selected hook refuses the phase.
# A name joins this table in the slice that wires it into its task.
ADAPTED_HOOKS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "pi.generation": frozenset({"beforeProviderRequest"}),
        "pi.tool": frozenset({"beforeTool", "afterTool"}),
    }
)

Report = Callable[[BaseException, str | None], None]


class UnadaptedHook(UnsupportedTaskExecution):
    """A selected hook native cannot run durably; the phase refuses."""


@dataclass(frozen=True, slots=True)
class SelectedHooks:
    """One extension's handlers for one built-in task, checked."""

    extension: str
    handlers: Mapping[str, Callable[..., Any]]


def select_hooks(agent: Agent[Any], task_name: str) -> tuple[SelectedHooks, ...]:
    """The selected extensions' handlers for a built-in task, checked.

    Raises :class:`UnadaptedHook` when one is not a mapping of exact hook
    names to callables, or, for a built-in task, names a hook native does not
    run durably. An extension task defines and invokes its own hooks, so any
    name is accepted for it.
    """

    adapted = ADAPTED_HOOKS.get(task_name, frozenset())
    selected = []
    for extension, handlers in agent_hooks(agent, task_name):
        if type(handlers) not in (dict, MappingProxyType) or any(
            type(name) is not str or not callable(handler)
            for name, handler in handlers.items()  # type: ignore[attr-defined]
        ):
            raise UnadaptedHook(
                f"Hooks of extension {extension} for {task_name} must map hook "
                "names to callables"
            )
        owned = dict(handlers)  # type: ignore[call-overload]
        if not owned:
            continue  # selects no handler
        for name in owned:
            # An extension task's hooks are its own contract, invoked by it.
            if task_name in PI_HOOKS and name not in adapted:
                known = name in PI_HOOKS.get(task_name, frozenset())
                raise UnadaptedHook(
                    f"Hook {name} of extension {extension} for {task_name} "
                    + (
                        "is not adapted to durable execution"
                        if known
                        else "is not a hook of this task"
                    )
                )
        selected.append(SelectedHooks(extension, MappingProxyType(owned)))
    return tuple(selected)


@dataclass(frozen=True, slots=True)
class ToolHookCall:
    """A model call as tool hooks see it (Pi ``ToolHookCall``).

    ``id`` is the provider's call ID and ``arguments`` the arguments the
    call runs with (for ``invalid_arguments``, what the model sent: the
    parsed JSON value, or the raw text when it is not JSON). ``code`` tells
    ``afterTool`` the results the Harness wrote itself apart (native: Pi
    carries the code in the result): ``invalid_arguments``, ``blocked``,
    ``interrupted`` or ``restart_limit``; ``None`` for a result the tool
    returned, its failures included.
    """

    id: str
    name: str
    arguments: object
    code: str | None = None


class HookCancelled(RuntimeError):
    """A handler raised ``CancelledError`` although its asyncio task was
    not cancelled. It counts as the handler's error, so it cannot escape
    the phase as a Session failure (an abort still finishes)."""


def hook_cancelled(error: asyncio.CancelledError) -> HookCancelled:
    """``error`` as a handler error; re-raises a real task cancellation."""
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise error
    return HookCancelled("A hook raised CancelledError")


class HookApi:
    """What a hook may use (Pi ``HookApi``): committed reads and the asking
    task's first-writer memos, which hooks and the task share.

    Reads run off the Session line, so they see what is committed when they
    run; a hook rerun after a crash may see more. There is no context read
    (bridge U48): ``entry`` and ``entries`` return raw history.
    """

    def __init__(self, runtime: TaskRuntime) -> None:
        self._runtime = runtime

    @property
    def task_id(self) -> int:
        return self._runtime.task_id

    @property
    def conversation_id(self) -> int:
        return self._runtime.conversation_id

    async def memo(self, name: str, candidate: object = OMITTED) -> object:
        """The task's memo ``name``; with ``candidate`` the first writer
        wins and every caller gets the stored value. Without one, ``None``
        when no memo is stored."""
        value = await self._runtime.memo(name, candidate)
        return None if value is OMITTED else value

    async def entry(self, id: int) -> EntryRecord | None:
        """The committed entry ``id`` if the task's conversation sees it."""
        if type(id) is not int or id < 1:
            raise TypeError("Hook entry reads take a positive entry id")
        page = await self._runtime.entries({"minEntryId": id, "maxEntryId": id}, 1)
        return page.items[0] if page.items else None

    async def entries(
        self, query: object, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]:
        """Raw history of the task's conversation (``TaskRuntime.entries``)."""
        return await self._runtime.entries(query, limit, cursor)


class HookRunner:
    """Pi ``hooks.each`` over the checked handlers of one phase."""

    def __init__(
        self,
        runtime: TaskRuntime,
        context: TaskContext,
        selected: tuple[SelectedHooks, ...],
        report: Report,
    ) -> None:
        self._context = context
        self._selected = selected
        self._report = report
        self.api = HookApi(runtime)

    def __bool__(self) -> bool:
        return bool(self._selected)

    @property
    def cancelled(self) -> bool:
        return self._context.signal.cancelled

    def has(self, name: str) -> bool:
        return any(name in hooks.handlers for hooks in self._selected)

    async def each(
        self,
        name: str,
        invoke: Callable[[Callable[..., Any]], object | Awaitable[object]],
    ) -> None:
        """Call ``invoke`` with each selected handler of ``name`` in order.

        A raising ``invoke`` is reported with its extension and the next
        handler runs; while the invocation is cancelled the error
        propagates instead.
        """

        for hooks in self._selected:
            handler = hooks.handlers.get(name)
            if handler is None:
                continue
            try:
                try:
                    value = invoke(handler)
                    while inspect.isawaitable(value):
                        value = await value
                except asyncio.CancelledError as cancelled:
                    raise hook_cancelled(cancelled) from cancelled
            except Exception as error:  # noqa: BLE001 - reported, the next hook runs
                if self._context.signal.cancelled:
                    raise
                try:
                    self._report(error, hooks.extension)
                except Exception:  # noqa: BLE001 - a failing report sink never fails the task
                    pass

    async def call(self, handler: Callable[..., Any], *args: object) -> object:
        """Call one handler with ``args``, the api and the context."""
        value = handler(*args, self.api, self._context)
        while inspect.isawaitable(value):
            value = await value
        return value


async def phase_hooks(
    source: AgentSource | None,
    runtime: TaskRuntime,
    context: TaskContext,
    task_name: str,
) -> HookRunner:
    """Resolve the conversation's agent for one phase and check its hooks.

    The registry snapshot and settings are taken once, and ``pi.agent`` is
    read in one commit that writes nothing. Without an agent source no hook
    runs. Raises :class:`UnadaptedHook` before the phase does anything else.
    """

    from .agent import AGENT_DOC, resolve_agent
    from .generation_agent import phase_snapshot

    if source is None:
        return HookRunner(runtime, context, (), _ignore)

    def report(error: BaseException, extension: str | None) -> None:
        try:
            source.report(error, extension)
        except Exception:  # noqa: BLE001 - a failing report sink never fails the task
            return

    inputs = phase_snapshot(source)
    state: list[Any] = []

    async def read(tx: Any, _current: object) -> None:
        state.append((await tx.doc(AGENT_DOC)).snapshot().thaw())

    await runtime.commit(read)
    agent = resolve_agent(state[0], inputs.registry, inputs.settings, report)
    return HookRunner(runtime, context, select_hooks(agent, task_name), report)


@dataclass(frozen=True, slots=True)
class _Bound:
    """What identifies a definition that reads an agent source. The abort
    callback keys it and is held weakly, so the entry ends with it."""

    source: AgentSource
    abort: weakref.ref[Callable[..., Any]]
    # Name, version, phase names in order and support as durable JSON, so
    # values Python calls equal (``1.0`` and ``True``) still differ.
    data: OwnedJson
    initial: Callable[..., Any]
    phases: tuple[Callable[..., Any], ...]
    migrate: Callable[..., Any] | None


# The agent source of a built-in task definition, keyed by its abort
# callable: a published definition keeps its callbacks' identity (the
# scheduler captures a copy of the definition, not the object), so the
# definition the scheduler runs is recognised by its exact callbacks.
_DEFINITIONS: weakref.WeakKeyDictionary[Callable[..., Any], _Bound] = (
    weakref.WeakKeyDictionary()
)
# Every callback of a definition bound to a source, so a definition that
# reuses one of them without matching exactly is refused, not hook-free.
_CALLBACKS: weakref.WeakSet[Callable[..., Any]] = weakref.WeakSet()


def _support_tree(task: Task[Any, Any, Any]) -> object:
    return None if task.support is None else task.support.to_tree()


def _data(task: Task[Any, Any, Any]) -> OwnedJson:
    return OwnedJson(
        {
            "name": task.name,
            "version": task.version,
            "phases": list(task.phases),
            "support": _support_tree(task),
        }
    )


def bind_definition(task: Task[Any, Any, Any], source: AgentSource) -> None:
    """Record that the definition ``task`` reads ``source``."""
    _DEFINITIONS[task.abort] = _Bound(
        source,
        weakref.ref(task.abort),
        _data(task),
        task.initial,
        tuple(task.phases.values()),
        task.migrate,
    )
    for callback in (*task.phases.values(), task.abort):
        _CALLBACKS.add(callback)


def _bound_to(task: Task[Any, Any, Any]) -> _Bound | None:
    try:
        return _DEFINITIONS.get(task.abort)
    except TypeError:  # not weakly referenceable or hashable
        return None


def _known(callback: Callable[..., Any]) -> bool:
    try:
        return callback in _CALLBACKS
    except TypeError:  # not weakly referenceable or hashable
        return False


def active_source(runtime: TaskRuntime, task_name: str) -> AgentSource | None:
    """The agent source of the definition the scheduler runs for
    ``task_name`` now, or ``None`` when it reads no agent.

    The source is found only for the exact definition that was bound to it:
    the same name, version, initial, phase map (names, order and callables),
    abort, migration and support descriptor. Raises :class:`UnadaptedHook`
    when the running definition is not such an exact match but says it reads
    an agent (its support descriptor) or reuses any callback of a bound
    definition, so a wrapped, spliced or edited definition never silently
    drops or borrows hooks.
    """
    from .task_values import identity

    scheduler = runtime._scheduler
    with scheduler._guard:
        generation = scheduler._definition_generation
    binding = generation.bindings.get(identity(task_name))
    if binding is None:
        return None
    task = binding.captured
    bound = _bound_to(task)
    phases = tuple(task.phases.values())
    if (
        bound is not None
        and bound.abort() is task.abort
        and bound.initial is task.initial
        and bound.migrate is task.migrate
        and len(bound.phases) == len(phases)
        and all(a is b for a, b in zip(bound.phases, phases, strict=True))
        and bound.data == _data(task)
    ):
        return bound.source
    support = _support_tree(task)
    if (
        bound is not None
        or any(_known(callback) for callback in (*task.phases.values(), task.abort))
        or (type(support) is dict and support.get("agent") is True)
    ):
        raise UnadaptedHook(
            f"The running {task_name} reads an agent whose source cannot be found"
        )
    return None


def _ignore(_error: BaseException, _extension: str | None) -> None:
    return None
