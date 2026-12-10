"""Internal detached tables and current base/delta documents; no product factory.

Source-derived Pi durable 1.3.0 memory.ts/scan.ts, MIT (c)2025 Mario Zechner;
notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt. The batch ``commit`` follows
release 1.5.0 memory.ts, and so do document history at a point and
``document.copy`` (DE27a: ``materializeDocument``, ``resolveDocumentCopies``).
Like Pi's ``applyPreparedCommit``, a batch updates the stored state and its
sorted indexes in place instead of rebuilding them (DE-memidx); a journal
undoes a refused or interrupted batch. Session authority is not
implemented.
"""

from __future__ import annotations

import sys
from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from functools import partial
from threading import Lock
from typing import TypeAlias, TypeVar, cast

from .codec import OwnedJson
from .delta_ops import apply_operations
from .records import (
    RECORD_TYPES,
    SAFE_INTEGER,
    ConversationId,
    ConversationRecord,
    DocumentId,
    DocumentRecord,
    EntryId,
    EntryRecord,
    Record,
    Seq,
    SubmissionId,
    SubmissionRecord,
    TaskId,
    TaskRecord,
    safe_integer,
)
from .storage import (
    CommitResult,
    ConversationQuery,
    Cursor,
    DocumentAddress,
    DocumentPoint,
    DocumentQuery,
    EntryLookup,
    EntryQuery,
    Page,
    Query,
    Receive,
    ScanOrder,
    StorageClosedError,
    StorageRequestError,
    StorageWrite,
    StoredDocument,
    SubmissionQuery,
    TaskQuery,
)

T = TypeVar("T", bound=Record)
_K = TypeVar("_K")
_V = TypeVar("_V")


def _units(value: str) -> bytes:
    return value.encode("utf-16-be", "surrogatepass")


@dataclass(frozen=True, slots=True)
class _Revision:
    """One stored base or delta of a rewindable document, linked to the one before.

    Appending shares the older chain, so a commit copies nothing of it.
    """

    seq: int
    content: OwnedJson
    previous: _Revision | None


@dataclass
class _State:
    # A batch changes these in place under the storage lock, recording each
    # change in a ``_Journal`` that undoes it when the batch is refused. The
    # index lists are sorted ascending and never empty (Pi keeps sorted arrays).
    tables: dict[str, dict[int, Record]] = field(
        default_factory=lambda: {
            k: {} for k in ("conversation", "entry", "task", "submission")
        }
    )
    roles: dict[int, str] = field(default_factory=dict)
    entry_seqs: dict[int, int] = field(default_factory=dict)
    requests: dict[tuple[int, bytes], int] = field(default_factory=dict)
    owners: dict[tuple[str, int], list[int]] = field(default_factory=dict)
    statuses: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    entries: dict[int, list[int]] = field(default_factory=dict)
    heads: dict[int, list[int]] = field(default_factory=dict)
    documents: dict[int, StoredDocument] = field(default_factory=dict)
    addresses: dict[tuple[object, ...], int] = field(default_factory=dict)
    scopes: dict[tuple[object, ...], list[int]] = field(default_factory=dict)
    # Every incarnation at an address, in creation order: ascending for minted
    # IDs (Pi ``DocumentAddressIndex.ids``); at most one is alive at any seq.
    incarnations: dict[tuple[object, ...], list[int]] = field(default_factory=dict)
    # The revisions of each rewindable document, newest first (DE27a).
    history: dict[int, _Revision] = field(default_factory=dict)
    next_id: int = 2
    next_seq: int = 1
    # The seq of the batch that is changing the state; left set, that batch
    # was neither stored whole nor undone, the store refuses every later call
    # and no receipt for this seq is ever delivered (``_receive``).
    unsettled: int | None = None

    def detached(self) -> _State:
        """A copy whose later in-place changes leave this state as it is.

        Every map and index list is copied; records, stored documents and
        revisions never change and are shared. JSONL prepares its candidate on
        one (DE40b), and tests keep one as a crash image or as evidence.
        """

        def lists(index: dict[_K, list[int]]) -> dict[_K, list[int]]:
            return {key: list(ids) for key, ids in index.items()}

        return replace(
            self,
            tables={kind: dict(table) for kind, table in self.tables.items()},
            roles=dict(self.roles),
            entry_seqs=dict(self.entry_seqs),
            requests=dict(self.requests),
            owners=lists(self.owners),
            statuses=lists(self.statuses),
            entries=lists(self.entries),
            heads=lists(self.heads),
            documents=dict(self.documents),
            addresses=dict(self.addresses),
            scopes=lists(self.scopes),
            incarnations=lists(self.incarnations),
            history=dict(self.history),
        )


def _copy(record: T) -> T:
    return type(record)(record.to_tree())


_UNDO_ATTEMPTS = 8
_UNSETTLED = "MemoryStorage is unusable: a batch was neither stored nor undone"


class _Journal:
    """The inverse of each in-place change of one batch, newest last."""

    __slots__ = ("_undo",)

    def __init__(self) -> None:
        self._undo: list[Callable[[], object]] = []

    def put(self, mapping: dict[_K, _V], key: _K, value: _V) -> None:
        if key in mapping:
            self._undo.append(partial(mapping.__setitem__, key, mapping[key]))
        else:
            self._undo.append(partial(mapping.pop, key, None))
        mapping[key] = value

    def pop(self, mapping: dict[_K, _V], key: _K) -> None:
        self._undo.append(partial(mapping.__setitem__, key, mapping[key]))
        del mapping[key]

    def counter(self, state: _State, name: str, value: int) -> None:
        self._undo.append(partial(setattr, state, name, getattr(state, name)))
        setattr(state, name, value)

    # Each inverse is recorded before its change and tolerates the change not
    # having happened, so an exception between the two still undoes exactly.

    def insert(self, index: dict[_K, list[int]], key: _K, id: int) -> None:
        """Insert ``id`` into the sorted list at ``key``, creating it if needed."""
        ids = index.get(key)
        if ids is None:
            ids = []
            self.put(index, key, ids)
        self._undo.append(partial(_discard, ids, id))
        ids.insert(bisect_left(ids, id), id)

    def remove(self, index: dict[_K, list[int]], key: _K, id: int) -> None:
        """Remove ``id`` from the sorted list at ``key``; drop an emptied list."""
        ids = index[key]
        self._undo.append(partial(_restore, ids, id))
        del ids[bisect_left(ids, id)]
        if not ids:
            self.pop(index, key)

    def append(self, index: dict[_K, list[int]], key: _K, id: int) -> None:
        ids = index.get(key)
        if ids is None:
            ids = []
            self.put(index, key, ids)
        self._undo.append(partial(_unappend, ids, id))
        ids.append(id)

    def receipt(self, seqs: list[Seq], seq: Seq) -> None:
        """Record the batch's seq last, so a stored batch always has one."""
        self._undo.append(partial(_unappend, seqs, seq))
        seqs.append(seq)

    def undo(self) -> None:
        """Undo every recorded change, newest first.

        Every inverse is idempotent and leaves the journal only after it ran,
        so an undo stopped anywhere is completed by running it again; ``_store``
        does.
        """
        while self._undo:
            self._undo[-1]()
            self._undo.pop()


def _discard(ids: list[int], id: int) -> None:
    position = bisect_left(ids, id)
    if position < len(ids) and ids[position] == id:
        del ids[position]


def _restore(ids: list[int], id: int) -> None:
    position = bisect_left(ids, id)
    if position == len(ids) or ids[position] != id:
        ids.insert(position, id)


def _unappend(items: list[_V], item: _V) -> None:
    if items and items[-1] == item:
        items.pop()


def _index_keys(kind: str, value: dict[str, object]) -> list[tuple[str, object]]:
    """The ``_State`` index name and key each under which a record is listed."""
    if kind == "conversation":
        if "owner" not in value:
            return []
        owner = cast(dict[str, int], value["owner"])
        return [("owners", (key, owner[key])) for key in ("conversationId", "taskId")]
    if kind == "entry":
        conversation = cast(int, value["conversationId"])
        keys: list[tuple[str, object]] = [("entries", conversation)]
        return keys + [("heads", conversation)] if "head" in value else keys
    status = (
        value["status"]
        if kind == "submission"
        else cast(dict[str, object], value["state"])["status"]
    )
    return [("statuses", (kind, cast(str, status)))]


def _request(value: dict[str, object]) -> tuple[int, bytes] | None:
    return (
        (cast(int, value["conversationId"]), _units(cast(str, value["requestId"])))
        if "requestId" in value
        else None
    )


def _admit(batches: object, receive: object) -> list[list[dict[str, object]]]:
    """One commit call's exact ingress, for the whole call before any batch.

    A non-empty tuple of tuples of owned writes and a receipt callable. The
    Session never sends an empty batch; like Pi's backends, this one stores it
    as a commit.
    """
    if type(batches) is not tuple or any(
        type(batch) is not tuple or any(type(w) is not StorageWrite for w in batch)
        for batch in batches
    ):
        raise StorageRequestError("Expected a tuple of owned write tuples")
    if not batches:
        raise StorageRequestError("A commit call needs at least one batch")
    if not callable(receive):
        raise StorageRequestError("Expected a receipt callable")
    return [
        [write.to_tree() for write in batch]
        for batch in cast(tuple[tuple[StorageWrite, ...], ...], batches)
    ]


def _receive(
    receive: Receive,
    seqs: list[Seq],
    failure: BaseException | None,
    state: _State | None = None,
) -> None:
    """Deliver the stored batches' receipts in order, then raise ``failure``.

    Memory passes its ``state``: each seq is checked against
    ``state.unsettled`` right before its receipt,
    so a seq left behind by a batch neither stored nor undone is never
    delivered, however an interrupt cut the commit before this point (an
    interrupt can only drop receipts, never add one).
    """
    try:
        for index, seq in enumerate(seqs):
            if state is not None and seq == state.unsettled:
                break
            receive(index, seq)
    finally:
        if failure is not None:
            raise failure


def _store(
    state: _State,
    trees: list[dict[str, object]],
    seqs: list[Seq],
    seq: int | None = None,
) -> list[dict[str, object]]:
    """Durable's own checks of one admitted batch, applied to ``state`` in place.

    Every change is journaled; any exception, also a process-control one,
    undoes them all before it propagates, so a failure refuses just this batch
    and leaves ``state`` as it was (Pi 1.5 ``prepareCommit``). An undo that
    cannot finish (an inverse failing every retry, a second interrupt) leaves
    ``state.unsettled`` set instead, and the store refuses every later call
    (``MemoryStorage._open``). A stored
    batch's seq is appended to ``seqs`` as its last journaled change, so the
    state and the receipts stay together whatever interrupts them. The batch
    is stored at ``seq`` (JSONL replays a marker's own; default: the next)
    and its writes are returned with each ``document.copy`` resolved.
    """
    if seq is None:
        seq = state.next_seq
    if not state.next_seq <= seq <= SAFE_INTEGER:
        raise RuntimeError(f"Commit sequence {seq} does not strictly increase")
    trees = _resolve_copies(trees, lambda id, at: _stored_at(state, id, at))
    _claims(state, trees)
    actions = _document_actions(trees)
    journal = _Journal()
    try:
        # Set before the first change, cleared only once the batch is stored
        # with its receipt or fully undone: whatever ends this function in
        # between leaves it set, and the store refuses every later call
        # (``MemoryStorage._open``) instead of serving a state that equals no
        # committed one.
        # Only calls and stores in this block, no loop: a compiler may place
        # a loop's jump back (a signal check) outside the handler's range
        # (CPython 3.14 does for a loop's ``continue`` edge).
        state.unsettled = seq
        journal.counter(state, "next_seq", seq + 1)
        _write_tables(state, journal, trees, seq)
        live_counts = _store_documents(state, journal, actions, seq)
        _validate_document_candidate(state, live_counts)
        journal.receipt(seqs, Seq(seq))
        state.unsettled = None
    except BaseException:
        # A signal's exception (``KeyboardInterrupt``) is raised only where
        # CPython checks for pending calls: at a function's entry, a loop's
        # jump back and after a call (a Python trace function adds every
        # line). From the refusal to the ``try`` below there is none (local
        # stores only, no call: the retry is inline), so one signal anywhere
        # from the refusal to the end of the undo is caught and the undo
        # rerun. Anything that still ends the undo early (an inverse failing
        # _UNDO_ATTEMPTS times, a second signal on this loop's jump back, a
        # signal pending as an inverse fails: it is raised at the handler's
        # first call or the jump back) leaves ``unsettled`` set. The first process-control exception, the
        # refusal's own or one from the undo, propagates; else the refusal.
        interrupt: BaseException | None = None
        attempts = 0
        while attempts < _UNDO_ATTEMPTS:
            try:
                journal.undo()
                state.unsettled = None
                break
            except BaseException as error:  # noqa: BLE001 - raised after the undo
                if interrupt is None and not issubclass(type(error), Exception):
                    interrupt = error
                attempts += 1
        if interrupt is not None and issubclass(type(sys.exception()), Exception):
            raise interrupt
        raise
    return trees


def _claims(state: _State, trees: list[dict[str, object]]) -> None:
    claims: dict[int, str] = {}
    for write in trees:
        kind = cast(str, write["type"])
        if kind in {"document.change", "document.retire"}:
            continue
        document = kind == "document.create"
        id = cast(
            int, cast(dict[str, object], write["record" if document else "value"])["id"]
        )
        kind = "document" if document else kind
        existing, earlier = state.roles.get(id), claims.get(id)
        if kind in {"conversation", "entry", "document"}:
            if existing is not None:
                raise RuntimeError(f"ID {id} already belongs to {existing}")
            if earlier is not None:
                raise RuntimeError(f"ID {id} is written more than once")
        else:
            if existing is not None and existing != kind:
                raise RuntimeError(f"ID {id} already belongs to {existing}")
            if earlier is not None and earlier != kind:
                raise RuntimeError(f"ID {id} is written as two record types")
        claims[id] = kind


def _scope_key(value: dict[str, object]) -> tuple[object, ...]:
    kind = cast(str, value["kind"])
    return (kind,) if kind == "session" else (kind, value[kind + "Id"])


def _address_key(value: dict[str, object]) -> tuple[object, ...]:
    return (
        _scope_key(cast(dict[str, object], value["scope"])),
        _units(cast(str, value["kind"])),
        ("family", _units(cast(str, value["key"])))
        if "key" in value
        else ("singleton",),
    )


def _document_actions(trees: list[dict[str, object]]) -> dict[int, dict[str, object]]:
    actions: dict[int, dict[str, object]] = {}
    for write in trees:
        kind = write["type"]
        if kind not in {"document.create", "document.change", "document.retire"}:
            continue
        id = cast(
            int,
            cast(dict[str, object], write["record"])["id"]
            if kind == "document.create"
            else write["id"],
        )
        action = actions.setdefault(id, {})
        if kind == "document.retire":
            if action.get("retire"):
                raise RuntimeError(f"Document {id} is retired more than once")
            action["retire"] = True
        else:
            if "content" in action:
                raise RuntimeError(f"Document {id} has more than one content command")
            action["content"] = write["content"]
            if kind == "document.create":
                action["create"] = write["record"]
    return actions


def _materialize_current(
    stored: StoredDocument | None, id: int, action: dict[str, object], seq: int
) -> StoredDocument:
    existing = None if stored is None else stored.to_tree()
    if "create" not in action and existing is None:
        raise RuntimeError(f"Unknown document: {id}")
    if "create" in action and existing is not None:
        raise RuntimeError(f"Document {id} already exists")
    record = cast(dict[str, object], existing["record"]) if existing is not None else {}
    if "retiredAt" in record:
        raise RuntimeError(f"Document {id} is retired")
    if "create" in action:
        record = {**cast(dict[str, object], action["create"]), "createdAt": seq}
    content = cast(dict[str, object], action.get("content", {}))
    if content:
        if content["kind"] == "delta":
            if existing is None or existing["version"] != content["version"]:
                raise StorageRequestError(
                    "Document delta requires a matching base version"
                )
            # StorageWrite owns only the batch shape. Validate operations during
            # application, so an early path failure precedes later bad grammar.
            value = apply_operations(
                OwnedJson(existing["value"]), OwnedJson(content["ops"])
            ).thaw()
            count = cast(int, existing["deltasSinceBase"]) + 1
            version = existing["version"]
        else:
            value, count = content["value"], 0
            version = content["version"]
        materialized = {
            "record": record,
            "version": version,
            "value": value,
            "deltasSinceBase": count,
        }
    else:
        assert existing is not None
        materialized = existing
    if action.get("retire"):
        materialized = {**materialized, "record": {**record, "retiredAt": seq}}
    return StoredDocument(materialized)


def _store_documents(
    state: _State, journal: _Journal, actions: dict[int, dict[str, object]], seq: int
) -> dict[tuple[object, ...], int]:
    """Materialize and count every action against the addresses before the
    batch, then apply them; return the live count at each touched address."""
    live_counts: dict[tuple[object, ...], int] = {}
    prepared = []
    for id, action in actions.items():
        document = _materialize_current(state.documents.get(id), id, action, seq)
        record = cast(dict[str, object], document.to_tree()["record"])
        key = _address_key(record)
        current = state.addresses.get(key)
        count = live_counts.get(key, 0 if current is None else 1)
        if action.get("retire") and current == id:
            count -= 1
        if "create" in action and not action.get("retire"):
            count += 1
        live_counts[key] = count
        prepared.append((id, action, document, record, key))
    for id, action, document, record, key in prepared:
        journal.put(state.documents, id, document)
        if record.get("history") == "rewindable" and "content" in action:
            # Rewindable history keeps every revision (Pi spec 3.5); a
            # current-only document keeps just the materialized current value.
            revision = _Revision(
                seq, OwnedJson(action["content"]), state.history.get(id)
            )
            journal.put(state.history, id, revision)
        if "create" in action:
            journal.append(state.incarnations, key, id)
            journal.put(state.roles, id, "document")
            scope = _scope_key(cast(dict[str, object], record["scope"]))
            journal.insert(state.scopes, scope, id)
            if id >= state.next_id:
                journal.counter(state, "next_id", id + 1)
        # Source order can create a replacement before the old retirement.
        if action.get("retire") and state.addresses.get(key) == id:
            journal.pop(state.addresses, key)
        if "create" in action and not action.get("retire"):
            journal.put(state.addresses, key, id)
    return live_counts


def _validate_document_candidate(
    candidate: _State, live_counts: dict[tuple[object, ...], int]
) -> None:
    # Final cardinality, after all supported table/document preparation. A
    # late conflict/allocation fault here undoes the whole batch.
    if any(count > 1 for count in live_counts.values()):
        raise RuntimeError("Document address already has a current incarnation")


def _point(at: object) -> int | None:
    """An admitted document point: ``None`` for ``"current"``, else its seq."""
    # Admit exact built-ins before comparison/coercion/repr: invalid Python
    # objects must never execute caller hooks under the non-reentrant authority.
    if type(at) is str and at == "current":
        return None
    safe_integer(at)
    return cast(int, at)


def _alive_at(record: dict[str, object], at: int | None) -> bool:
    """The half-open lifetime ``createdAt <= at < retiredAt`` (Pi ``isAliveAt``)."""
    retired = cast(int | None, record.get("retiredAt"))
    if at is None:
        return retired is None
    return cast(int, record["createdAt"]) <= at and (retired is None or at < retired)


def _current_only(id: int, record: dict[str, object]) -> None:
    if record.get("history") != "rewindable":
        raise StorageRequestError(f"Document {id} does not retain historical content")


def _replay(
    record: dict[str, object], revisions: list[dict[str, object]]
) -> StoredDocument:
    """A base and the deltas after it, oldest first, as one stored document."""
    id = record["id"]
    if not revisions or revisions[0]["kind"] != "base":
        raise RuntimeError(f"Document {id} is missing a required base")
    base = revisions[0]
    value = OwnedJson(base["value"])
    for content in revisions[1:]:
        if content["kind"] != "delta" or content["version"] != base["version"]:
            raise RuntimeError(
                f"Document {id} crosses a stored version boundary without a base"
            )
        value = apply_operations(value, OwnedJson(content["ops"]))
    return StoredDocument(
        {
            "record": record,
            "version": base["version"],
            "value": value.thaw(),
            "deltasSinceBase": len(revisions) - 1,
        }
    )


def _stored_at(state: _State, id: int, at: int | None) -> StoredDocument | None:
    """Document ``id`` at ``at``; a current-only one refuses a numeric point."""
    stored = state.documents.get(id)
    if stored is None:
        return None
    tree = stored.to_tree()
    record = cast(dict[str, object], tree["record"])
    if at is not None:
        _current_only(id, record)
    if not _alive_at(record, at):
        return None
    if at is None:
        return stored
    revisions: list[dict[str, object]] = []
    revision = state.history.get(id)
    while revision is not None:
        if revision.seq <= at:
            content = cast(dict[str, object], revision.content.thaw())
            revisions.append(content)
            if content["kind"] == "base":
                break
        revision = revision.previous
    revisions.reverse()
    return _replay(record, revisions)


Read: TypeAlias = Callable[[int, int | None], StoredDocument | None]


class CopyRejected(RuntimeError):
    """A ``document.copy`` refused by its batch's checks; the cause says why."""


def _resolve_copies(
    trees: list[dict[str, object]], read: Read
) -> list[dict[str, object]]:
    """Each ``document.copy`` as a creation with its source's stored base.

    Pi ``resolveDocumentCopies``: the source is read as the batches before this
    one left it, must not be created, changed or retired by this batch and must
    match the copy's conversation record; any failure refuses the batch.
    """
    if not any(write["type"] == "document.copy" for write in trees):
        return trees
    changed: set[object] = set()
    for write in trees:
        if write["type"] in {"document.create", "document.copy"}:
            changed.add(cast(dict[str, object], write["record"])["id"])
        elif write["type"] in {"document.change", "document.retire"}:
            changed.add(write["id"])
    return [
        _copied(write, changed, read) if write["type"] == "document.copy" else write
        for write in trees
    ]


def _copied(
    write: dict[str, object], changed: set[object], read: Read
) -> dict[str, object]:
    record = cast(dict[str, object], write["record"])
    source = cast(dict[str, object], write["source"])
    try:
        if source["id"] in changed:
            raise RuntimeError(
                f"Fork source document {source['id']} is changed in the copy batch"
            )
        at = source["at"]
        stored = read(
            cast(int, source["id"]), None if at == "current" else cast(int, at)
        )
        if stored is None:
            raise RuntimeError(f"Fork source document {source['id']} cannot be read")
        found = stored.to_tree()
        original = cast(dict[str, object], found["record"])
        if any(
            cast(dict[str, object], tree["scope"])["kind"] != "conversation"
            for tree in (original, record)
        ) or any(
            (name in original, original.get(name)) != (name in record, record.get(name))
            for name in ("kind", "key", "history", "fork")
        ):
            raise RuntimeError(
                f"Fork source document {source['id']} does not match the copied record"
            )
    except Exception as error:
        raise CopyRejected(f"Document copy {record['id']} was rejected") from error
    content = {"kind": "base", "version": found["version"], "value": found["value"]}
    return {"type": "document.create", "record": record, "content": content}


def _write_tables(
    state: _State, journal: _Journal, trees: list[dict[str, object]], seq: int
) -> None:
    for write in trees:
        if not cast(str, write["type"]).startswith("document."):
            _write(state, journal, write, seq)


def _write(
    state: _State, journal: _Journal, write: dict[str, object], seq: int
) -> None:
    kind = cast(str, write["type"])
    record = RECORD_TYPES[kind](write["value"])
    id = record.id
    value = record.to_tree()
    stored = state.tables[kind].get(id)
    previous = None if stored is None else stored.to_tree()
    if kind == "submission":
        key = None if previous is None else _request(previous)
        if key is not None and state.requests.get(key) == id:
            journal.pop(state.requests, key)
        key = _request(value)
        if key is not None:
            journal.put(state.requests, key, id)
    journal.put(state.tables[kind], id, record)
    journal.put(state.roles, id, kind)
    if kind == "entry":
        journal.put(state.entry_seqs, id, seq)
    # Move the record between index lists only where its keys changed.
    old = [] if previous is None else _index_keys(kind, previous)
    new = _index_keys(kind, value)
    for name, index_key in old:
        if (name, index_key) not in new:
            journal.remove(getattr(state, name), index_key, id)
    for name, index_key in new:
        if (name, index_key) not in old:
            journal.insert(getattr(state, name), index_key, id)
    if id >= state.next_id:
        journal.counter(state, "next_id", id + 1)


def _start(
    query: dict[str, object], cursor: Cursor | None, fallback: ScanOrder
) -> tuple[ScanOrder, int | None]:
    if cursor is not None and type(cursor) is not Cursor:
        raise StorageRequestError("Invalid storage cursor")
    requested = cast(ScanOrder | None, query.get("order"))
    if cursor is None:
        return requested or fallback, None
    order = cursor.order or fallback
    if requested is not None and requested != order:
        raise StorageRequestError(
            f"The cursor continues a {order} scan; the query asks for {requested}"
        )
    return order, cursor.after


def _page(records: list[T], limit: int, order: ScanOrder) -> Page[T]:
    items = tuple(_copy(value) for value in records[:limit])
    return Page(items, Cursor(items[-1].id, order) if len(records) > limit else None)


def _query(value: Query, cls: type[Query], limit: int) -> dict[str, object]:
    if type(value) is not cls or type(limit) is not int:
        raise StorageRequestError("Expected typed query and integer page size")
    return value.to_tree()


class MemoryStorage:
    """Internal bounded Storage: tables/current base/delta, one candidate authority."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._state = _State()
        self._closed = False

    def _open(self) -> None:
        if self._closed:
            raise StorageClosedError("MemoryStorage is closed")
        if self._state.unsettled is not None:
            raise StorageClosedError(_UNSETTLED)

    def commit(
        self, batches: tuple[tuple[StorageWrite, ...], ...], receive: Receive
    ) -> CommitResult:
        """Store each batch at once, checked against the earlier ones (Pi 1.5).

        A batch is checked and applied in place by ``_store``, which undoes it
        on any exception, so an ``Exception`` raised before the batch was
        stored refuses that batch and the call stops there. The receipts follow the last stored batch, outside the
        lock; a process-control exception, any exception after a batch was
        stored, and a refusal whose undo did not finish (as
        ``StorageClosedError``) are raised after them.
        """
        seqs: list[Seq] = []
        refused: Exception | None = None
        failure: BaseException | None = None
        with self._lock:
            self._open()
            admitted = _admit(batches, receive)
            try:
                for trees in admitted:
                    stored = len(seqs)
                    try:
                        _store(self._state, trees, seqs)
                    except BaseException as error:  # noqa: BLE001 - Durable's own checks refuse the batch
                        # A batch neither stored nor undone is a backend
                        # failure, raised after the earlier receipts (a seq
                        # its undo left behind is no receipt: ``_receive``).
                        if self._state.unsettled is not None:
                            if issubclass(type(error), Exception):
                                raise StorageClosedError(_UNSETTLED) from error
                            raise
                        # Only a batch that left no seq was refused; an
                        # exception after it was stored is raised after its
                        # receipt.
                        if len(seqs) > stored or not issubclass(type(error), Exception):
                            raise
                        # By type, not ``isinstance``: a ``__class__``
                        # property cannot pass process control as a refusal.
                        refused = cast(Exception, error)
                        break
            except BaseException as error:  # noqa: BLE001 - raised after the stored batches' receipts
                failure = error
        _receive(receive, seqs, failure, self._state)
        return CommitResult(len(seqs), refused)

    def mint_id(self) -> int:
        with self._lock:
            self._open()
            id = self._state.next_id
            if id > SAFE_INTEGER:
                raise RuntimeError("ID space is exhausted")
            # A new state object (it shares every map): a JSONL candidate
            # prepared before the mint is then stale (``_JsonlMemory.adopt``).
            self._state = replace(self._state, next_id=id + 1)
            return id

    def _exact(self, kind: str, id: int) -> Record | None:
        self._open()
        safe_integer(id)
        value = self._state.tables[kind].get(id)
        return None if value is None else _copy(value)

    def conversation(self, id: ConversationId) -> ConversationRecord | None:
        with self._lock:
            return cast(ConversationRecord | None, self._exact("conversation", id))

    def task(self, id: TaskId) -> TaskRecord | None:
        with self._lock:
            return cast(TaskRecord | None, self._exact("task", id))

    def submission(self, id: SubmissionId) -> SubmissionRecord | None:
        with self._lock:
            return cast(SubmissionRecord | None, self._exact("submission", id))

    def submission_by_request(
        self, conversation_id: ConversationId, request_id: str
    ) -> SubmissionRecord | None:
        with self._lock:
            self._open()
            safe_integer(conversation_id)
            if type(request_id) is not str:
                raise StorageRequestError("Expected request ID string")
            id = self._state.requests.get((conversation_id, _units(request_id)))
            return (
                None
                if id is None
                else cast(SubmissionRecord, self._exact("submission", id))
            )

    def _segments(
        self,
        conversation: int,
        maximum: int | None = None,
        minimum: int | None = None,
    ) -> Iterator[tuple[int, int | None]]:
        if conversation not in self._state.tables["conversation"]:
            raise StorageRequestError(f"Unknown conversation: {conversation}")
        while True:
            # Raw Memory need not have a valid Session graph. Yield this segment
            # before touching its parent, exactly as the source traversal does.
            yield conversation, maximum
            value = self._state.tables["conversation"][conversation].to_tree()
            if "parent" not in value:
                return
            parent = cast(dict[str, int], value["parent"])
            maximum = parent["at"] if maximum is None else min(maximum, parent["at"])
            if minimum is not None and maximum < minimum:
                return
            conversation = parent["conversationId"]

    def _visible(
        self,
        conversation: int,
        minimum: int | None,
        maximum: int | None,
        order: ScanOrder,
    ) -> Iterator[int]:
        segments: Iterable[tuple[int, int | None]] = self._segments(
            conversation, maximum, minimum
        )
        if order == "ascending":
            # Pi deliberately builds the complete capped segment list first.
            segments = reversed(list(segments))
        for owner, upper in segments:
            ids = self._state.entries.get(owner, ())
            for id in ids if order == "ascending" else reversed(ids):
                if (minimum is None or id >= minimum) and (
                    upper is None or id <= upper
                ):
                    yield id

    def entry(
        self, id: EntryId, *, conversation_id: ConversationId | None = None
    ) -> EntryLookup | None:
        with self._lock:
            self._open()
            safe_integer(id)
            if conversation_id is not None:
                safe_integer(conversation_id)
                if (
                    next(self._visible(conversation_id, id, id, "descending"), None)
                    is None
                ):
                    return None
            record = self._exact("entry", id)
            return (
                None
                if record is None
                else EntryLookup(
                    cast(EntryRecord, record), Seq(self._state.entry_seqs[id])
                )
            )

    def find_latest_head_marker(
        self,
        conversation_id: ConversationId,
        at_or_before_entry_id: EntryId | None = None,
    ) -> EntryRecord | None:
        with self._lock:
            self._open()
            safe_integer(conversation_id)
            if at_or_before_entry_id is not None:
                safe_integer(at_or_before_entry_id)
            for owner, upper in self._segments(conversation_id, at_or_before_entry_id):
                ids = [
                    id
                    for id in self._state.heads.get(owner, ())
                    if upper is None or id <= upper
                ]
                if ids:
                    return cast(EntryRecord, self._exact("entry", ids[-1]))
            return None

    def scan_entries(
        self, query: EntryQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]:
        with self._lock:
            self._open()
            value = _query(query, EntryQuery, limit)
            order, after = _start(value, cursor, "descending")
            minimum, maximum = (
                cast(int | None, value.get("minEntryId")),
                cast(int | None, value.get("maxEntryId")),
            )
            if after is not None:
                if order == "ascending":
                    minimum = (
                        max(minimum, after + 1) if minimum is not None else after + 1
                    )
                else:
                    maximum = (
                        min(maximum, after - 1) if maximum is not None else after - 1
                    )
            ids = self._visible(
                cast(int, value["conversationId"]), minimum, maximum, order
            )
            records = []
            for id in ids:
                records.append(cast(EntryRecord, self._state.tables["entry"][id]))
                if len(records) > limit:
                    break
            return _page(records, limit, order)

    def _scan(
        self,
        kind: str,
        query: Query,
        cls: type[Query],
        limit: int,
        cursor: Cursor | None,
    ) -> Page[Record]:
        self._open()
        value = _query(query, cls, limit)
        order, after = _start(value, cursor, "ascending")
        ids = self._scan_ids(kind, value)
        records: list[Record] = []
        for id in ids if order == "ascending" else reversed(ids):
            if len(records) > limit:
                break
            if after is not None and (
                id <= after if order == "ascending" else id >= after
            ):
                continue
            record = self._state.tables[kind][id]
            if _matches(record.to_tree(), value):
                records.append(record)
        return _page(records, limit, order)

    def _scan_ids(self, kind: str, value: dict[str, object]) -> list[int]:
        if kind == "conversation":
            for field in ("ownerTaskId", "ownerConversationId"):
                if field in value:
                    key = "taskId" if field == "ownerTaskId" else "conversationId"
                    return list(
                        self._state.owners.get((key, cast(int, value[field])), ())
                    )
        if "status" in value:
            return list(
                self._state.statuses.get((kind, cast(str, value["status"])), ())
            )
        return sorted(self._state.tables[kind])

    def scan_conversations(
        self, query: ConversationQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[ConversationRecord]:
        with self._lock:
            return cast(
                Page[ConversationRecord],
                self._scan("conversation", query, ConversationQuery, limit, cursor),
            )

    def scan_tasks(
        self, query: TaskQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[TaskRecord]:
        with self._lock:
            return cast(
                Page[TaskRecord], self._scan("task", query, TaskQuery, limit, cursor)
            )

    def scan_submissions(
        self, query: SubmissionQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[SubmissionRecord]:
        with self._lock:
            return cast(
                Page[SubmissionRecord],
                self._scan("submission", query, SubmissionQuery, limit, cursor),
            )

    def document(
        self, id: DocumentId, at: DocumentPoint = "current"
    ) -> StoredDocument | None:
        with self._lock:
            self._open()
            safe_integer(id)
            stored = _stored_at(self._state, id, _point(at))
            return None if stored is None else StoredDocument(stored.to_tree())

    def find_document(
        self, address: DocumentAddress, at: DocumentPoint = "current"
    ) -> DocumentRecord | None:
        with self._lock:
            self._open()
            seq = _point(at)
            if type(address) is not DocumentAddress:
                raise StorageRequestError("Expected owned document address")
            key = _address_key(address.to_tree())
            if seq is None:
                id = self._state.addresses.get(key)
                return (
                    None
                    if id is None
                    else DocumentRecord(self._state.documents[id].to_tree()["record"])
                )
            for id in self._state.incarnations.get(key, ()):
                record = self._state.documents[id].to_tree()["record"]
                if _alive_at(cast(dict[str, object], record), seq):
                    return DocumentRecord(record)
            return None

    def scan_documents(
        self, query: DocumentQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[DocumentRecord]:
        with self._lock:
            self._open()
            value = _query(query, DocumentQuery, limit)
            seq = _point(value["at"])
            if cursor is not None and type(cursor) is not Cursor:
                raise StorageRequestError("Invalid storage cursor")
            after = None if cursor is None else cursor.after
            records: list[DocumentRecord] = []
            for id in self._state.scopes.get(
                _scope_key(cast(dict[str, object], value["scope"])), ()
            ):
                if len(records) > limit:
                    break
                if after is not None and id <= after:
                    continue
                record = cast(
                    dict[str, object], self._state.documents[id].to_tree()["record"]
                )
                if not _alive_at(record, seq) or (
                    "kind" in value
                    and _units(cast(str, record["kind"]))
                    != _units(cast(str, value["kind"]))
                ):
                    continue
                records.append(DocumentRecord(record))
            # Unlike table scans, source cursorId ignores order entirely.
            return _page(records, limit, "ascending")

    def close(self) -> None:
        with self._lock:
            self._closed = True


def _matches(record: dict[str, object], query: dict[str, object]) -> bool:
    for key, expected in query.items():
        if key == "order":
            continue
        if key.startswith("owner"):
            owner = cast(dict[str, object], record.get("owner", {}))
            actual = owner.get("taskId" if key == "ownerTaskId" else "conversationId")
        elif key == "status" and "state" in record:
            actual = cast(dict[str, object], record["state"])["status"]
        else:
            actual = record.get(key)
        if key == "kind":
            if type(actual) is not str or _units(actual) != _units(cast(str, expected)):
                return False
        elif actual != expected:
            return False
    return True
