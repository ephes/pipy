"""Private conversation inbox admission, withdrawal and boundaries (Pi v1.5.0).

Admission and withdrawal run inside a Session transaction. The generation's
postTools and final boundaries consume the queued items (inbox.ts
prepareBoundary/applyBoundary). The product entry point for busy input
remains gated.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, cast

from pipy_harness.native.agent.content import ImageContent, ProductContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .documents import Doc, define_doc
from .fork_context import avisible_entry, avisible_input, visible_input
from .generation_tasks import GENERATION_NAME
from .legacy_import import SEED_KIND
from .product_values import DurableProductError
from .records import OMITTED, SubmissionRecord, entry_draft, safe_integer
from .session_core import AsyncTx, SyncTx
from .storage import TaskQuery
from .submissions import request_key, same_type

Mode = Literal["steer", "followUp", "write"]
QueueMode = Literal["all", "one-at-a-time"]
QueueModes = tuple[QueueMode, QueueMode]
# Pi HarnessSettings steeringMode/followUpMode defaults.
DEFAULT_QUEUE_MODES: QueueModes = ("one-at-a-time", "one-at-a-time")
INBOX: Doc[dict[str, Any]] = define_doc(
    "pi.inbox",
    1,
    "conversation",
    lambda: {"items": []},
    "latest",
    "initial",
    checkpoint_when=lambda value, _ops, _info: (
        not cast(dict[str, Any], value.thaw())["items"]
    ),
)


def _busy(tx: SyncTx, cid: int) -> bool:
    query = TaskQuery(
        {"conversationId": cid, "kind": GENERATION_NAME, "order": "descending"}
    )
    cursor = None
    while True:
        page = tx.scan_tasks(query, 64, cursor)
        if any(
            cast(dict[str, Any], row.to_tree()["state"])["status"] != "terminal"
            for row in page.items
        ):
            return True
        cursor = page.next
        if cursor is None:
            return False


def _input_entry(mode: Mode, entry: object) -> dict[str, Any]:
    if entry is None:
        return {}
    if mode == "write" or type(entry) is not dict:
        raise DurableProductError("invalid_request")
    kind = entry.get("kind")
    if type(kind) is not str or not kind or kind.startswith("pi."):
        raise DurableProductError("invalid_request")
    # Only the application's kind and display data accompany a queued input.
    picked = {k: entry[k] for k in ("kind", "data") if k in entry}
    return {"entry": picked}


def admit(
    tx: SyncTx,
    cid: int,
    mode: Mode,
    payload: object,
    *,
    request_id: str | None = None,
    input_entry: object = None,
) -> SubmissionRecord:
    """Return a known submission or atomically append/queue one private draft."""
    if mode not in ("steer", "followUp", "write"):
        raise DurableProductError("invalid_request")
    extra = _input_entry(mode, input_entry)
    kind = "write" if mode == "write" else "input"
    key = request_key(request_id)
    if key is not None:
        known = same_type(tx.submission_by_request(cid, key), kind)
        if known is not None:
            return known
    if kind == "input":
        user_message(payload)
    extra = cast(dict[str, Any], OwnedJson(extra).thaw())
    payload = OwnedJson(payload).thaw()
    fields = {
        "conversationId": cid,
        "type": kind,
        "requestId": key if key is not None else OMITTED,
    }
    items = tx.doc(INBOX, conversation_id=cid)["items"]
    if mode == "write":
        entry = _write_entry(tx, cid, payload)
        reset_queued = any(
            item["mode"] == "write" and item["entry"].get("head") == "self"
            for item in items
        )
        display_only = not ({"model", "head", "edits"} & entry.keys())
        if (display_only and not reset_queued) or (not items and not _busy(tx, cid)):
            return _append_write(tx, cid, fields, entry)
    elif not items and not _busy(tx, cid):
        # Idle input needs DE18b's placement and run admission in its own commit.
        raise DurableProductError("not_supported")
    row = tx.create_submission({**fields, "status": "queued"})
    member = "entry" if kind == "write" else "content"
    items.append({"id": row.id, "mode": mode, member: payload, **extra})
    return row


def _write_entry(tx: SyncTx, cid: int, payload: object) -> dict[str, object]:
    """A placeable write whose numeric head names a committed ``pi.user``
    input visible from the conversation (in a fork also an inherited one,
    DE30c ``visible_input``)."""
    entry = entry_draft(payload)
    if not supported_write(entry):
        raise DurableProductError("not_supported")
    if type(entry.get("head")) is int and not visible_input(
        tx, cast(int, entry["head"]), cid
    ):
        raise DurableProductError("invalid_request")
    return entry


def _append_write(
    tx: SyncTx, cid: int, fields: dict[str, Any], entry: dict[str, object]
) -> SubmissionRecord:
    head = entry.get("head")
    if type(head) is int:
        marker = tx.latest_head_marker(cid)
        if marker is not None and head < safe_integer(marker.to_tree()["head"]):
            return tx.create_submission(
                {**fields, "status": "unanswered", "reason": "stale"}
            )
    written = tx.append_entry(cid, entry)
    return tx.create_submission({**fields, "status": "done", "entry": written.id})


def withdraw(
    tx: SyncTx, cid: int, sid: int
) -> Literal["not_found", "already_placed", "settled", "aborted"]:
    record = tx.submission(sid)
    if record is None or record.to_tree()["conversationId"] != cid:
        return "not_found"
    status = record.to_tree()["status"]
    if status == "placed":
        return "already_placed"
    if status != "queued":
        return "settled"
    items = tx.doc(INBOX, conversation_id=cid)["items"]
    for i, item in enumerate(items):
        if item["id"] == sid:
            del items[i]
            tx.settle_submission(sid, {"status": "unanswered", "reason": "aborted"})
            return "aborted"
    raise DurableProductError("incompatible")


@dataclass(frozen=True, slots=True)
class AbortResult:
    """What a conversation abort did besides marking tasks (Pi
    ``ConversationAbortResult``): the queued inputs its commit withdrew, each
    settled ``unanswered`` (``aborted``), so a host can hand them back.

    Each is a Pi ``WithdrawnInput``: the inbox item (``id``, ``mode``,
    ``content`` and, when given, ``entry``) with its ``conversationId``; the
    conversation's own and those of the others the abort reached, each
    conversation's in ID order.
    """

    withdrawn: tuple[dict[str, Any], ...] = ()


async def withdraw_aborted_inputs(tx: AsyncTx, cid: int) -> list[dict[str, Any]]:
    """Pi withdrawAbortedInputs, for an abort and an abort cascade: as
    :func:`withdraw_queued_inputs` with ``aborted``, except the inputs
    submitted with ``onAbort: "keep"``, which stay queued as a failed run
    leaves its queue. Returns what it withdrew, in ID order."""
    return await _withdraw_inputs(tx, cid, "aborted", kept=True)


async def withdraw_queued_inputs(tx: AsyncTx, cid: int, reason: str) -> None:
    """Pi withdrawQueuedInputs, for afterFailedRun ``withdraw``: settle every
    queued input ``unanswered`` with ``reason`` and remove its item; queued
    writes stay for a later boundary."""
    await _withdraw_inputs(tx, cid, reason, kept=False)


async def _withdraw_inputs(
    tx: AsyncTx, cid: int, reason: str, *, kept: bool
) -> list[dict[str, Any]]:
    from .submissions import doc_stored

    if not doc_stored(tx, INBOX, cid):
        return []
    items = (await tx.doc(INBOX, conversation_id=cid))["items"]
    stored = cast(list[dict[str, Any]], items.snapshot().thaw())
    withdrawn: list[dict[str, Any]] = []
    for index in range(len(stored) - 1, -1, -1):
        item = stored[index]
        if item["mode"] == "write" or (kept and item.get("onAbort") == "keep"):
            continue
        tx.settle_submission(item["id"], {"status": "unanswered", "reason": reason})
        withdrawn.append({"conversationId": cid, **item})
        del items[index]
    return withdrawn[::-1]


def supported_write(entry: dict[str, Any]) -> bool:
    """Whether native history and the completed projection can read a write.

    An application kind with at most one user or assistant model message.
    Generation derives context edits since DE20c, but the completed
    projection reads none before DE27. Assistant tool calls need their
    results in the same round; built-in kinds and multi-message entries need
    DE20/DE27 projection. The imported-history seed kind (DE41) is reserved:
    generation and the projection give it its own meaning. The one built-in
    write is Pi's reset (DE30a, ``_reset_write``).
    """
    kind = entry.get("kind")
    if kind == "pi.reset":
        return _reset_write(entry)
    if (
        type(kind) is not str
        or kind.startswith("pi.")
        or kind == SEED_KIND
        or entry.get("edits")
    ):
        return False
    model = entry.get("model", [])
    if type(model) is not list or len(model) > 1:
        return False
    try:
        decoded = [decode_canonical(arena) for arena in model]
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return False
    # An assistant call needs its results in the same round (DE20).
    return all(
        type(message) is AgentUserMessage
        or (type(message) is AgentAssistantMessage and not message.tool_calls)
        for message in decoded
    )


def _reset_write(entry: dict[str, Any]) -> bool:
    """Pi's ``ResetEntry`` exactly as ``Conversation.reset`` writes it
    (DE30a): ``head: "self"`` and no model or exactly one user message,
    nothing else.
    Every other ``pi.*`` write stays refused."""
    if entry.get("head") != "self" or not entry.keys() <= {"kind", "head", "model"}:
        return False
    if "model" not in entry:
        return True
    model = entry["model"]
    if type(model) is not list or len(model) != 1:
        return False
    try:
        return type(decode_canonical(model[0])) is AgentUserMessage
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return False


def user_message(content: object) -> AgentUserMessage:
    """The user message a queued input places: Pi ``UserInput``, its text,
    or (DE44n) one text block followed by image blocks."""
    try:
        if type(content) is str:
            return AgentUserMessage(ProductContent(content))
        if type(content) is not list or len(content) < 2:
            raise TypeError("Queued input content is text or blocks")
        first, *images = content
        if first != {"type": "text", "text": first.get("text")} or any(
            set(block) != {"type", "data", "mimeType"} or block["type"] != "image"
            for block in images
        ):
            raise TypeError("Queued input blocks are one text and images")
        return AgentUserMessage(
            ProductContent(first["text"]),
            tuple(ImageContent(block["data"], block["mimeType"]) for block in images),
        )
    except (TypeError, ValueError, AttributeError):
        raise DurableProductError("invalid_request") from None


def user_input(message: AgentUserMessage) -> str | list[dict[str, str]]:
    """Pi ``UserInput`` of ``message``, as a queued item stores it."""
    if not message.images:
        return message.content.value
    return [
        {"type": "text", "text": message.content.value},
        *(
            {"type": "image", "data": image.data, "mimeType": image.mime_type}
            for image in message.images
        ),
    ]


def input_entry(message: AgentUserMessage, entry: object) -> dict[str, Any]:
    """Pi appendInput: ``entry``'s kind and data, or ``pi.user``, with ``message``."""
    model = [encode_canonical(message)]
    if entry is None:
        return {"kind": "pi.user", "model": model}
    picked = cast(dict[str, Any], entry)
    return {**picked, "model": model}


@dataclass(slots=True)
class Boundary:
    """What a boundary reads before the commit's first table write."""

    conversation_id: int
    items: Any
    queued: list[dict[str, Any]]
    steering: QueueMode
    follow_up: QueueMode
    # Start of the active range; advanced by heads written in this commit.
    head: int | None
    # Items an earlier private admission queued in a shape never placed.
    unusable: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class PlacedUser:
    id: int
    entry: int
    message: AgentUserMessage


@dataclass(frozen=True, slots=True)
class BoundaryResult:
    users: tuple[PlacedUser, ...]
    first: int | None
    reset: bool
    # (submission ID, entry ID) of each write placed, in placement order.
    writes: tuple[tuple[int, int], ...] = ()


def queue_modes(value: object) -> QueueModes:
    if (
        type(value) is not tuple
        or len(value) != 2
        or any(mode not in ("all", "one-at-a-time") for mode in value)
    ):
        raise ValueError("Queue modes are all or one-at-a-time")
    return cast(QueueModes, value)


async def prepare_boundary(tx: AsyncTx, cid: int, modes: QueueModes) -> Boundary:
    """Read the head and the ordered inbox; callers do this before table writes.

    The product settings document's queue modes, when stored, replace the
    host's ``modes`` (DE43c5)."""
    from .product_settings import boundary_modes

    marker = await tx.latest_head_marker(cid)
    head = None if marker is None else safe_integer(marker.to_tree()["head"])
    inbox = await tx.doc(INBOX, conversation_id=cid)
    items = inbox["items"]
    queued = cast(list[dict[str, Any]], items.snapshot().thaw())
    steering, follow_up = await boundary_modes(tx, queue_modes(modes))
    unusable = set()
    for item in queued:
        if item["mode"] != "write":
            if not _text(item["content"]):
                unusable.add(item["id"])
            continue
        target = item["entry"].get("head")
        if item["entry"].get("kind") == "pi.compaction":
            # DE29c: a summary the compaction's internal admission queued.
            # DE30d: its head is an entry visible here, in a fork also an
            # inherited one (Pi "compacts a fork whose cut falls on a parent
            # entry").
            from .compaction_placement import summary_write

            if not summary_write(item["entry"]) or not await avisible_entry(
                tx, target, cid
            ):
                unusable.add(item["id"])
        elif not supported_write(item["entry"]):
            unusable.add(item["id"])
        elif type(target) is int and not await avisible_input(tx, target, cid):
            unusable.add(item["id"])
    return Boundary(cid, items, queued, steering, follow_up, head, frozenset(unusable))


def _text(content: object) -> bool:
    try:
        user_message(content)
    except DurableProductError:
        return False
    return True


def has_queued_reset(items: list[dict[str, Any]]) -> bool:
    return any(
        item["mode"] == "write" and item["entry"].get("head") == "self"
        for item in items
    )


async def apply_boundary(
    tx: AsyncTx, boundary: Boundary, at: Literal["postTools", "final"]
) -> BoundaryResult:
    """Place every write, then the selected steers and (at final) follow-ups.

    A queued reset makes a postTools boundary final. Writes land first, each
    stale head settling unanswered; user items follow in ID order so items
    queued before a reset run in its context. The caller places the returned
    users in their run. Selected and stale items leave the inbox positionally.
    """
    cid, items = boundary.conversation_id, boundary.queued
    # Unusable items settle first and take no placement slot.
    dropped = [i for i, item in enumerate(items) if item["id"] in boundary.unusable]
    for index in dropped:
        tx.settle_submission(
            items[index]["id"], {"status": "unanswered", "reason": "not_supported"}
        )
    usable = [i for i in range(len(items)) if i not in dropped]
    # Only a reset that lands cuts the context.
    reset = has_queued_reset([items[i] for i in usable])
    final = at == "final" or reset

    def pick(mode: str, queue_mode: QueueMode) -> list[int]:
        found = [i for i in usable if items[i]["mode"] == mode]
        return found if queue_mode == "all" else found[:1]

    writes = [i for i in usable if items[i]["mode"] == "write"]
    users = pick("steer", boundary.steering)
    if final:
        users += pick("followUp", boundary.follow_up)
    users.sort()
    first: int | None = None
    written_writes: list[tuple[int, int]] = []
    for index in writes:
        item = items[index]
        draft = item["entry"]
        head = draft.get("head")
        if type(head) is int and boundary.head is not None and head < boundary.head:
            tx.settle_submission(
                item["id"], {"status": "unanswered", "reason": "stale"}
            )
            continue
        written = await tx.append_entry(cid, draft)
        if draft.get("kind") == "pi.compaction":
            from .compaction_placement import summary_landed

            await summary_landed(tx, cid)
        if head is not None:
            boundary.head = written.id if head == "self" else head
        tx.place_submission(item["id"], written.id)
        written_writes.append((item["id"], written.id))
        first = written.id if first is None else first
    placed: list[PlacedUser] = []
    for index in users:
        item = items[index]
        message = user_message(item["content"])
        written = await tx.append_entry(cid, input_entry(message, item.get("entry")))
        placed.append(PlacedUser(item["id"], written.id, message))
        first = written.id if first is None else first
    for index in sorted(dropped + writes + users, reverse=True):
        del boundary.items[index]
    return BoundaryResult(tuple(placed), first, reset, tuple(written_writes))
