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
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from pipy_harness.exit_signals import TerminationExit

from .agent import Agent, agent_hooks, extension_hooks
from .generation_transport import WorkerExit, exit_text
from .records import OMITTED, EntryRecord
from .scheduler import UnsupportedTaskExecution
from .signals import SignalState, SignalToken
from .storage import Cursor, Page

if TYPE_CHECKING:
    from .generation_agent import AgentSource
    from .registry import Extension
    from .scheduler import TaskContext, TaskRuntime

# Every hook Pi defines for a built-in task (``types.ts``): 1.5's, and 1.11's
# ``onRunEnd``.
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
                "onRunEnd",
            }
        ),
        "pi.tool": frozenset({"beforeTool", "afterTool"}),
        "pi.compaction": frozenset({"beforeCompact"}),
    }
)
# The hooks native runs durably. Any other selected hook refuses the phase.
# A name joins this table in the slice that wires it into its task. Two are
# native, not Pi's (DE44ze, the ordinary routes' provider-request events):
# ``prepareRequest`` (``pi.generation``) decides the request a prepare
# commits, ``providerHeaders`` (``pi.generation``, ``pi.compaction``) gives
# the header callback each HTTP request runs (``generation_request``). No phase
# runs ``onRunEnd``: the scheduler calls it once a run's end is stored
# (``run_ends``).
ADAPTED_HOOKS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "pi.generation": frozenset(
            {
                "beforeProviderRequest",
                "onYield",
                "afterTools",
                "afterRun",
                "onRunEnd",
                "prepareRequest",
                "providerHeaders",
            }
        ),
        "pi.tool": frozenset({"beforeTool", "afterTool"}),
        "pi.compaction": frozenset({"beforeCompact", "providerHeaders"}),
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

    return _checked(agent_hooks(agent, task_name), task_name)


def _checked(
    found: list[tuple[str, object]], task_name: str
) -> tuple[SelectedHooks, ...]:
    adapted = ADAPTED_HOOKS.get(task_name, frozenset())
    selected = []
    for extension, handlers in found:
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
class ToolHookParent:
    """The call that made a nested call (Pi ``ToolHookCall.parent``): the
    calling tool task and its call ID (DE24e1)."""

    task_id: int
    call_id: str


@dataclass(frozen=True, slots=True)
class ToolHookCall:
    """A model call as tool hooks see it (Pi ``ToolHookCall``).

    ``id`` is the provider's call ID and ``arguments`` the arguments the
    call runs with (for ``invalid_arguments``, what the model sent: the
    parsed JSON value, or the raw text when it is not JSON). ``code`` tells
    ``afterTool`` the results the Harness wrote itself apart (native: Pi
    carries the code in the result): ``tool_unavailable``,
    ``invalid_arguments``, ``blocked``, ``invalid_park``, ``interrupted`` or
    ``restart_limit``; ``None`` for a result the tool returned, its failures
    included. ``parent`` is the calling tool's call for a nested call,
    ``None`` for a model-issued one. ``message`` is the message of the
    Harness's diagnostic for ``tool_unavailable``, ``invalid_arguments``,
    ``blocked`` and ``invalid_park``, whose results have no output (Pi's result carries it in
    ``diagnostics``, DE24e2d), while that diagnostic applies: after a hook
    that made the result a success it is ``None`` (``code`` still names
    the Harness's result); ``None`` otherwise. ``started`` (native, Pi's
    result does not say it) tells an abort's result whether the call's
    intent had committed, so its ``beforeTool`` hooks had let it run
    (DE44v: the ordinary ``tool_result`` hooks see only such calls);
    ``None`` for every result that is not an abort's.
    """

    id: str
    name: str
    arguments: object
    code: str | None = None
    parent: ToolHookParent | None = None
    message: str | None = None
    started: bool | None = None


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

    async def read_signal(self, token: SignalToken, key: str) -> SignalState | None:
        """A signal key's committed state in the asking task (Pi 1.6), such
        as the answer a ``beforeTool`` gate slept on."""
        return await self._runtime.read_signal(token, key)

    def now(self) -> float:
        """The scheduler's clock, in milliseconds."""
        return self._runtime.now()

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
        registry: Any = None,
        agent: Agent[Any] | None = None,
    ) -> None:
        self._context = context
        self._selected = selected
        self._report = report
        self.api = HookApi(runtime)
        # The phase's registry snapshot (``afterRun`` creates its tasks from it).
        self.registry = registry
        # The phase's resolved agent, which a tool task resolves its call
        # against (DE24e1); ``None`` without an agent source.
        self.agent = agent
        # The calling tool's call, which a nested call's hooks see (DE24e1).
        self.parent: ToolHookParent | None = None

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
                self._report(error, hooks.extension)

    async def call(self, handler: Callable[..., Any], *args: object) -> object:
        """Call one handler with ``args``, the api and the context. Its
        ``sys.exit()`` is an error like any other: it would end the loop."""
        try:
            value = handler(*args, self.api, self._context)
            while inspect.isawaitable(value):
                value = await value
        except TerminationExit:
            raise
        except SystemExit as error:
            raise WorkerExit(exit_text(error)) from error
        return value


async def phase_hooks(
    source: AgentSource | None,
    runtime: TaskRuntime,
    context: TaskContext,
    task_name: str,
    own: tuple[Extension[Any], ...] = (),
) -> HookRunner:
    """Resolve the conversation's agent for one phase and check its hooks.

    The registry snapshot and settings are taken once, and ``pi.agent`` is
    read in one commit that writes nothing. Without an agent source only the
    hooks of ``own`` run, the task's own extensions. Raises
    :class:`UnadaptedHook` before the phase does anything else.
    """

    if source is None and not own:
        return HookRunner(runtime, context, (), _ignore)
    from .scheduler_reports import phase_sink

    if source is None:
        selected = _checked(extension_hooks(own, task_name), task_name)
        return HookRunner(runtime, context, selected, phase_sink(runtime))

    agent, inputs = await _resolve(source, runtime)
    return HookRunner(
        runtime,
        context,
        select_hooks(agent, task_name),
        phase_sink(runtime),
        inputs.registry,
        agent,
    )


async def phase_agent(source: AgentSource | None, runtime: TaskRuntime) -> Any:
    """The conversation's agent, read like :func:`phase_hooks` but without
    checking its hooks: for a phase that runs none of them."""
    if source is None:
        return None
    agent, _ = await _resolve(source, runtime)
    return agent


def agent_selects(agent: Any, task_name: str, name: str) -> bool:
    """Whether a resolved agent selects hook ``name`` of ``task_name``."""
    return any(
        type(handlers) in (dict, MappingProxyType) and callable(handlers.get(name))  # type: ignore[attr-defined]
        for _, handlers in agent_hooks(agent, task_name)
    )


async def _resolve(source: AgentSource, runtime: TaskRuntime) -> tuple[Any, Any]:
    from .agent import AGENT_DOC, resolve_agent
    from .generation_agent import phase_snapshot
    from .scheduler_reports import wrapper_sink

    inputs = phase_snapshot(source, runtime)
    state: list[Any] = []

    async def read(tx: Any, _current: object) -> None:
        state.append((await tx.doc(AGENT_DOC)).snapshot().thaw())

    await runtime.commit(read)
    report = wrapper_sink(runtime._scheduler, runtime.conversation_id)
    agent = resolve_agent(state[0], inputs.registry, inputs.settings, report)
    return agent, inputs


def scheduler_source(runtime: TaskRuntime) -> AgentSource | None:
    """The agent source of the scheduler running the phase (DE23b).

    A scheduler has at most one agent source, as Pi's Harness has one
    registry; tool tasks take their hooks from it, whatever definition of
    ``pi.generation`` the scheduler runs (a host may wrap its phases). A
    scheduler without one runs only the hooks its tool task itself brings
    (:func:`phase_hooks`'s ``own``), and refuses when its
    ``pi.generation`` says it reads an agent (its support descriptor), so a
    tool task never silently skips hooks its generation's agent selects.
    """
    from .generation_tasks import GENERATION_NAME
    from .task_values import identity

    scheduler = runtime._scheduler
    source = scheduler._agent
    if source is not None:
        return source
    with scheduler._guard:
        generation = scheduler._definition_generation
    definition = generation.definitions.get(identity(GENERATION_NAME))
    support = (
        None
        if definition is None or definition.support is None
        else definition.support.to_tree()
    )
    if type(support) is dict and support.get("agent") is True:
        raise UnadaptedHook(
            "The running pi.generation reads an agent the scheduler is not bound to"
        )
    return None


def _ignore(_error: BaseException, _extension: str | None) -> None:
    return None
