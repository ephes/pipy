"""Owned completed facts read from the existing guarded Session authority.

This is a replacement view, not an event log or a second usage accumulator.
All functions below run in one synchronous Session read-line job.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn, cast

from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .canonical_codec import decode_canonical
from .checkpoint_codec import decode_checkpoint
from .codec import OwnedJson
from .context import SYSTEM_KIND
from .custom_messages import (
    CUSTOM_ENTRY_KIND,
    CustomMessageRecord,
    custom_entry_row,
    custom_message_record,
)
from .documents import Token, check_scope, resolve
from .generation import ROUND_DOC
from .generation_tasks import (
    GENERATION_NAME,
    frame_version,
    generation_row,
)
from .legacy_import import CHILD_KIND, SEED_KIND
from .live_tools import NestedToolSlot, ToolSlot, nested_slots, round_slots
from .records import (
    ConversationId,
    DocumentId,
    EntryId,
    EntryRecord,
    SubmissionId,
    safe_integer,
)
from .storage import DocumentQuery, EntryQuery, Storage, SubmissionQuery, TaskQuery
from .submissions import RETRY_RUN, RUN
from .tool_graph import (
    _round_calls,
    aborted_result_id,
    aborted_round_slot,
    child_result_id,
    result_value,
    started,
)
from .tool_history import ORDER_DOC, ordered_entries
from .tx import _migrated
from .usage_ledger import USAGE_DOC

Tree = dict[str, Any]


class ProjectionError(ValueError):
    """Payload-free refusal; no material reconstruction or migration on read."""


def refuse() -> NoReturn:
    raise ProjectionError("Committed projection is incompatible") from None


@dataclass(frozen=True, slots=True, repr=False)
class CompletedMessage:
    conversation_id: int
    entry_id: int
    commit_seq: int
    by_task_id: int | None
    canonical: OwnedJson
    provider_outcome: OwnedJson | None = None
    tool_output: OwnedJson | None = None
    intermediate: bool = False
    # An application entry's model message (a placed write or input entry).
    application: bool = False
    # Inclusive fork point for the history just before this message.
    previous_entry_id: int | None = None
    # The extension custom message a run took as its input (DE44zg).
    custom: CustomMessageRecord | None = None

    def decode(self) -> object:
        """Each consumer owns fresh decoded descendants."""
        return decode_canonical(self.canonical.thaw())


@dataclass(frozen=True, slots=True, repr=False)
class CompletedDisplay:
    """A host's display-only entry (DE43e/f): shown, never sent to the model.

    ``after`` is the number of ``messages`` that precede it in committed
    order, so a reader can draw it at its place; ``data`` is the host's
    JSON, ``None`` when the entry has none.
    """

    entry_id: int
    commit_seq: int
    kind: str
    data: OwnedJson | None
    after: int


@dataclass(frozen=True, slots=True)
class ClosedRound:
    assistant_id: int
    result_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True, repr=False)
class TerminalOutcome:
    task_id: int
    kind: str
    version: int | float
    outcome: OwnedJson


@dataclass(frozen=True, slots=True)
class RunLink:
    """A product generation's run (DE19c) and the entry of the run's input."""

    task_id: int
    run_id: int
    input_entry_id: int
    additional_input_entries: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True, repr=False)
class CompletedSnapshot:
    conversation_id: int
    revision: int
    publication_seq: int | None
    messages: tuple[CompletedMessage, ...]
    rounds: tuple[ClosedRound, ...]
    outcomes: tuple[TerminalOutcome, ...]
    usage: OwnedJson | None
    runs: tuple[RunLink, ...] = ()
    displays: tuple[CompletedDisplay, ...] = ()
    # The running tool round as Pi's ``pi.live`` shows it (DE43f2): the
    # open round's calls and the nested calls of its running calls.
    tools: tuple[ToolSlot, ...] = ()
    nested_tools: tuple[NestedToolSlot, ...] = ()
    pending_input_count: int = 0


def document(
    storage: Storage, token: Token, cid: int, task_id: int | None = None
) -> Tree | None:
    _, address = resolve(
        token, conversation_id=cid if task_id is None else None, task_id=task_id
    )
    record = storage.find_document(address)
    if record is None:
        return None
    check_scope(token, record)
    identity = address.to_tree()
    actual = record.to_tree()
    if any(actual.get(key) != value for key, value in identity.items()) or (
        "key" in actual and "key" not in identity
    ):
        refuse()
    found = storage.document(DocumentId(record.id))
    if found is None:
        refuse()
    assert found is not None
    value = cast(Tree, found.to_tree())
    version = value["version"]
    older = version < token.version and token.migrate is not None
    if value["record"] != record.to_tree() or version != token.version and not older:
        refuse()
    if older:
        assert token.migrate is not None
        # DE23c in memory, checked as a Session read (P19u ``pi.usage`` v1).
        try:
            migrated = _migrated(token, OwnedJson(value["value"]), version)
            return cast(Tree, migrated.thaw())
        except Exception:  # noqa: BLE001 - payload-free refusal
            refuse()
    return cast(Tree, value["value"])


def _rows(
    storage: Storage, cid: int, *, forked: bool = False
) -> tuple[tuple[EntryRecord, ...], list[Tree]]:
    entries: list[EntryRecord] = []
    rows: list[Tree] = []
    cursor = None
    while True:
        page = storage.scan_entries(EntryQuery({"conversationId": cid}), 128, cursor)
        # A fork's scan also returns the entries it inherits (DE27); the
        # parent's projection reads those.
        entries.extend(
            e for e in page.items if not forked or e.to_tree()["conversationId"] == cid
        )
        cursor = page.next
        if cursor is None:
            break
    cursor = None
    while True:
        tasks = storage.scan_tasks(TaskQuery({"conversationId": cid}), 128, cursor)
        rows.extend(cast(Tree, row.to_tree()) for row in tasks.items)
        cursor = tasks.next
        if cursor is None:
            break
    if any(e.to_tree()["conversationId"] != cid for e in entries) or any(
        row["conversationId"] != cid for row in rows
    ):
        refuse()
    return tuple(entries), rows


def _open_round(
    storage: Storage, cid: int, parent: Tree, by_id: dict[int, EntryRecord]
) -> tuple[int, list[Tree]] | None:
    value = document(storage, ROUND_DOC, cid, parent["id"])
    if value is None:
        return None
    if set(value) != {"assistant", "tools", "slots"}:
        refuse()
    found = by_id.get(value["assistant"])
    if found is None:
        refuse()
    assert found is not None
    tree = cast(Tree, found.to_tree())
    if tree.get("byTaskId") != parent["id"] or tree["kind"] != "pi.assistant":
        refuse()
    assistant = decode_canonical(tree["model"][0])
    seed = decode_canonical(tree["data"]["request"])
    if (
        type(assistant) is not AgentAssistantMessage
        or type(seed) is not AgentProviderRequestSnapshot
    ):
        refuse()
    assert type(assistant) is AgentAssistantMessage
    assert type(seed) is AgentProviderRequestSnapshot
    _round_calls(value, assistant, seed)
    return value["assistant"], value["slots"]


def _prefix(
    parent: Tree,
    assistant_id: int,
    slots: list[Tree],
    rows: list[Tree],
    by_id: dict[int, EntryRecord],
) -> tuple[list[int], set[int]]:
    assistant = decode_canonical(cast(Tree, by_id[assistant_id].to_tree())["model"][0])
    assert type(assistant) is AgentAssistantMessage
    visible: list[int] = []
    linked: set[int] = set()
    held = False
    for call, slot in zip(assistant.tool_calls, slots, strict=True):
        if not started(slot):
            # A sequential round's later calls have not started (DE25).
            break
        if "taskId" in slot:
            id = child_result_id(parent, assistant_id, call, slot, rows, by_id)
            if id is None:
                # An abort's saved receipt (DE43c4), before the round closes.
                id = aborted_result_id(parent, assistant_id, call, slot, rows, by_id)
            if id is None:
                held = True
                continue
        else:
            id = slot["entryId"]
        found = by_id.get(id)
        if found is None or id in linked:
            refuse()
        assert found is not None
        result_value(found, parent, assistant_id, call, slot)
        linked.add(id)
        if not held:
            visible.append(id)
    return visible, linked


def _ordered(
    storage: Storage,
    cid: int,
    entries: tuple[EntryRecord, ...],
    rows: list[Tree],
    index: Tree,
) -> tuple[EntryRecord, ...]:
    ordered = ordered_entries(entries, index)
    by_id = {entry.id: entry for entry in entries}
    from .verified_failure import needs_check

    for row in rows:
        if needs_check(row):
            from .verified_settlement import check_read

            check_read(storage, row, rows, by_id)
    _entry_owners(entries, rows, _owner_task(storage, cid))
    groups: dict[int, list[int]] = {}
    hidden: set[int] = set()
    linked_closed = _closed_links(by_id, rows, index)
    for parent in rows:
        if not generation_row(parent):
            continue
        found = _open_round(storage, cid, parent, by_id)
        if found is None or str(found[0]) in index["rounds"]:
            continue
        assistant, slots = found
        prefix, linked = _prefix(parent, assistant, slots, rows, by_id)
        if hidden & linked or assistant in groups:
            refuse()
        hidden.update(linked)
        groups[assistant] = prefix
    if any(
        entry.to_tree()["kind"] == "pi.tool-result"
        and entry.id not in hidden | linked_closed
        for entry in entries
    ):
        refuse()
    result = []
    for entry in ordered:
        if entry.id not in hidden:
            result.append(entry)
            result.extend(by_id[id] for id in groups.get(entry.id, ()))
    return tuple(result)


def _owner_task(storage: Storage, cid: int) -> int | None:
    """The task that owns the conversation (a subagent's child), if any."""
    conversation = storage.conversation(ConversationId(cid))
    owner = None if conversation is None else conversation.to_tree().get("owner")
    return owner.get("taskId") if type(owner) is dict else None


def _entry_owners(
    entries: tuple[EntryRecord, ...], rows: list[Tree], owner_task: int | None
) -> None:
    by_task = {row["id"]: row for row in rows}
    for entry in entries:
        tree = cast(Tree, entry.to_tree())
        if "byTaskId" not in tree:
            continue
        owner = by_task.get(tree["byTaskId"])
        if owner is None:
            # A task-owned conversation's input its owner task submitted
            # (a subagent's task, DE31e/DE43f2): the owner runs in its
            # parent conversation, and the entry is no answer of it.
            if tree["byTaskId"] == owner_task and tree["kind"] != "pi.assistant":
                continue
            refuse()
        if tree["kind"] == "pi.assistant" and (
            not generation_row(owner)
            or type(tree.get("data")) is not dict
            or set(tree["data"])
            != {"receipt", "request"}
            | ({"intermediate"} if tree["data"].get("intermediate") is True else set())
        ):
            refuse()


def _closed_links(
    by_id: dict[int, EntryRecord], rows: list[Tree], index: Tree
) -> set[int]:
    linked: set[int] = set()
    for key, ids in index["rounds"].items():
        assistant_id = int(key)
        tree = cast(Tree, by_id[assistant_id].to_tree())
        parent = next((r for r in rows if r["id"] == tree.get("byTaskId")), None)
        if parent is None or not generation_row(parent):
            refuse()
        if parent["state"].get("outcome", {}).get("status") == "aborted":
            # Each round of an aborted generation, the one its abort handler
            # closed included, holds what that writer writes (DE43c4).
            linked |= _aborted_links(by_id, rows, parent, assistant_id, ids)
        else:
            linked |= _round_links(by_id, rows, parent, assistant_id, ids)
    return linked


def _round_links(
    by_id: dict[int, EntryRecord],
    rows: list[Tree],
    parent: Tree,
    assistant_id: int,
    ids: list[int],
) -> set[int]:
    assistant, seed = _round_head(by_id, assistant_id)
    slots = []
    for call, id in zip(assistant.tool_calls, ids, strict=True):
        child_tree = cast(Tree, by_id[id].to_tree())
        offered = seed.authorizes(call.tool_name)
        if child_tree.get("byTaskId") == parent["id"]:
            # The generation wrote it: for a task that ended without a
            # result, or (before DE25) for an unoffered call.
            slot = aborted_round_slot(
                by_id[id], parent, assistant_id, call, offered, rows
            )
            if not started(slot):
                refuse()
            slots.append(slot)
            continue
        # DE25: an unoffered call's result is its flagged task's.
        slot = {
            "callId": call.provider_correlation_id,
            "taskId": child_tree.get("byTaskId"),
        }
        if not offered:
            slot["unoffered"] = True
        if child_result_id(parent, assistant_id, call, slot, rows, by_id) != id:
            refuse()
        result_value(by_id[id], parent, assistant_id, call, slot)
        slots.append(slot)
    _round_calls(
        {"slots": slots, "tools": [s["taskId"] for s in slots if "taskId" in s]},
        assistant,
        seed,
    )
    return set(ids)


def _aborted_links(
    by_id: dict[int, EntryRecord],
    rows: list[Tree],
    parent: Tree,
    assistant_id: int,
    ids: list[int],
) -> set[int]:
    """The round ``generation._close_aborted_round`` closed (DE43c4)."""
    assistant, seed = _round_head(by_id, assistant_id)
    slots = [
        aborted_round_slot(
            by_id[id],
            parent,
            assistant_id,
            call,
            seed.authorizes(call.tool_name),
            rows,
        )
        for call, id in zip(assistant.tool_calls, ids, strict=True)
    ]
    _round_calls(
        {"slots": slots, "tools": [s["taskId"] for s in slots if "taskId" in s]},
        assistant,
        seed,
    )
    return set(ids)


def _round_head(
    by_id: dict[int, EntryRecord], assistant_id: int
) -> tuple[AgentAssistantMessage, AgentProviderRequestSnapshot]:
    tree = cast(Tree, by_id[assistant_id].to_tree())
    assistant = decode_canonical(tree["model"][0])
    assert type(assistant) is AgentAssistantMessage
    seed = decode_canonical(tree["data"]["request"])
    if type(seed) is not AgentProviderRequestSnapshot:
        refuse()
    return assistant, seed


def _builtin(tree: Tree, id: int, kinds: dict[str, type[Any]]) -> None:
    """A built-in entry: one message of its kind, without a head; a
    handoff's reset (DE25b2) heads itself with the user's message."""
    model = tree.get("model")
    reset = tree["kind"] == "pi.reset"
    expected = AgentUserMessage if reset else kinds.get(tree["kind"])
    if (
        expected is None
        or type(model) is not list
        or len(model) != 1
        or tree.get("head", None) != (id if reset else None)
        or "edits" in tree
        or type(decode_canonical(model[0])) is not expected
    ):
        refuse()


def _plain_reset(tree: Tree, id: int) -> bool:
    """A reset without a handoff (DE30a): a head of itself, no message, so it
    projects nothing, as a display-only entry."""
    if tree["kind"] != "pi.reset" or "model" in tree:
        return False
    if tree.get("head") != id or "edits" in tree:
        refuse()
    return True


def _message(
    storage: Storage, cid: int, entry: EntryRecord, previous_entry_id: int | None
) -> CompletedMessage | None:
    tree = cast(Tree, entry.to_tree())
    custom = _custom_message(tree)
    if _shell_line(tree) or (custom is not None and custom.input is None):
        # An extension's next-turn message (DE44zf) and a terminal ``!``
        # line (DE44zl) are context, shown as a display at their place: no
        # agent message of a run. A custom message a run took as its input
        # (DE44zg) is that run's user message.
        return None
    kinds = {
        "pi.user": AgentUserMessage,
        "pi.assistant": AgentAssistantMessage,
        "pi.tool-result": AgentToolResultMessage,
    }
    model = tree.get("model")
    application = not tree["kind"].startswith("pi.")
    if application or _plain_reset(tree, entry.id):
        # A placed write or input entry: display-only data projects nothing;
        # context edits and multi-message entries await DE20/DE27.
        if tree.get("edits"):
            refuse()
        if model is None or model == []:
            return None
        if type(model) is not list or len(model) != 1:
            refuse()
        if type(decode_canonical(model[0])) not in (
            AgentUserMessage,
            AgentAssistantMessage,
        ):
            refuse()
    else:
        _builtin(tree, entry.id, kinds)
    assert type(model) is list
    lookup = storage.entry(EntryId(entry.id), conversation_id=ConversationId(cid))
    if lookup is None or lookup.entry != entry:
        refuse()
    assert lookup is not None
    # Application data is opaque to the projection.
    data = {} if application else tree.get("data", {})
    provider = None
    tool = None
    if tree["kind"] == "pi.assistant" and "receipt" in data:
        frame = decode_checkpoint(
            data["receipt"],
            name=GENERATION_NAME,
            version=frame_version(data["receipt"]),
            phase="settle",
            role="provider_outcome",
        )
        provider = OwnedJson(frame.to_tree()["payload"])
    if tree["kind"] == "pi.tool-result" and (
        "nativeToolOutput" in data or "nativeToolReceipt" in data
    ):
        from .tool_values import entry_tool_output

        tool = OwnedJson(entry_tool_output(data)[0])
    return CompletedMessage(
        cid,
        entry.id,
        lookup.commit_seq,
        tree.get("byTaskId"),
        OwnedJson(model[0]),
        provider,
        tool,
        data.get("intermediate") is True,
        application,
        previous_entry_id,
        custom,
    )


def _display(
    storage: Storage, cid: int, entry: EntryRecord, after: int
) -> CompletedDisplay | None:
    """A display-only entry (no model message) at its committed place."""
    tree = cast(Tree, entry.to_tree())
    custom = _custom_message(tree)
    shell = _shell_line(tree)
    if tree["kind"] == CUSTOM_ENTRY_KIND:
        # A command's ``ctx.append_entry`` (DE44zi); a malformed one refuses.
        if not custom_entry_row(tree):
            refuse()
    elif (
        custom is None
        and not shell
        and (tree["kind"].startswith(("pi.", "pipy.")) or tree.get("model"))
    ):
        return None
    lookup = storage.entry(EntryId(entry.id), conversation_id=ConversationId(cid))
    if lookup is None or lookup.entry != entry:
        refuse()
    assert lookup is not None
    if custom is not None:
        data: OwnedJson | None = OwnedJson(custom.payload())
    else:
        data = OwnedJson(tree["data"]) if "data" in tree else None
    return CompletedDisplay(entry.id, lookup.commit_seq, tree["kind"], data, after)


def _shell_line(tree: Tree) -> bool:
    """Whether an entry is a ``!`` line's record (DE44zl, its data are the
    display's); a malformed one refuses."""
    from pipy_harness.native.local_shell_record import shell_line_record

    try:
        return shell_line_record(tree) is not None
    except ValueError:
        refuse()


def _custom_message(tree: Tree) -> CustomMessageRecord | None:
    """The custom message an entry stores (DE44zf); a malformed one refuses."""
    try:
        return custom_message_record(tree)
    except ValueError:
        refuse()


def _documents(storage: Storage, cid: int, kind: str) -> list[object]:
    values = []
    cursor = None
    while True:
        page = storage.scan_documents(
            DocumentQuery(
                {
                    "scope": {"kind": "conversation", "conversationId": cid},
                    "at": "current",
                    "kind": kind,
                }
            ),
            128,
            cursor,
        )
        for record in page.items:
            found = storage.document(DocumentId(record.id))
            if found is None:
                refuse()
            assert found is not None
            values.append(found.to_tree()["value"])
        cursor = page.next
        if cursor is None:
            return values


def _pending_inputs(storage: Storage, cid: int) -> int:
    """Queued user messages in this conversation, including kept inputs."""
    query = SubmissionQuery({"conversationId": cid, "status": "queued"})
    cursor = None
    count = 0
    while True:
        page = storage.scan_submissions(query, 128, cursor)
        count += sum(row.to_tree()["type"] == "input" for row in page.items)
        cursor = page.next
        if cursor is None:
            return count


def _additional_inputs(
    storage: Storage, cid: int, run: dict[str, Any]
) -> tuple[int, ...]:
    additional = []
    for sid in run["inputs"][1:]:
        record = storage.submission(SubmissionId(safe_integer(sid)))
        fields = {} if record is None else record.to_tree()
        if fields.get("type") == "continue":
            continue
        if (fields.get("conversationId"), fields.get("runId")) != (
            cid,
            run["runId"],
        ):
            refuse()
        additional.append(safe_integer(fields.get("entry")))
    return tuple(additional)


def _runs(storage: Storage, cid: int) -> tuple[RunLink, ...]:
    """Every product generation's run (DE19c): run documents name their own
    generation, retry links the run of the generation they retry. A run
    whose first input is not on record stays unattributed."""
    inputs: dict[int, int] = {}
    links = []
    for run in _documents(storage, cid, RUN.kind):
        if type(run) is not dict or type(run.get("inputs")) is not list:
            refuse()
        assert type(run) is dict
        first = storage.submission(SubmissionId(safe_integer(run["inputs"][0])))
        fields = {} if first is None else first.to_tree()
        entry = fields.get("entry")
        if fields.get("conversationId") != cid or type(entry) is not int:
            # Unattributed: the projection then keeps its pre-DE19c rules.
            continue
        inputs[safe_integer(run["runId"])] = entry
        links.append(
            RunLink(
                run["runId"], run["runId"], entry, _additional_inputs(storage, cid, run)
            )
        )
    for link in _documents(storage, cid, RETRY_RUN.kind):
        if type(link) is not dict or type(link.get("chain")) is not list:
            refuse()
        assert type(link) is dict
        run_id = link.get("runId")
        if not link["chain"]:
            refuse()
        if run_id not in inputs:
            continue
        task = safe_integer(link["chain"][-1])
        links.append(RunLink(task, cast(int, run_id), inputs[cast(int, run_id)]))
    return tuple(sorted(links, key=lambda link: link.task_id))


def capture(storage: Storage, cid: int) -> CompletedSnapshot:
    """No initialization, store migrations, pricing, credentials or effects on
    this path; an older document version is migrated in memory only.

    A fork (DE30f) projects its parent's messages, displays and closed
    rounds through its fork entry (recursively), then its own; outcomes,
    usage and runs are its own: its tasks and documents start empty.
    """
    try:
        chain: list[tuple[int, Tree | None]] = []
        current = safe_integer(cid)
        while True:
            conversation = storage.conversation(ConversationId(current))
            if conversation is None or conversation.id != current:
                refuse()
            assert conversation is not None
            parent = cast(Tree, conversation.to_tree()).get("parent")
            chain.append((current, parent))
            if parent is None:
                break
            current = safe_integer(parent["conversationId"])
            if any(current == seen for seen, _ in chain):
                refuse()
        # The root first; each fork behind its parent's projection.
        snapshot: CompletedSnapshot | None = None
        for current, parent in reversed(chain):
            own = _capture_own(
                storage, current, fork_at=None if parent is None else parent["at"]
            )
            if snapshot is None or parent is None:
                snapshot = own
            else:
                snapshot = _inherit(snapshot, parent["at"], own)
        assert snapshot is not None
        return snapshot
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        refuse()


def _inherit(
    parent: CompletedSnapshot, at: object, own: CompletedSnapshot
) -> CompletedSnapshot:
    """``own`` behind the parent's projection through the fork entry ``at``."""
    at = safe_integer(at)
    messages = tuple(m for m in parent.messages if m.entry_id <= at)
    # A display's ``after`` counts the parent's messages before it, some of
    # which may be past the fork entry (a tool round's results committed
    # after a display recorded during the round): count the kept ones.
    kept = [0]
    for m in parent.messages:
        kept.append(kept[-1] + (m.entry_id <= at))
    displays = tuple(
        CompletedDisplay(d.entry_id, d.commit_seq, d.kind, d.data, kept[d.after])
        for d in parent.displays
        if d.entry_id <= at
    )
    rounds = tuple(
        r
        for r in parent.rounds
        if r.assistant_id <= at and all(i <= at for i in r.result_ids)
    )
    shift = len(messages)
    return CompletedSnapshot(
        own.conversation_id,
        own.revision,
        own.publication_seq,
        messages + own.messages,
        rounds + own.rounds,
        own.outcomes,
        own.usage,
        own.runs,
        displays
        + tuple(
            CompletedDisplay(d.entry_id, d.commit_seq, d.kind, d.data, d.after + shift)
            for d in own.displays
        ),
        own.tools,
        own.nested_tools,
        own.pending_input_count,
    )


def _capture_own(
    storage: Storage, cid: int, *, fork_at: int | None
) -> CompletedSnapshot:
    try:
        entries, rows = _rows(storage, cid, forked=fork_at is not None)
        # Storage scans newest first. Include unpainted system/seed/compaction
        # entries and the inherited fork point before the first own entry.
        previous = fork_at
        predecessors = {}
        for record in reversed(entries):
            predecessors[record.id] = previous
            previous = record.id
        index = document(storage, ORDER_DOC, cid) or {"rounds": {}}
        ordered = _ordered(storage, cid, entries, rows, index)
        usage = document(storage, USAGE_DOC, cid)
        messages: list[CompletedMessage] = []
        displays: list[CompletedDisplay] = []
        for entry in ordered:
            # Imported native history (DE41) is context, not a committed
            # row of this conversation's runs; it projects nothing.
            if entry.to_tree()["kind"] in (
                CHILD_KIND,
                SEED_KIND,
                SYSTEM_KIND,
                "pi.compaction",
            ):
                # An agent's ``pi.system`` entries (DE21c) are prompt
                # state; a product run with an agent source writes them
                # (DE25c). A placed summary (DE29c) is the context's new
                # start; conversation views show it from DE29g. None
                # projects a message.
                continue
            message = _message(storage, cid, entry, predecessors[entry.id])
            if message is not None:
                messages.append(message)
            elif (display := _display(storage, cid, entry, len(messages))) is not None:
                displays.append(display)
        return CompletedSnapshot(
            cid,
            0,
            None,
            tuple(messages),
            tuple(
                ClosedRound(int(key), tuple(ids))
                for key, ids in index["rounds"].items()
            ),
            tuple(
                TerminalOutcome(
                    row["id"],
                    row["kind"],
                    row["version"],
                    OwnedJson(row["state"]["outcome"]),
                )
                for row in rows
                if row["state"]["status"] == "terminal"
            ),
            None if usage is None else OwnedJson(usage),
            _runs(storage, cid),
            tuple(displays),
            *_live(storage, cid, entries, rows, index),
            pending_input_count=_pending_inputs(storage, cid),
        )
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        refuse()


def _live(
    storage: Storage,
    cid: int,
    entries: tuple[EntryRecord, ...],
    rows: list[Tree],
    index: Tree,
) -> tuple[tuple[ToolSlot, ...], tuple[NestedToolSlot, ...]]:
    """The open rounds' slots and their nested calls (Pi ``pi.live``)."""
    by_id = {entry.id: entry for entry in entries}
    by_task = {row["id"]: row for row in rows}
    tools: list[ToolSlot] = []
    for parent in rows:
        if not generation_row(parent):
            continue
        found = _open_round(storage, cid, parent, by_id)
        if found is None or str(found[0]) in index["rounds"]:
            continue
        assistant_id, slots = found
        tree = cast(Tree, by_id[assistant_id].to_tree())
        assistant = decode_canonical(tree["model"][0])
        assert type(assistant) is AgentAssistantMessage
        calls = assistant.tool_calls

        def result_of(
            at: int,
            parent: Tree = parent,
            assistant_id: int = assistant_id,
            slots: list[Tree] = slots,
            calls: Any = calls,
        ) -> int | None:
            return child_result_id(
                parent, assistant_id, calls[at], slots[at], rows, by_id
            )

        tools.extend(
            round_slots(
                storage,
                assistant_id,
                [(c.provider_correlation_id, c.tool_name) for c in calls],
                slots,
                by_task,
                result_of,
            )
        )
    return tuple(tools), tuple(nested_slots(storage, by_task))
