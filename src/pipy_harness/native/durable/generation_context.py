"""The committed context a generation's request is prepared from.

Moved out of ``generation.py`` (DE44zc, no behaviour change): the request
seed, the history derived from the committed context (DE20c), its system
anchors and the tools they may declare (DE21), and the rows a prepare reads.
``generation`` re-exports every name.

Adapted from Pi durable harness/{generation,provider,usage}.ts at
2ec55d808d455b1a64a2bf7888198207a096120a, MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any, NoReturn, cast

from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessage,
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentToolResultMessage,
    AgentUserMessage,
    provider_replay_messages,
)
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
)
from pipy_harness.native.agent.system_messages import (
    current_system_message,
    current_tools,
    system_message_text,
    tool_declaration,
)
from pipy_harness.native.models import ProviderRequest, ProviderSystemMessage

from .canonical_codec import decode_canonical
from .context import (
    EMPTY_VIEW,
    ContextBounds,
    ContextError,
    ContextView,
    RunCut,
    derive_context,
    run_range,
)
from .input_references import referenced, run_references
from .legacy_import import legacy_summary
from .records import EntryRecord
from .recovery_catalog import HEADER
from .scheduler import TaskTx
from .usage_ledger import USAGE_DOC as USAGE_DOC

Tree = dict[str, Any]


class GenerationError(ValueError):
    """Payload-free failure safe for the scheduler's persisted fault."""


def _fail() -> NoReturn:
    raise GenerationError("Durable generation is incompatible") from None


def _seed(value: object) -> AgentProviderRequestSnapshot:
    result = decode_canonical(value)
    if type(result) is not AgentProviderRequestSnapshot:
        _fail()
    return result


def _history(
    entries: tuple[EntryRecord, ...],
    head: EntryRecord | None,
    rounds: dict[int, list[int]] | None = None,
    cut: RunCut | None = None,
    references: Mapping[int, tuple[str, str]] | None = None,
) -> tuple[
    tuple[AgentMessage, ...], tuple[ProviderSystemMessage, ...], int, ContextView
]:
    """The request history derived from the committed context (DE20c).

    The newest entry is the cutoff; the newest head marker (DE19b boundary
    heads included) fixes the range, and a tool result whose call lies before
    that range is dropped (Pi ``orderToolResults``). System messages become
    request anchors before the history message they precede. Anything a provider would
    reject (an undecodable message, a malformed range, duplicate call IDs in
    one assistant message, a result whose tool differs from its call) fails
    here, before the provider. An empty history (a continue before any input)
    is left to :func:`_answerable`. A retry generation's ``cut`` (DE19c)
    limits the derivation to its run: the run's committed placement boundary
    and the retry chain's own later entries. ``references`` (DE44t, by
    entry) send an input's ``@path`` excerpt text in the request only."""

    try:
        if cut is not None:
            bounds, scanned = run_range(entries, cut)
        else:
            ascending = sorted(entries, key=lambda entry: entry.id)
            if not ascending:
                return (), (), 0, EMPTY_VIEW
            start = None if head is None else head.to_tree().get("head")
            bounds = ContextBounds(head, ascending[-1].id)
            scanned = tuple(
                entry
                for entry in ascending
                if start is None or (type(start) is int and entry.id >= start)
            )
        view = derive_context(bounds, scanned, rounds)
    except ContextError:
        _fail()
    cutoff = bounds.tail
    sent = referenced(view, references or {})
    history: list[AgentMessage] = []
    anchors: list[ProviderSystemMessage] = []
    for message in view.messages:
        if type(message) is AgentSystemMessage:
            anchors.append(ProviderSystemMessage(len(history), message))
        else:
            history.append(cast(AgentMessage, sent.get(id(message), message)))
    _correlations(history)
    return tuple(history), tuple(anchors), cutoff, view


async def _run_cut(
    tx: TaskTx, current: Tree, entries: tuple[EntryRecord, ...]
) -> RunCut | None:
    """A linked retry generation's view of its run (DE19c), else ``None``.

    The link names the run's committed placement boundary and the retry
    chain; entries after the boundary count when a chain generation or one
    of its tool tasks appended them.
    """
    from .submissions import retry_link

    link = await retry_link(tx._tx, current["conversationId"], current["id"])
    if link is None:
        return None
    chain = frozenset(link["chain"])
    owners = set(chain)
    for entry in entries:
        by = entry.to_tree().get("byTaskId")
        if entry.id <= link["boundary"] or type(by) is not int or by in owners:
            continue
        row = await tx._tx.task(by)
        if row is not None and row.to_tree().get("owner") in chain:
            owners.add(by)
    return RunCut(link["boundary"], frozenset(owners))


def _correlations(history: list[AgentMessage]) -> None:
    """Each call's own result follows it, as ``order_tool_results`` placed it."""

    index = 0
    while index < len(history):
        message = history[index]
        index += 1
        if type(message) is not AgentAssistantMessage or not message.tool_calls:
            continue
        calls = message.tool_calls
        for call in calls:
            result = history[index] if index < len(history) else None
            index += 1
            if (
                type(result) is not AgentToolResultMessage
                or result.provider_correlation_id != call.provider_correlation_id
                or result.tool_name != call.tool_name
            ):
                _fail()


def _authorized_tools(
    request: ProviderRequest,
    anchors: tuple[ProviderSystemMessage, ...],
    historical: tuple[AgentToolDeclaration, ...] = (),
) -> None:
    """System-message tools a provider may see must be the authorized ones.

    Hidden and undeclared names are filtered by every provider projection.
    Every other declaration in an anchor must equal the authorized
    declaration of that name, or, when a later anchor removes it, one an
    earlier binding of the store authorized (``historical``, DE44p: Pi
    ``planTools`` after a catalog change; Anthropic's native tool changes
    send it as written). No anchor may
    declare a name twice (a leading anchor's additions are sent as
    written), and the final replay must offer exactly the authorized tools.
    Their order may differ: a tool keeps the place the model has it in
    (``prompt.py``), and :func:`_in_shown_order` sends them so.
    """

    # The names every provider projection filters out of declarations.
    hidden = {*request.hidden_tool_names, *request.undeclared_tool_names}
    authorized = {
        tool.name: tool_declaration(tool)
        for tool in request.available_tools
        if tool.name not in hidden
    }
    messages = tuple(anchor.message for anchor in anchors)
    for index, message in enumerate(messages):
        visible = [tool for tool in message.tools_added if tool.name not in hidden]
        if len({tool.name for tool in visible}) != len(visible):
            _fail()
        removed = {
            name for later in messages[index + 1 :] for name in later.tools_removed
        }
        for tool in visible:
            if authorized.get(tool.name) != tool and not (
                tool.name in removed and tool in historical
            ):
                _fail()
    final = tuple(tool for tool in current_tools(messages) if tool.name not in hidden)
    if {tool.name: tool for tool in final} != authorized:
        _fail()


def _in_shown_order(
    request: ProviderRequest, anchors: tuple[ProviderSystemMessage, ...]
) -> ProviderRequest:
    """``request`` with its tools in the replay's order (Pi's
    ``getCurrentTools``), so a provider that gets one list is sent the one
    its prompt cache holds; tools the replay does not show follow."""

    tools = {tool.name: tool for tool in request.available_tools}
    shown = [
        tool.name
        for tool in current_tools(anchor.message for anchor in anchors)
        if tool.name in tools
    ]
    names = dict.fromkeys((*shown, *tools))
    ordered = tuple(tools[name] for name in names)
    if ordered == request.available_tools:
        return request
    return replace(request, available_tools=ordered)


def _with_system(
    request: ProviderRequest,
    history: tuple[AgentMessage, ...],
    anchors: tuple[ProviderSystemMessage, ...],
    initial: ProviderRequest,
    suffix: str = "",
    historical: tuple[AgentToolDeclaration, ...] = (),
) -> ProviderRequest:
    """Prompt state from this prepare's context, never from an earlier round.

    With system messages in context, their replay is the prompt, they are
    anchored in ``history`` and their tools must be authorized
    (:func:`_authorized_tools`). Without them, the task's original seed
    prompt state stands (a later round's seed is the previous request, whose
    anchors came from an earlier context); its anchors must still fit
    ``history`` and are checked against this request's authorized tools like
    transcript anchors (DE21). ``suffix`` is the compaction summary of an
    active imported history (DE41), appended as the ordinary loop does. A
    user message's images ride in ``history`` itself (DE44o, as Pi).
    """

    if anchors:
        _authorized_tools(request, anchors, historical)
        replay = current_system_message(anchor.message for anchor in anchors)
        assert replay is not None
        prompt = system_message_text(replay)
    else:
        prompt, anchors = initial.system_prompt, initial.system_messages
        if anchors:
            _authorized_tools(request, anchors, historical)
    if any(anchor.position > len(history) for anchor in anchors):
        _fail()
    return replace(
        _in_shown_order(request, anchors),
        system_prompt=prompt + suffix,
        messages=history,
        system_messages=anchors,
    )


def context_request(
    request: ProviderRequest,
    entries: tuple[EntryRecord, ...],
    rounds: dict[int, list[int]] | None = None,
    historical: tuple[AgentToolDeclaration, ...] = (),
) -> ProviderRequest:
    """The request prepare sends for ``entries`` and seed ``request``.

    The same derivation, checks and prompt state as a first-round prepare
    without an agent source, run over records that are not stored
    (``rounds``: the conversation's tool-round index). DE41 uses it to
    prove a seed of imported history before committing it, DE44q to prove
    a child's copied context; ``historical`` are the declarations earlier
    bindings authorized (:func:`_authorized_tools`). Raises
    :class:`GenerationError` where prepare would fault.
    """

    ascending = sorted(entries, key=lambda entry: entry.id)
    head = next((e for e in reversed(ascending) if "head" in e.to_tree()), None)
    history, anchors, _cutoff, view = _history(tuple(ascending), head, rounds)
    if not _answerable(history):
        _fail()
    return _with_system(
        request, history, anchors, request, legacy_summary(view), historical
    )


def check_seed_anchors(request: ProviderRequest) -> None:
    """A seed's own anchors must offer exactly its authorized tools (DE21).

    Product admission runs this on a request template, so a template that
    would fault at its first generation is refused when it is created.
    """

    if request.system_messages:
        _authorized_tools(request, request.system_messages)


def _answerable(history: tuple[AgentMessage, ...]) -> bool:
    """Pi prepare: the model owes an answer only to a context ending in a user
    message or tool results. Stopped turns are not replayed, so a failed
    answer leaves its input owed (Pi 1.5 U38)."""
    replayed = provider_replay_messages(history)
    return bool(replayed) and type(replayed[-1]) in (
        AgentUserMessage,
        AgentToolResultMessage,
    )


async def _context(
    tx: TaskTx,
    initial_seed: AgentProviderRequestSnapshot,
    current: Tree,
    *,
    product: bool,
) -> tuple[
    AgentProviderRequestSnapshot,
    tuple[AgentMessage, ...],
    tuple[ProviderSystemMessage, ...],
    int,
    ContextView,
]:
    """The request seed and the committed context it is sent with.

    Only ``product`` stores have runs, hence retry links and a run cut
    (DE19c).
    """
    from .tool_history import PREPARE_DOC

    next_value = (await tx.doc(PREPARE_DOC)).snapshot().thaw()
    seed = initial_seed if not next_value else _seed(next_value["seed"])
    entries, head, rounds, cut, references = await _context_rows(
        tx, current, product=product
    )
    history, anchors, cutoff, view = _history(entries, head, rounds, cut, references)
    return seed, history, anchors, cutoff, view


async def _context_rows(
    tx: TaskTx, current: Tree, *, product: bool
) -> tuple[
    tuple[EntryRecord, ...],
    EntryRecord | None,
    dict[int, list[int]],
    RunCut | None,
    dict[int, tuple[str, str]],
]:
    """Entries, head, round index, retry run cut, input references (DE44t)."""
    from .tool_history import ORDER_DOC, ordered_entries

    order = (await tx.doc(ORDER_DOC)).snapshot().thaw()
    entries = await tx.entries()
    ordered_entries(entries, order)  # refuses a malformed round index
    if product and "verification" in (await tx.doc(HEADER)).snapshot().thaw():
        from .storage import Storage
        from .verified_settlement import check_visible_results

        check_visible_results(cast(Storage, tx._tx._core._storage), entries)
    rounds = {int(key): ids for key, ids in order["rounds"].items()}
    head = await tx._tx.latest_head_marker(tx._conversation_id)
    cut = await _run_cut(tx, current, tuple(entries)) if product else None
    references = (
        await run_references(tx._tx, current["conversationId"], current["id"])
        if product
        else {}
    )
    return tuple(entries), head, rounds, cut, references
