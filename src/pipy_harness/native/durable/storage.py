"""Synchronous Storage port and owned DTOs for detached backend ingress.

Memory and SQLite implement supplied base/delta writes, document history at
a point and ``document.copy`` (DE27a).
Accepting a DTO is not a capability claim: a bounded backend refuses a whole
commit call that holds an unsupported write. Session admission/cancellation
belongs to DE02b.

Release 1.5 commits batches (bridge R15-3): ``Storage.commit(batches, receive)``
stores each batch as one atomic commit with its own seq, reports each stored
batch to ``receive(index, seq)`` and returns a ``CommitResult``.
``commit_writes`` commits one batch for code that writes a Storage directly.
Source: Pi types.ts:753–910,1179–1306 (1.3.0); types.ts:1313–1360 and
testing/commit-writes.ts at release 1.5.0 (MIT, copyright2025 Mario Zechner).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import (
    Any,
    ClassVar,
    Generic,
    Literal,
    Protocol,
    TypeAlias,
    TypeVar,
    cast,
)

from .codec import OwnedJson
from .records import (
    RECORD_TYPES,
    ConversationId,
    ConversationRecord,
    DocumentCreate,
    DocumentId,
    DocumentRecord,
    EntryId,
    EntryRecord,
    Record,
    RecordError,
    Seq,
    SubmissionId,
    SubmissionRecord,
    TaskId,
    TaskRecord,
    array,
    choice,
    flag,
    numeric_fields,
    optional_checks,
    safe_integer,
    scope,
    shape,
    text,
)

ScanOrder: TypeAlias = Literal["ascending", "descending"]
DocumentPoint: TypeAlias = Seq | Literal["current"]
Receive: TypeAlias = Callable[[int, Seq], None]
"""A commit call's durability receipt: ``receive(index, seq)`` per stored batch."""


class StorageRequestError(ValueError):
    """Invalid caller request; distinct from a fatal backend failure."""


class StorageClosedError(RuntimeError):
    """The backend has sealed resource ownership."""


class UnsupportedStorageOperation(StorageRequestError):
    """A declared later capability has not been implemented by this backend."""


def point(value: object) -> None:
    if value != "current":
        safe_integer(value)


@dataclass(frozen=True, slots=True)
class Cursor:
    after: int
    order: ScanOrder | None = None

    def __post_init__(self) -> None:
        safe_integer(self.after, positive=False)
        if self.order is not None:
            choice(self.order, {"ascending", "descending"})


T = TypeVar("T", bound=Record, covariant=True)


@dataclass(frozen=True, slots=True)
class Page(Generic[T]):
    items: tuple[T, ...]
    next: Cursor | None = None

    def __post_init__(self) -> None:
        if type(self.items) is not tuple:
            raise StorageRequestError("Page items must be an immutable tuple")
        if any(type(item) not in RECORD_TYPES.values() for item in self.items):
            raise StorageRequestError("Page requires concrete owned records")
        if self.next is not None and type(self.next) is not Cursor:
            raise StorageRequestError("Expected owned continuation cursor")


@dataclass(frozen=True, slots=True, init=False, repr=False)
class Query:
    kind: ClassVar[str] = "abstract"
    _value: OwnedJson = field(repr=False)

    def __init__(self, value: object) -> None:
        owned = OwnedJson(value)
        query = cast(dict[str, object], owned.thaw())
        _query(self.kind, query)
        object.__setattr__(self, "_value", owned)

    def to_tree(self) -> dict[str, object]:
        return cast(dict[str, object], self._value.thaw())

    def __repr__(self) -> str:
        return f"{type(self).__name__}(<private query>)"


class ConversationQuery(Query):
    __slots__ = ()
    kind = "conversation"


class EntryQuery(Query):
    __slots__ = ()
    kind = "entry"


class TaskQuery(Query):
    __slots__ = ()
    kind = "task"


class SubmissionQuery(Query):
    __slots__ = ()
    kind = "submission"


class DocumentQuery(Query):
    __slots__ = ()
    kind = "document"


class DocumentAddress(Query):
    __slots__ = ()
    kind = "address"


def _query(kind: str, value: dict[str, object]) -> None:
    required, optional = {
        "conversation": (set(), {"ownerConversationId", "ownerTaskId", "order"}),
        "entry": ({"conversationId"}, {"minEntryId", "maxEntryId", "order"}),
        "task": (
            set(),
            {
                "conversationId",
                "kind",
                "status",
                "abortRequested",
                "background",
                "order",
            },
        ),
        "submission": (set(), {"conversationId", "status", "order"}),
        "document": ({"scope", "at"}, {"kind"}),
        "address": ({"scope", "kind"}, {"key"}),
    }.get(kind, ({"invalid"}, set()))
    shape(value, required, optional)
    optional_checks(
        value,
        {
            "conversationId",
            "ownerConversationId",
            "ownerTaskId",
            "minEntryId",
            "maxEntryId",
        },
        safe_integer,
    )
    optional_checks(value, {"kind", "key"}, text)
    optional_checks(value, {"background", "abortRequested"}, flag)
    _query_discriminants(kind, value)


def _query_discriminants(kind: str, value: dict[str, object]) -> None:
    if "order" in value:
        choice(value["order"], {"ascending", "descending"})
    if "status" in value:
        allowed = (
            {"queued", "placed", "done", "unanswered"}
            if kind == "submission"
            else {"pending", "running", "waiting", "sleeping", "completing", "terminal"}
        )
        choice(value["status"], allowed)
    if "scope" in value:
        scope(value["scope"])
    if "at" in value:
        point(value["at"])


def _content(value: object, *, base_only: bool = False) -> None:
    item = shape(value, {"kind", "version"}, {"value", "ops"})
    kind = choice(item["kind"], {"base"} if base_only else {"base", "delta"})
    shape(item, {"kind", "version", "value" if kind == "base" else "ops"})
    numeric_fields(item)
    if kind == "base" and type(item["value"]) is not dict:
        raise RecordError("Document base requires an object")
    if kind == "delta":
        array(item["ops"])


# -- write heads (DE28f) ------------------------------------------------------------
# Publication filters (internal commit followers, host commit observers such
# as the DE09 completed projection, line waits) ask the same few questions of
# every write of a commit. Thawing the whole write to answer them cost every
# watcher the write's full size, O(W x H) per publication (the DE09
# publication cost debt, docs/durable-completed-projection.md). A write
# derives its ``WriteHead`` once, from the tree it already thaws to validate
# itself, and a filter thaws a write only when it needs the record.

_RECORD_TABLES = frozenset({"conversation", "entry", "task", "submission"})


@dataclass(frozen=True, slots=True)
class WriteHead:
    """``type`` is the write's (``entry``, ``document.change``, ...).

    For a record write ``id`` is the record's and ``conversation_id`` its
    ``conversationId`` (a conversation's own ID for a conversation without
    one); document writes carry neither. ``terminal`` is set for a task write
    whose state is terminal and ``owner_task_id`` for a conversation a task
    owns.
    """

    type: str
    id: int | None = None
    conversation_id: int | None = None
    terminal: bool = False
    owner_task_id: int | None = None


def write_head(tree: dict[str, Any]) -> WriteHead:
    """The head of a validated write tree."""
    kind = tree["type"]
    if kind not in _RECORD_TABLES:
        return WriteHead(kind)
    row = tree["value"]
    record_id = row["id"]
    if kind == "conversation":
        owner = row.get("owner")
        return WriteHead(
            kind,
            record_id,
            row.get("conversationId", record_id),
            owner_task_id=owner.get("taskId") if isinstance(owner, dict) else None,
        )
    if kind == "task":
        return WriteHead(
            kind,
            record_id,
            row.get("conversationId"),
            terminal=row["state"]["status"] == "terminal",
        )
    return WriteHead(kind, record_id, row.get("conversationId"))


@dataclass(frozen=True, slots=True, init=False, repr=False)
class StorageWrite:
    _value: OwnedJson = field(repr=False)
    _head: WriteHead = field(repr=False, compare=False)

    def __init__(self, value: object) -> None:
        owned = OwnedJson(value)
        tree = cast(dict[str, Any], owned.thaw())
        _write(tree)
        object.__setattr__(self, "_value", owned)
        object.__setattr__(self, "_head", write_head(tree))

    @property
    def head(self) -> WriteHead:
        """Table, record, conversation and task state, without a thaw (DE28f)."""
        return self._head

    def to_tree(self) -> dict[str, object]:
        return cast(dict[str, object], self._value.thaw())

    def __repr__(self) -> str:
        return "StorageWrite(<private write>)"


def _write(value: dict[str, object]) -> None:
    item = shape(value, {"type"}, {"value", "record", "content", "source", "id"})
    kind = choice(
        item["type"],
        {
            "conversation",
            "entry",
            "task",
            "submission",
            "document.create",
            "document.change",
            "document.retire",
            "document.copy",
        },
    )
    if kind in {"conversation", "entry", "task", "submission"}:
        shape(item, {"type", "value"})
        RECORD_TYPES[kind](item["value"])
    else:
        _document_write(kind, item)


def _document_write(kind: str, item: dict[str, object]) -> None:
    fields = {
        "document.create": {"record", "content"},
        "document.copy": {"record", "source"},
        "document.change": {"id", "content"},
        "document.retire": {"id"},
    }[kind]
    shape(item, {"type"} | fields)
    if "record" in fields:
        DocumentCreate(item["record"])
    if "id" in fields:
        safe_integer(item["id"])
    if "content" in fields:
        _content(item["content"], base_only=kind == "document.create")
    if "source" in fields:
        source = shape(item["source"], {"id", "at"})
        safe_integer(source["id"])
        point(source["at"])


@dataclass(frozen=True, slots=True)
class EntryLookup:
    entry: EntryRecord
    commit_seq: Seq

    def __post_init__(self) -> None:
        if type(self.entry) is not EntryRecord:
            raise RecordError("Expected owned entry")
        safe_integer(self.commit_seq)


@dataclass(frozen=True, slots=True, init=False, repr=False)
class StoredDocument:
    _value: OwnedJson = field(repr=False)

    def __init__(self, value: object) -> None:
        owned = OwnedJson(value)
        item = shape(owned.thaw(), {"record", "version", "value", "deltasSinceBase"})
        DocumentRecord(item["record"])
        numeric_fields(item)
        count = item["deltasSinceBase"]
        if type(count) is not int or count < 0 or type(item["value"]) is not dict:
            raise RecordError("Invalid materialized document shape")
        object.__setattr__(self, "_value", owned)

    def to_tree(self) -> dict[str, object]:
        return cast(dict[str, object], self._value.thaw())


@dataclass(frozen=True, slots=True)
class CommitResult:
    """What one ``Storage.commit()`` call stored (Pi ``CommitResult``).

    ``stored`` counts the durable batches. ``refused`` is the error with which
    Durable's own checks refused the next batch, or ``None`` when every batch
    of the call was stored.
    """

    stored: int
    refused: Exception | None = None

    def __post_init__(self) -> None:
        if type(self.stored) is not int or self.stored < 0:
            raise TypeError("Expected a non-negative stored batch count")
        if self.refused is not None and not issubclass(type(self.refused), Exception):
            raise TypeError("Expected an Exception refusal")


class Storage(Protocol):
    """Shared synchronous port; each backend documents its supported operations.

    ``commit(batches, receive)`` is Pi 1.5's ``commit(batches, receive,
    context)``. ``batches`` is a non-empty tuple of write tuples; every batch the
    Session sends has at least one write (Pi stores an empty one anyway). Each
    batch is one atomic commit with its own seq, checked against the state the
    batches before it left. The first batch that Durable's own checks refuse
    (global IDs, document actions, sequence exhaustion) is not stored, nor any
    batch after it; the result counts the stored batches and carries the
    refusal. Any other failure raises, and the outcome is unknown: SQLite rolls
    the whole call back, while Memory, which stores each batch at once, keeps
    the batches before it. ``receive(index, seq)`` runs once per stored batch,
    in order, on the calling thread, after the batches are durable and before
    ``commit`` returns, outside the backend's lock; receipts made before a raise
    stand. The Session sends one batch per call (bridge deviation D1).

    ``mint_id()`` returns an ID greater than every ID minted since this storage
    was opened and every ID stored, also across reopen. An ID minted but not
    stored may be minted again after a reopen.
    """

    def commit(
        self, batches: tuple[tuple[StorageWrite, ...], ...], receive: Receive
    ) -> CommitResult: ...
    def mint_id(self) -> int: ...
    def conversation(self, id: ConversationId) -> ConversationRecord | None: ...
    def scan_conversations(
        self, query: ConversationQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[ConversationRecord]: ...
    def entry(
        self, id: EntryId, *, conversation_id: ConversationId | None = None
    ) -> EntryLookup | None: ...
    def find_latest_head_marker(
        self,
        conversation_id: ConversationId,
        at_or_before_entry_id: EntryId | None = None,
    ) -> EntryRecord | None: ...
    def scan_entries(
        self, query: EntryQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]: ...
    def task(self, id: TaskId) -> TaskRecord | None: ...
    def scan_tasks(
        self, query: TaskQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[TaskRecord]: ...
    def submission(self, id: SubmissionId) -> SubmissionRecord | None: ...
    def scan_submissions(
        self, query: SubmissionQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[SubmissionRecord]: ...
    def submission_by_request(
        self, conversation_id: ConversationId, request_id: str
    ) -> SubmissionRecord | None: ...
    def find_document(
        self, address: DocumentAddress, at: DocumentPoint = "current"
    ) -> DocumentRecord | None: ...
    def document(
        self, id: DocumentId, at: DocumentPoint = "current"
    ) -> StoredDocument | None: ...
    def scan_documents(
        self, query: DocumentQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[DocumentRecord]: ...
    def close(self) -> None: ...


def commit_writes(storage: Storage, writes: tuple[StorageWrite, ...]) -> Seq:
    """Commit ``writes`` as one batch: its seq, or raise its refusal.

    Pi 1.5 ``commitWrites`` (``@earendil-works/pi-durable/testing``), for tests
    and tools that seed or write a Storage directly; the Session commits on its
    line instead. A result that contradicts its receipts raises
    ``RuntimeError``.
    """
    receipts: list[Seq] = []
    result = storage.commit((writes,), lambda _index, seq: receipts.append(seq))
    if result.stored == 0:
        if result.refused is None:
            raise RuntimeError("Storage stored nothing and refused nothing")
        raise result.refused
    if result.stored != 1 or len(receipts) != 1:
        raise RuntimeError("Storage committed without adopting the batch")
    return receipts[0]
