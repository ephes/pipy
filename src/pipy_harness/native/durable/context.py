"""Durable conversation context at a cutoff (DE20, Pi ``harness/context.ts``).

A conversation's context is derived from its committed entries alone:

* the newest visible head marker at or before the cutoff (the *tail*) fixes
  the range, which runs from the marker's ``head`` (or transcript start)
  through the tail;
* the active entries are the marker followed by the range's entries without
  a head, or the whole range without a marker;
* per target, the newest edit anywhere in the range wins (``omit`` drops the
  target's messages, ``replace`` substitutes them), including edits carried
  by older head markers that the active entries drop;
* assistant messages that stopped early (``aborted``/``error``) keep their
  raw entries but contribute no message;
* every assistant's tool results follow it in call order: a result is taken
  from the messages before the next assistant, the first per call wins, a
  missing one is synthesized and unmatched results are dropped;
* the first system message leads when only user messages precede it, or
  when it is the baseline (the first ``pi.system`` entry after the marker,
  or of a transcript that carried no system message before it); none
  moves while imported native history is active (:func:`imported_order`:
  a migrated store's seed, or a child's first row copied from such a
  context): the ordinary loop wrote that history and keeps a later system
  message where it stands, as its native file does (DE44x).

The derivation is pure. :func:`read_session_context` captures the bounds
and scans the range on the Session line, so no commit falls between them;
:func:`read_context` does the same over an open Storage that receives no
writes during the read (a store reopened after its Session closed). Model messages are canonical trees
(``canonical_codec``); one that does not decode to a transcript message is
corrupt and refuses, so nothing malformed reaches a provider.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.identity import AGENT_TOOL_REQUEST_ID_PREFIX
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentStopReason,
    AgentSystemMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
)

from .canonical_codec import CanonicalCodecError, decode_canonical
from .legacy_import import CHILD_KIND, SEED_KIND
from .records import SAFE_INTEGER, EntryId, EntryRecord
from .storage import Cursor, EntryQuery, Page

if TYPE_CHECKING:
    from .session_core import Session

SCAN_PAGE_SIZE = 256
SYSTEM_KIND = "pi.system"
EXCLUDED_STOP_REASONS = frozenset({AgentStopReason.ABORTED, AgentStopReason.ERROR})
"""Pi also excludes ``deferred``; native assistant messages have no such reason."""
MISSING_RESULT_TEXT = (
    "Tool result unavailable: history ends before this call completed."
)
MISSING_RESULT_REQUEST_PREFIX = AGENT_TOOL_REQUEST_ID_PREFIX + "missing-"
MISSING_RESULT_DETAILS: Mapping[str, object] = {"reason": "missing_result"}

_MESSAGE_TYPES = (
    AgentUserMessage,
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentSystemMessage,
)


class ContextError(ValueError):
    """A context read that cannot be derived; the message carries no payload."""


@dataclass(frozen=True, slots=True)
class ContextBounds:
    """Head marker and newest visible entry that fix one committed range."""

    head: EntryRecord | None
    tail: int


@dataclass(frozen=True, slots=True)
class RunCut:
    """Native DE19c: the part of the transcript a retry generation's run owns.

    ``boundary`` is the run's committed placement boundary, the newest entry
    of the run when its retry was authorized. Later entries count only when
    one of ``owners`` (the retry chain's generations and their tool tasks)
    appended them, so a run started after the retried one never enters the
    retry's context. Pi has no operator retry, hence no such cut.
    """

    boundary: int
    owners: frozenset[int]

    def admits(self, entry: EntryRecord) -> bool:
        return entry.id <= self.boundary or _tree(entry).get("byTaskId") in self.owners


def run_range(
    entries: Iterable[EntryRecord], cut: RunCut
) -> tuple[ContextBounds, tuple[EntryRecord, ...]]:
    """The bounds and range of a retry generation's context (DE19c).

    Of the entries ``cut`` admits, the newest is the tail and the newest head
    marker fixes the range, exactly as :func:`read_context` chooses them over
    a conversation's visible entries; markers the cut leaves out do not
    apply.
    """

    admitted = sorted((e for e in entries if cut.admits(e)), key=lambda e: e.id)
    if not admitted:
        raise ContextError("Context range is empty")
    head = next((e for e in reversed(admitted) if "head" in _tree(e)), None)
    start = None if head is None else _tree(head).get("head")
    if head is not None and type(start) is not int:
        raise ContextError("Head marker is malformed")
    scanned = tuple(e for e in admitted if start is None or e.id >= start)
    return ContextBounds(head, admitted[-1].id), scanned


@dataclass(frozen=True, slots=True)
class ContextView:
    """Pi ``ContextView``: active entries, their contributions and messages.

    ``contributions[i]`` are the messages ``entries[i]`` contributes after its
    edit and the excluded stop reasons, before tool result ordering.
    ``messages`` is the model context in order, system messages included.
    """

    head: EntryRecord | None
    entries: tuple[EntryRecord, ...]
    contributions: tuple[tuple[AgentTranscriptMessage, ...], ...]
    messages: tuple[AgentTranscriptMessage, ...]


EMPTY_VIEW = ContextView(None, (), (), ())


def _tree(entry: EntryRecord) -> dict[str, Any]:
    return cast(dict[str, Any], entry.to_tree())


def decode_messages(value: object) -> tuple[AgentTranscriptMessage, ...]:
    """Decode one entry's or edit's canonical model messages, or refuse."""

    if type(value) is not list:
        raise ContextError("Entry model messages are malformed")
    messages: list[AgentTranscriptMessage] = []
    for tree in value:
        try:
            message = decode_canonical(tree)
        except (CanonicalCodecError, TypeError, ValueError):
            raise ContextError("Entry model message is malformed") from None
        if type(message) not in _MESSAGE_TYPES:
            raise ContextError("Entry model message is not a transcript message")
        messages.append(cast(AgentTranscriptMessage, message))
    return tuple(messages)


@dataclass(frozen=True, slots=True)
class _Decoded:
    """One entry's own messages and edits, decoded once per derivation."""

    model: tuple[AgentTranscriptMessage, ...]
    edits: tuple[tuple[int, tuple[AgentTranscriptMessage, ...] | None], ...]


def _decode(tree: Mapping[str, Any]) -> _Decoded:
    model = decode_messages(tree["model"]) if "model" in tree else ()
    edits = []
    for edit in tree.get("edits", ()):
        replacement = (
            decode_messages(edit["messages"]) if edit["action"] == "replace" else None
        )
        edits.append((cast(int, edit["target"]), replacement))
    return _Decoded(model, tuple(edits))


def _validate(
    head: Mapping[str, Any] | None,
    tail: int,
    trees: Sequence[Mapping[str, Any]],
) -> None:
    start = None
    if head is not None:
        start = head.get("head")
        if type(start) is not int or not start <= head["id"] <= tail:
            raise ContextError("Head marker is malformed")
        if all(tree["id"] != head["id"] for tree in trees):
            raise ContextError("Context range misses its head marker")
    previous = None
    for tree in trees:
        id = tree["id"]
        if (
            (previous is not None and id <= previous)
            or id > tail
            or (start is not None and id < start)
        ):
            raise ContextError("Context range is out of order")
        previous = id


def derive_context(
    bounds: ContextBounds | None,
    entries: Sequence[EntryRecord],
    rounds: Mapping[int, Sequence[int]] | None = None,
) -> ContextView:
    """Derive the context view from the range's visible entries, oldest first.

    ``rounds``, when given, is the native DE08 tool-round index: assistant
    entry ID to the entry IDs holding its results. It only decides which
    assistant may claim an indexed result (:func:`_order_rounds`); entry
    and message positions stay as committed.
    """

    if bounds is None:
        if entries:
            raise ContextError("Entries without bounds")
        return EMPTY_VIEW
    trees = [_tree(entry) for entry in entries]
    head = None if bounds.head is None else _tree(bounds.head)
    _validate(head, bounds.tail, trees)
    decoded = {tree["id"]: _decode(tree) for tree in trees}
    # Per target the newest edit wins; edits of every entry in the range
    # count, older head markers included.
    edits: dict[int, tuple[AgentTranscriptMessage, ...] | None] = {}
    for tree in trees:
        edits.update(decoded[tree["id"]].edits)
    if head is None:
        indexes = list(range(len(entries)))
        marker = None
    else:
        position = next(i for i, tree in enumerate(trees) if tree["id"] == head["id"])
        indexes = [position] + [i for i, tree in enumerate(trees) if "head" not in tree]
        marker = entries[position]
    active = tuple(entries[i] for i in indexes)
    active_trees = [trees[i] for i in indexes]
    contributions = tuple(
        _contribute(decoded[tree["id"]].model, tree["id"], edits)
        for tree in active_trees
    )
    baseline = _find_baseline(head, active_trees, decoded)
    if rounds:
        parts = [
            (message, tree["id"], tree["id"] not in edits)
            for tree, part in zip(active_trees, contributions, strict=True)
            for message in part
        ]
        ordered = _order_rounds(parts, rounds)
    else:
        ordered = order_tool_results(
            [message for part in contributions for message in part]
        )
    if any(map(imported_order, active_trees)):
        # Imported native history: no system message moves ahead of it.
        messages = ordered
    else:
        messages = _lead_with_system(ordered, baseline)
    return ContextView(marker, active, contributions, tuple(messages))


def _contribute(
    model: tuple[AgentTranscriptMessage, ...],
    id: int,
    edits: Mapping[int, tuple[AgentTranscriptMessage, ...] | None],
) -> tuple[AgentTranscriptMessage, ...]:
    if id in edits:
        replacement = edits[id]
        if replacement is None:
            return ()
        model = replacement
    return tuple(
        message
        for message in model
        if not (
            type(message) is AgentAssistantMessage
            and message.stop_reason in EXCLUDED_STOP_REASONS
        )
    )


def imported_order(tree: Mapping[str, Any]) -> bool:
    """Whether the entry holds imported native history, whose system
    messages stay where they stand (DE44x): a migrated store's seed
    (DE41), or a child's first copied row marked ``data.imported`` when
    its source's context was such history (a native tree, or a context
    with either entry active), so a child keeps its parent's order."""
    kind = tree.get("kind")
    data = tree.get("data")
    return kind == SEED_KIND or (
        kind == CHILD_KIND and type(data) is dict and data.get("imported") is True
    )


def _carries_system(decoded: _Decoded) -> bool:
    return any(type(m) is AgentSystemMessage for m in decoded.model) or any(
        replacement is not None
        and any(type(m) is AgentSystemMessage for m in replacement)
        for _, replacement in decoded.edits
    )


def _find_baseline(
    head: Mapping[str, Any] | None,
    trees: Iterable[Mapping[str, Any]],
    decoded: Mapping[int, _Decoded],
) -> AgentSystemMessage | None:
    """Pi ``findBaseline``: the system message that may lead, if any.

    The first ``pi.system`` entry after the head marker, or of a transcript
    without one when no earlier entry carried a system message (in its own
    messages or an edit's replacement). ``None`` when nothing may lead.
    """

    for tree in trees:
        if head is not None and tree["id"] <= head["id"]:
            continue
        if tree["kind"] == SYSTEM_KIND:
            return next(
                (
                    message
                    for message in decoded[tree["id"]].model
                    if type(message) is AgentSystemMessage
                ),
                None,
            )
        if head is None and _carries_system(decoded[tree["id"]]):
            return None
    return None


def _lead_with_system(
    messages: list[AgentTranscriptMessage], baseline: AgentSystemMessage | None
) -> list[AgentTranscriptMessage]:
    """Pi ``leadWithSystem``: move the first system message to the front.

    It moves when only user messages precede it, or when it is the baseline
    itself (compared by identity: a replaced or omitted baseline never is).
    """

    index = next(
        (i for i, m in enumerate(messages) if type(m) is AgentSystemMessage), -1
    )
    if index <= 0:
        return messages
    system = messages[index]
    if system is not baseline and any(
        type(message) is not AgentUserMessage for message in messages[:index]
    ):
        return messages
    return [system, *messages[:index], *messages[index + 1 :]]


def order_tool_results(
    messages: Sequence[AgentTranscriptMessage],
) -> list[AgentTranscriptMessage]:
    """Pi ``orderToolResults``: each assistant's results after it, in call order.

    Results are matched by provider correlation ID among the messages before
    the next assistant message; the first per call wins, a missing one is
    synthesized and an unmatched one is dropped.
    """

    ordered: list[AgentTranscriptMessage] = []
    for index, message in enumerate(messages):
        if type(message) is AgentToolResultMessage:
            continue
        ordered.append(message)
        if type(message) is not AgentAssistantMessage or not message.tool_calls:
            continue
        results: _Results = {}
        following = index + 1
        while following < len(messages):
            candidate = messages[following]
            if type(candidate) is AgentAssistantMessage:
                break
            if type(candidate) is AgentToolResultMessage:
                results.setdefault(candidate.provider_correlation_id, []).append(
                    candidate
                )
            following += 1
        ordered.extend(_results_of(message, results))
    return ordered


# Results by call ID, in the order found.
_Results = dict[str, list[AgentToolResultMessage]]


def _results_of(
    assistant: AgentAssistantMessage, results: _Results
) -> list[AgentTranscriptMessage]:
    """One result per call in call order; calls that share an ID (an old
    store's, see ``generation.unique_call_ids``) take theirs in turn."""
    taken: dict[str, int] = {}
    ordered: list[AgentTranscriptMessage] = []
    for call in assistant.tool_calls:
        id = call.provider_correlation_id
        at = taken.get(id, 0)
        taken[id] = at + 1
        found = results.get(id, [])
        ordered.append(found[at] if at < len(found) else missing_result(call))
    return ordered


def _order_rounds(
    parts: Sequence[tuple[AgentTranscriptMessage, int, bool]],
    rounds: Mapping[int, Sequence[int]],
) -> list[AgentTranscriptMessage]:
    """:func:`order_tool_results` with indexed rounds (native DE08).

    ``parts`` are the contributed messages with their entry ID and whether
    that entry is unedited. An unedited indexed assistant takes its results
    from its round's result entries, wherever they were committed, and per
    call falls back to the ordinary window when its indexed result no longer
    contributes one. Every window skips indexed results, so a round whose
    assistant an edit removed or replaced gives its results to no other call.
    """

    owner = {result: parent for parent, ids in rounds.items() for result in ids}
    contributed: dict[int, list[AgentToolResultMessage]] = {}
    for message, origin, _ in parts:
        if type(message) is AgentToolResultMessage and origin in owner:
            contributed.setdefault(origin, []).append(message)
    # In call order: calls that share an ID take their results in turn.
    indexed: dict[int, _Results] = {}
    for parent, ids in rounds.items():
        for id in ids:
            for found in contributed.get(id, ()):
                indexed.setdefault(parent, {}).setdefault(
                    found.provider_correlation_id, []
                ).append(found)
    ordered: list[AgentTranscriptMessage] = []
    for index, (message, origin, unedited) in enumerate(parts):
        if type(message) is AgentToolResultMessage:
            continue
        ordered.append(message)
        if type(message) is not AgentAssistantMessage or not message.tool_calls:
            continue
        window = _unindexed_window(parts, index + 1, owner)
        # An indexed round's own results come first; a call whose indexed
        # result no longer contributes one falls back to the window.
        results = (
            {**window, **indexed.get(origin, {})}
            if unedited and origin in rounds
            else window
        )
        ordered.extend(_results_of(message, results))
    return ordered


def _unindexed_window(
    parts: Sequence[tuple[AgentTranscriptMessage, int, bool]],
    start: int,
    owner: Mapping[int, int],
) -> _Results:
    """Results before the next assistant that no indexed round owns."""

    results: _Results = {}
    for following in range(start, len(parts)):
        candidate, source, _ = parts[following]
        if type(candidate) is AgentAssistantMessage:
            break
        if type(candidate) is AgentToolResultMessage and source not in owner:
            results.setdefault(candidate.provider_correlation_id, []).append(candidate)
    return results


def missing_result(call: AgentToolCall) -> AgentToolResultMessage:
    """Pi ``missingResult``: the error result of a call the history cut off."""

    return AgentToolResultMessage(
        MISSING_RESULT_REQUEST_PREFIX + call.provider_correlation_id,
        call.tool_name,
        ProductContent(MISSING_RESULT_TEXT),
        call.provider_correlation_id,
        True,
        details=dict(MISSING_RESULT_DETAILS),
    )


class _EntryReader(Protocol):
    def entry(self, id: EntryId, *, conversation_id: Any = None) -> object | None: ...

    def find_latest_head_marker(
        self, conversation_id: Any, at_or_before_entry_id: Any = None
    ) -> EntryRecord | None: ...

    def scan_entries(
        self, query: EntryQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]: ...


def _query(conversation_id: int, **fields: object) -> EntryQuery:
    return EntryQuery({"conversationId": conversation_id, **fields})


def _not_visible(conversation_id: int, at: int) -> ContextError:
    return ContextError(
        f"Entry {at} is not visible from conversation {conversation_id}"
    )


def _record_id(value: object, role: str) -> int:
    """A positive safe-integer ID, checked before guarded Storage sees it.

    Storage faults its Session on an out-of-domain ID; a caller's bad ID
    must raise here instead.
    """
    if type(value) is not int or not 1 <= value <= SAFE_INTEGER:
        raise TypeError(f"Expected {role} ID")
    return value


def _range_query(conversation_id: int, bounds: ContextBounds) -> EntryQuery:
    fields: dict[str, object] = {"maxEntryId": bounds.tail, "order": "ascending"}
    if bounds.head is not None:
        fields["minEntryId"] = _tree(bounds.head)["head"]
    return _query(conversation_id, **fields)


def context_bounds(
    storage: _EntryReader, conversation_id: int, at: int | None = None
) -> ContextBounds | None:
    """Pi ``captureContextBounds`` over one Storage view."""

    _record_id(conversation_id, "a conversation")
    if at is None:
        page = storage.scan_entries(_query(conversation_id), 1)
        if not page.items:
            return None
        tail = page.items[0].id
    else:
        tail = _record_id(at, "an entry")
        if storage.entry(EntryId(tail), conversation_id=conversation_id) is None:
            raise _not_visible(conversation_id, tail)
    return ContextBounds(storage.find_latest_head_marker(conversation_id, tail), tail)


def read_context(
    storage: _EntryReader, conversation_id: int, at: int | None = None
) -> ContextView:
    """The committed context of one conversation, at ``at`` or its newest entry.

    ``at`` must be visible from the conversation; the view then equals the
    context a fork at that entry starts with. The bounds and the range are
    read separately, so ``storage`` must not change meanwhile: a commit may
    store an entry ID minted before the tail. Read a live Session's store
    with :func:`read_session_context`, which runs on the Session line.
    """

    bounds = context_bounds(storage, conversation_id, at)
    if bounds is None:
        return EMPTY_VIEW
    entries: list[EntryRecord] = []
    query = _range_query(conversation_id, bounds)
    cursor = None
    while True:
        page = storage.scan_entries(query, SCAN_PAGE_SIZE, cursor)
        entries.extend(page.items)
        cursor = page.next
        if cursor is None:
            return derive_context(bounds, entries)


def read_session_context(
    session: Session, conversation_id: int, at: int | None = None
) -> ContextView:
    """:func:`read_context` on the Session line, between two commits.

    The line serializes this read with every commit (Pi ``readOnLine``), so
    the head marker and the range come from one committed state.
    """

    storage = session._owner.storage
    return session.read_on_line(lambda: read_context(storage, conversation_id, at))


async def aread_session_context(
    session: Session, conversation_id: int, at: int | None = None
) -> ContextView:
    """:func:`read_session_context` from a task on the Session's loop."""

    storage = session._owner.storage
    return await session.aread_on_line(
        lambda: read_context(storage, conversation_id, at)
    )
