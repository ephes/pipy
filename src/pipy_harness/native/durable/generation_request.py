"""The ordinary provider-request events in a durable generation (DE44ze).

The ordinary loop runs ``before_provider_request`` hooks once per provider
request, on the request it prepared (``agent_request.prepare_provider_request``:
the hooks in order, a monotonic tool ceiling), and ``before_provider_headers``
hooks once per HTTP request through the request's header callback. Two
native hooks (``hooks.ADAPTED_HOOKS``, not Pi's) carry them into a durable
generation:

* ``prepareRequest(policy_input, api, context)`` runs in the prepare, after
  the request is built from the committed context, with the ordinary
  ``AgentProviderRequestPolicyInput``: the request with the run's accepted
  message as stored and its provider text as ``user_prompt``, and that
  message as the active input. It returns an ``AgentProviderRequestSnapshot``
  or ``None``. Its result is the request snapshot the prepare commits, so a
  committed request never runs the hook again (a retry, a resend after a
  crash and recovery send the saved request) and the answer's tools are
  authorized by it. The tools it withheld are kept beside it
  (``WITHHELD``), so a nested call leaves them out (:func:`withheld_names`)
  as the ordinary loop leaves out the request's hidden tools.
* ``providerHeaders(api, context)`` returns ``None`` or a callable that
  changes the headers of one HTTP request; the request phase and the
  compaction summary set it as the request's ``provider_header_callback``.
  It is never stored.

The accepted message is the run's first input (its entry, ``pipy.run``
``inputs``), as the ordinary loop's ``ActiveInput`` is the prompt that
started the run; a ``user_prompt`` rewrite replaces it in this request only
(``ActiveInput.transformed_request_messages``) and the stored history keeps
its text. A request whose run has no input of its own in the context (a
continue, a context a compaction cut) takes its latest user message.
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.agent.active_input import AgentActiveInput
from pipy_harness.native.agent.loop_policy import AgentProviderRequestPolicyInput
from pipy_harness.native.agent.messages import AgentSystemMessage, AgentUserMessage
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
    snapshot_provider_request,
)

from .context import ContextView
from .documents import DocFamily, define_doc_family
from .generation_context import _fail
from .generation_tasks import GENERATION_NAME, is_nested
from .hooks import HookRunner, SelectedHooks, phase_hooks, scheduler_source
from .session_core import AsyncTx
from .submissions import RUN, doc_stored, retry_link

if TYPE_CHECKING:
    from .scheduler import TaskContext, TaskRuntime, TaskTx

Tree = dict[str, Any]
HeaderCallback = Callable[[MutableMapping[str, str | None]], None]

# The tools a prepared request's ``prepareRequest`` hooks withheld, keyed by
# the request's identity (``{"names": [...]}``), written in the commit that
# saves the request; only a request that withholds a tool has one.
WITHHELD: DocFamily[None, Tree] = define_doc_family(
    "pipy.generation.withheld",
    1,
    "task",
    lambda _: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)


async def run_input_entry(tx: AsyncTx, cid: int, task_id: int) -> int | None:
    """The entry of the first input placed in generation ``task_id``'s run
    (a retry's: the retried run's), ``None`` without one."""
    link = await retry_link(tx, cid, task_id)
    key = str(task_id if link is None else link["runId"])
    if not doc_stored(tx, RUN, cid, key):
        return None
    run = await tx.doc(RUN, conversation_id=cid, key=key, seed=None)
    for sid in run["inputs"]:
        record = await tx.submission(sid)
        entry = None if record is None else record.to_tree().get("entry")
        if type(entry) is int:
            return entry
    return None


def _accepted(
    view: ContextView, count: int, first: int | None
) -> tuple[int, AgentUserMessage]:
    """The accepted message's index in the request history derived from
    ``view`` (``count`` messages, system messages left out) and the message
    as stored."""
    positions: dict[int, int] = {}
    for message in view.messages:
        if type(message) is not AgentSystemMessage:
            positions[id(message)] = len(positions)
    if len(positions) != count:
        _fail()
    found = None
    for entry, contributed in zip(view.entries, view.contributions, strict=True):
        if entry.id == first:
            found = next(
                (
                    m
                    for m in contributed
                    if type(m) is AgentUserMessage and id(m) in positions
                ),
                None,
            )
    if found is None:
        found = next(
            (
                m
                for m in reversed(view.messages)
                if type(m) is AgentUserMessage and id(m) in positions
            ),
            None,
        )
    if found is None:
        _fail()
    return positions[id(found)], found


def _checked(
    value: object, policy: AgentProviderRequestPolicyInput, index: int
) -> AgentProviderRequestSnapshot:
    """A handler's snapshot: the same model, tools narrowed only, and only
    the accepted message changed."""
    if type(value) is not AgentProviderRequestSnapshot:
        raise TypeError("prepareRequest returns None or a request snapshot")
    before, after = policy.baseline, value.request
    if (after.provider_name, after.model_id, after.cwd) != (
        before.provider_name,
        before.model_id,
        before.cwd,
    ):
        raise ValueError("prepareRequest cannot change the model")
    offered = {tool.name: tool for tool in before.available_tools}
    if any(offered.get(tool.name) != tool for tool in after.available_tools):
        raise ValueError("prepareRequest can only withhold tools")
    if len(after.messages) != len(before.messages) or any(
        got is not want
        for position, (got, want) in enumerate(
            zip(after.messages, before.messages, strict=True)
        )
        if position != index
    ):
        raise ValueError("prepareRequest changes only the accepted message")
    if type(after.messages[index]) is not AgentUserMessage:
        raise ValueError("prepareRequest keeps the accepted message a user message")
    return value


async def prepare_request(
    runtime: TaskRuntime,
    context: TaskContext,
    selected: tuple[SelectedHooks, ...],
    snapshot: AgentProviderRequestSnapshot,
    view: ContextView,
    first: int | None,
) -> tuple[AgentProviderRequestSnapshot, tuple[str, ...]]:
    """The request the ``prepareRequest`` hooks leave, in extension order,
    and the tools they withheld. A handler that raises or returns an
    invalid snapshot is reported and the request stays as it was."""
    from .scheduler_reports import phase_sink

    hooks = HookRunner(runtime, context, selected, phase_sink(runtime))
    if not hooks.has("prepareRequest"):
        return snapshot, ()
    request = snapshot.request
    index, stored = _accepted(view, len(request.messages), first)
    sent = request.messages[index]
    assert type(sent) is AgentUserMessage
    messages = list(request.messages)
    messages[index] = stored
    policy = AgentProviderRequestPolicyInput(
        baseline=replace(
            request, user_prompt=sent.content.value, messages=tuple(messages)
        ),
        active_input=AgentActiveInput(stored),
    )
    result = snapshot

    async def apply(handler: Callable[..., Any]) -> None:
        nonlocal policy, result
        value = await hooks.call(handler, policy)
        if value is None:
            return
        result = _checked(value, policy, index)
        accepted = result.request.messages[index]
        assert type(accepted) is AgentUserMessage
        # The next handler is shown this result, its message the input's.
        policy = AgentProviderRequestPolicyInput(
            baseline=result.request, active_input=AgentActiveInput(accepted)
        )

    await hooks.each("prepareRequest", apply)
    if result is snapshot:
        return snapshot, ()
    # The saved request is the one sent, its ``user_prompt`` included (a
    # provider may read it); a later round's seed takes the run's own
    # again (``generation.prepare``).
    final = snapshot_provider_request(result.request)
    kept = set(final.advertised_tool_names)
    withheld = tuple(n for n in snapshot.advertised_tool_names if n not in kept)
    return final, withheld


async def keep_withheld(tx: TaskTx, key: str, names: tuple[str, ...]) -> None:
    """In the commit that saves the request ``key``: the tools its hooks
    withheld. A request that withholds none writes nothing, unless an
    earlier prepare of the same request did."""
    if not names and await tx.peek_doc(WITHHELD, key=key) is None:
        return
    document = await tx.doc(WITHHELD, key=key, seed=None)
    document.update({"names": list(names)})


async def withheld_names(tx: AsyncTx, row: Tree) -> frozenset[str]:
    """The tools the request a tool call answers withheld: a nested call's
    are its model-issued caller's (the ordinary eligibility of every nested
    call under it). Reads only."""
    seen: set[int] = set()
    while is_nested(row):
        parent = row["input"].get("parent")
        if type(parent) is not int or parent in seen:
            return frozenset()
        seen.add(parent)
        found = await tx.task(parent)
        if found is None:
            return frozenset()
        row = cast(Tree, found.to_tree())
    owner = row.get("owner")
    generation = await tx.task(owner) if type(owner) is int else None
    if generation is None:
        return frozenset()
    tree = cast(Tree, generation.to_tree())
    checkpoint = tree["state"].get("checkpoint")
    identity = checkpoint.get("identity") if type(checkpoint) is dict else None
    key = identity.get("request") if type(identity) is dict else None
    if tree["kind"] != GENERATION_NAME or type(key) is not str:
        return frozenset()
    # The core's handle is awaitable on an ``acommit()`` line (``TaskTx``).
    stored = await cast(
        Any, tx._core.peek_doc(WITHHELD, conversation_id=None, task_id=owner, key=key)
    )
    names = None if stored is None else stored.thaw().get("names")
    if type(names) is not list or any(type(name) is not str for name in names):
        return frozenset()
    return frozenset(names)


async def header_callback(hooks: HookRunner) -> HeaderCallback | None:
    """The header callback the ``providerHeaders`` hooks give, in order;
    each runs fail-soft, as the ordinary header hooks do."""
    if not hooks.has("providerHeaders"):
        return None
    found: list[HeaderCallback] = []

    async def take(handler: Callable[..., Any]) -> None:
        value = await hooks.call(handler)
        if value is None:
            return
        if not callable(value):
            raise TypeError("providerHeaders returns None or a callable")
        found.append(cast(HeaderCallback, value))

    await hooks.each("providerHeaders", take)
    if not found:
        return None
    callbacks = tuple(found)

    def headers(mapping: MutableMapping[str, str | None]) -> None:
        for callback in callbacks:
            try:
                callback(mapping)
            except Exception:  # noqa: BLE001 - fail-soft, as the ordinary hooks
                continue

    return headers


def _names(handlers: object, name: str) -> bool:
    """Whether ``handlers`` (a container ``select_hooks`` accepts) has the
    exact key ``name``: no lookup, so no code of an extension runs."""
    kind = type(handlers)
    # Identity, not ``in``: a tuple membership test compares with ``==``,
    # which a handler type's metaclass may define.
    if kind is not dict and kind is not MappingProxyType:
        return False
    return any(type(key) is str and key == name for key in cast(Any, handlers))


async def compaction_headers(
    runtime: TaskRuntime, context: TaskContext
) -> HeaderCallback | None:
    """The summary request's header callback: the ``pi.compaction``
    ``providerHeaders`` hooks, resolved only when an installed extension
    has one, so a compaction without them reads nothing more."""
    from .compaction_task import COMPACTION_NAME

    source = scheduler_source(runtime)
    if source is None:
        return None
    # A filter only (no settings read, nothing validated): the phase's
    # registry snapshot, as ``phase_snapshot`` takes it; ``phase_hooks``
    # selects and checks the agent's extensions.
    snapshot = runtime._invocation.snapshot
    if snapshot is None:
        snapshot = source.registry.snapshot()
    if not any(
        hook.task == COMPACTION_NAME and _names(hook.handlers, "providerHeaders")
        for extension in snapshot.installed()
        for hook in extension.hooks
    ):
        return None
    hooks = await phase_hooks(source, runtime, context, COMPACTION_NAME)
    return await header_callback(hooks)
