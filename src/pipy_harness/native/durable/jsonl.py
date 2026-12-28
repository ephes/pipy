"""Portable JSONL Storage over an owned directory (DE40a seam, DE40b backend).

``open_jsonl_storage(path, mode=..., fsync=False)`` owns a store directory and
returns a ``JsonlStorage``: Pi durable 1.5's portable JSONL backend
(``storage/jsonl/storage.ts``) over a private ``MemoryStorage``, so every read,
scan, cursor, history point and copy is Memory's, detached by Memory's copies.
No product path opens it (spec decision 13).

Files. ``main.jsonl`` holds one commit marker per line; ``doc-<id>.jsonl`` and
``task-<id>.jsonl`` hold the sidecar records of a document incarnation and a
live task (``jsonl_format``). ``lock`` is the owner's never-deleted lock file.

Publication (decisions 5 and 6). ``commit`` holds the instance lock through
preparation, the appends, adoption and reclamation, then runs the receipts outside it. Each
batch is prepared on the previous candidate (the first refusal ends the call,
Pi 1.5); every affected sidecar is appended once and flushed with ``fsync``
(with the directory when a sidecar is new, Pi 1.12), then all markers are appended to ``main.jsonl`` in one write (bridge row U07), and
only then is the last candidate adopted, so Memory never runs ahead of the
files and a reader blocked on the lock during an append never sees a batch
before its marker is written. Memory applies batches in place
(DE-memidx); the candidate is a detached copy of the published state that
the call's batches are applied to, swapped in by adoption, so the published
state never changes before its markers are written. Any exception from the first append until the
adoption completed, a ``BaseException`` included, poisons the instance
(``JsonlStoragePoisonedError``): ``append_file`` reports no byte count, so a
failed append may have left bytes a later commit at the same sequence would
contradict. Reclamation after publication is best-effort.

Recovery on open (Pi item 5). A torn final line of any file is truncated;
complete lines are parsed strictly; markers must strictly increase and
sidecar records strictly increase by ``(seq, ordinal)``; leftover ``.reclaim``
files are removed; every marker is replayed with its own ``seq`` and every
available record it names confirmed exactly once. A later base or retirement
can supersede current-only content, and a terminal task its earlier states;
unconfirmed sidecar tails are truncated, and a confirmed record after an
unconfirmed one is corruption. ``JsonlCorruptionError`` messages name the file
and line or sequence and never quote stored data; the refused write's own
error, which may, is not chained (decision 15).

Ownership (decision 7). The factory applies the SQLite owner's rules
(``ownership.py``) to a directory: an exclusive ``flock`` on ``lock``, an
in-process registry entry (so the fork hook closes the lock in a child and a
second owner here is refused before ``flock``), shared and network
filesystems refused before any effect, owner-only modes (``0700`` directory,
``0600`` files, set whatever the umask), only store names in the directory,
explicit ``create``/``open``, and every check run before the lock and again
under it. Store files are created by ``_PrivateFiles`` with ``O_NOFOLLOW`` and
``fchmod`` to ``0600`` before their first byte. The ``FileSystem``-generic
constructor stays private; tests wrap the factory's file system through the
private ``_files`` parameter while the factory still owns the real directory.

Source-derived from Pi durable 1.5.0 ``storage/jsonl/storage.ts``, MIT (c) 2025
Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import stat
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol, cast

from . import memory, ownership
from .env.local import LocalExecutionEnv, file_error
from .env.results import Err, FileError, Ok
from .env.types import Cancel
from .jsonl_format import (
    JsonlCorruptionError,
    encode_commit,
    parse_main_marker,
    parse_sidecar_record,
)
from .records import (
    SAFE_INTEGER,
    ConversationId,
    ConversationRecord,
    DocumentId,
    DocumentRecord,
    EntryId,
    EntryRecord,
    Seq,
    SubmissionId,
    SubmissionRecord,
    TaskId,
    TaskRecord,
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
    Receive,
    StorageClosedError,
    StorageWrite,
    StoredDocument,
    SubmissionQuery,
    TaskQuery,
)

__all__ = [
    "JsonlCorruptionError",
    "JsonlStorage",
    "JsonlStoragePoisonedError",
    "open_jsonl_storage",
]

MAIN_FILE = "main.jsonl"
LOCK_FILE = "lock"
RECLAIM_SUFFIX = ".reclaim"
_SIDECAR = re.compile(r"(?:doc|task)-(0|[1-9][0-9]*)\.jsonl", re.ASCII)
_RECLAIM = re.compile(r"(?:doc|task)-(0|[1-9][0-9]*)\.jsonl\.reclaim", re.ASCII)


class JsonlStoragePoisonedError(StorageClosedError):
    """A publication failed; the instance must be closed and the store reopened."""


# The Memory seam (DE40a) --------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Prepared:
    seq: int
    writes: tuple[StorageWrite, ...]
    base: memory._State
    candidate: memory._State
    # The published state's next seq when the chain began: a batch applied
    # to it in place (``replay``, Memory's own ``commit``) keeps its identity.
    base_seq: int


class _JsonlMemory(memory.MemoryStorage):
    """Memory whose batches JSONL prepares off the live state (DE-memidx).

    ``prepare`` applies a batch with Memory's own journaled ``_store`` to a
    candidate: a detached copy of the published state for a call's first
    batch, the previous preparation's candidate after it. The published state
    is never changed before ``adopt`` swaps the candidate in as one reference
    assignment, so a call that raises before adoption drops the candidate
    and leaves the published state as it was. ``replay`` is
    recovery's in-place path: nothing reads the store before its open ends.
    """

    def prepare(
        self,
        batch: tuple[StorageWrite, ...],
        seq: int | None = None,
        *,
        after: _Prepared | None = None,
    ) -> _Prepared:
        """Check one batch against the published state or an unpublished prefix.

        A refusal from Durable's own checks undoes the batch on the candidate
        (Memory's journal), so ``after``'s candidate stays the state that
        preparation left, unless the undo did not finish: its ``unsettled``
        then stays set and the candidate must be dropped (``_usable``).
        """
        with self._lock:
            self._open()
            if after is not None:
                if not self._published(after):
                    raise RuntimeError("Cannot extend a stale preparation")
                _usable(after)
            (trees,) = memory._admit((batch,), lambda *_: None)
            # The seq is checked against the state the candidate copies, so
            # an allocation failure of the copy never masks its refusal.
            seq = _checked_seq(self._state if after is None else after.candidate, seq)
            candidate = self._state.detached() if after is None else after.candidate
            # Everything that allocates comes before ``_store`` changes the
            # candidate, so no exception but an interrupt can leave the
            # candidate advanced without its preparation; ``_store`` then
            # finds no copy left to resolve.
            resolved = memory._resolve_copies(
                trees, lambda id, at: memory._stored_at(candidate, id, at)
            )
            writes = (
                batch
                if resolved is trees
                else tuple(StorageWrite(tree) for tree in resolved)
            )
            base_seq = self._state.next_seq if after is None else after.base_seq
            prepared = _Prepared(seq, writes, self._state, candidate, base_seq)
            memory._store(candidate, resolved, [], seq)
            return prepared

    def adopt(self, prepared: _Prepared) -> None:
        with self._lock:
            self._open()
            if not self._published(prepared):
                raise RuntimeError("Cannot adopt a stale preparation")
            _usable(prepared)
            self._state = prepared.candidate

    def _published(self, prepared: _Prepared) -> bool:
        """The published state is still the one the chain was prepared on."""
        state = self._state
        return state is prepared.base and state.next_seq == prepared.base_seq

    def replay(self, batch: tuple[StorageWrite, ...], seq: int) -> None:
        """Store one recovered marker's batch at its own seq, in place."""
        with self._lock:
            self._open()
            (trees,) = memory._admit((batch,), lambda *_: None)
            memory._store(self._state, trees, [], _checked_seq(self._state, seq))


def _usable(prepared: _Prepared) -> None:
    """The preparation is its candidate's last batch and the candidate whole.

    A call's preparations share one candidate, so only the last one can be
    extended or adopted; a candidate whose refused batch was not fully
    undone, or that a batch advanced without returning its preparation
    (an exception after ``_store``), is dropped.
    """
    candidate = prepared.candidate
    if candidate.unsettled is not None:
        raise RuntimeError("Cannot use a preparation whose candidate is unsettled")
    if candidate.next_seq != prepared.seq + 1:
        raise RuntimeError("Cannot use a preparation a later one extended")


def _current(prepared: _Prepared) -> bool:
    try:
        _usable(prepared)
    except RuntimeError:
        return False
    return True


def _checked_seq(state: memory._State, seq: object) -> int:
    """The batch's seq: the next one, or a given later one (recovery)."""
    if seq is None:
        seq = state.next_seq
    elif type(seq) is not int:
        raise RuntimeError("Expected an integer commit sequence")
    if not state.next_seq <= seq <= SAFE_INTEGER:
        raise RuntimeError(f"Commit sequence {seq} does not strictly increase")
    return seq


# Files --------------------------------------------------------------------------


class _Files(Protocol):
    """The ``FileSystem`` methods the backend uses, each by path (decision 11)."""

    def join_path(
        self, parts: list[str], *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]: ...
    def read_binary_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]: ...
    def append_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...
    def write_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...
    def flush_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...
    def flush_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...
    def truncate_file(
        self, path: str, size: int, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...
    def rename_file(
        self, source: str, destination: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...
    def remove(
        self,
        path: str,
        *,
        recursive: bool = False,
        force: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[None] | Err[FileError]: ...


class _PrivateFiles(LocalExecutionEnv):
    """``LocalExecutionEnv`` whose writes create owner-only files.

    ``LocalExecutionEnv`` would create ``0666 & ~umask`` and follow a symbolic
    link; a store file is opened ``O_NOFOLLOW``, created ``0600`` and
    ``fchmod``ed to ``0600`` before its first byte (decision 7). Every call
    opens and closes its own descriptor (decision 11).
    """

    def _private_write(
        self, path: str, content: str | bytes, flags: int
    ) -> Ok[None] | Err[FileError]:
        data = content.encode("utf-8") if isinstance(content, str) else content
        try:
            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | flags,
                ownership.FILE_MODE,
            )
        except OSError as error:
            return Err(file_error(error, path))
        try:
            ownership._private_fd(fd, f"store file {path!r}")
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
        except OSError as error:
            return Err(file_error(error, path))
        except ownership.UnsupportedStoragePath as error:
            return Err(FileError("invalid", str(error), path))
        finally:
            os.close(fd)
        return Ok(None)

    def append_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._private_write(path, content, os.O_APPEND)

    def write_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._private_write(path, content, os.O_TRUNC)


def _file_failure(action: str, error: FileError) -> RuntimeError:
    failure = RuntimeError(f"JSONL {action} failed: {error.message}")
    failure.__cause__ = error
    return failure


def _done(result: Ok[Any] | Err[FileError], action: str) -> Any:
    if isinstance(result, Err):
        raise _file_failure(action, result.error)
    return result.value


@dataclass(frozen=True, slots=True)
class _Line:
    value: dict[str, Any]
    start: int
    raw: bytes


def _batch_reclamation(
    prepared: _Prepared,
    contents: dict[str, list[bytes]],
    terminal: set[int],
    plan: dict[str, int | None],
) -> None:
    """Track the first retained batch per file, or None for removal.

    Within a batch Pi plans retirements, base replacements, then terminal
    tasks. A later base resets the retained suffix and retirement drops it.
    """
    retired: dict[str, None] = {}
    bases: dict[str, int] = {}
    tasks: dict[str, None] = {}
    for write in prepared.writes:
        kind = write.head.type
        if kind in ("document.retire", "document.change"):
            tree: dict[str, Any] = write.to_tree()
            id = tree["id"]
            if id in prepared.candidate.history:
                continue  # Memory keeps a revision chain for every rewindable ID.
            file = f"doc-{id}.jsonl"
            if kind == "document.retire":
                retired[file] = None
            elif tree["content"]["kind"] == "base":
                bases[file] = len(contents[file]) - 1
        elif write.head.terminal and write.head.id in terminal:
            id = write.head.id
            file = f"task-{id}.jsonl"
            if file in contents or (
                id in prepared.base.tables["task"]
                and id not in prepared.base.statuses.get(("task", "terminal"), ())
            ):
                tasks[file] = None
    plan.update(retired)
    plan.update((file, start) for file, start in bases.items() if file not in retired)
    plan.update(tasks)


# The backend --------------------------------------------------------------------


class JsonlStorage:
    """Pi 1.5's portable JSONL storage; opened only by ``open_jsonl_storage``."""

    def __init__(
        self,
        files: _Files,
        directory: str,
        fsync: bool,
        owner: _DirectoryOwner,
        *,
        _private: object,
    ) -> None:
        if _private is not _PRIVATE:
            raise TypeError("JsonlStorage is opened by open_jsonl_storage")
        self._files = files
        self._directory = directory
        self._main = _done(files.join_path([directory, MAIN_FILE]), "path join")
        self._fsync = fsync
        # With ``fsync``, the sidecars whose names are on disk: listed at open,
        # or created by a commit that flushed the directory. A reclamation
        # takes its file out, so the next commit that appends to it flushes
        # the directory again before its marker.
        self._durable_sidecars: set[str] = set()
        self._owner = owner
        self._memory = _JsonlMemory()
        self._lock = threading.Lock()
        self._closed = False
        self._failure: BaseException | None = None

    @contextlib.contextmanager
    def _authority(self) -> Iterator[_JsonlMemory]:
        """The instance lock and a usable store; a forked child is refused first."""

        if self._owner.forked:
            raise ownership.StorageForkedError(
                "A durable store owner cannot be used after fork()"
            )
        with self._lock:
            if self._closed:
                raise StorageClosedError("JsonlStorage is closed")
            if self._failure is not None:
                raise JsonlStoragePoisonedError(
                    "JSONL storage is poisoned and must be reopened"
                ) from self._failure
            yield self._memory

    # Publication -----------------------------------------------------------

    def commit(
        self, batches: tuple[tuple[StorageWrite, ...], ...], receive: Receive
    ) -> CommitResult:
        """Append each prepared batch's sidecars, then all markers, then adopt.

        An exception that left the shared candidate other than the last
        preparation made it (a refusal whose undo did not finish, or one
        raised after ``_store`` stored the batch) is raised instead: the
        earlier batches cannot be published from that candidate, so the
        call stores nothing and the published state and files stay as they
        were.
        """

        with self._authority() as state:
            memory._admit(batches, receive)
            # Every slot and index exists before the batch changes the
            # candidate, so keeping its preparation takes only assignments.
            slots: list[_Prepared | None] = [None] * len(batches)
            last: _Prepared | None = None
            refused: Exception | None = None
            for index, batch in zip(range(len(batches)), batches, strict=True):
                # Only the preparation is a refusal: an exception while
                # keeping it propagates before anything is published.
                try:
                    current = state.prepare(batch, after=last)
                except BaseException as error:  # noqa: BLE001 - Durable's own checks refuse the batch
                    # By type, not ``isinstance``, as Memory's commit: a
                    # ``__class__`` property cannot pass process control as a
                    # refusal.
                    if not issubclass(type(error), Exception):
                        raise
                    if last is not None and not _current(last):
                        raise
                    refused = cast(Exception, error)
                    break
                slots[index] = current
                last = current
            prepared = [p for p in slots if p is not None]
            if prepared:
                self._publish(prepared)
        memory._receive(receive, [Seq(p.seq) for p in prepared], None)
        return CommitResult(len(prepared), refused)

    def _publish(self, prepared: list[_Prepared]) -> None:
        contents: dict[str, list[bytes]] = {}
        marker_lines: list[bytes] = []
        plan: dict[str, int | None] = {}
        terminal = set(prepared[-1].candidate.statuses.get(("task", "terminal"), ()))
        for batch in prepared:
            marker, sidecars = encode_commit(batch.seq, batch.writes)
            marker_lines.append(marker)
            for file, content in sidecars.items():
                contents.setdefault(file, []).append(content)
            _batch_reclamation(batch, contents, terminal, plan)
        replacements = {
            file: b"" if start is None else b"".join(contents[file][start:])
            for file, start in plan.items()
        }
        appends = [
            (file, self._path(file), b"".join(chunks))
            for file, chunks in contents.items()
        ]
        markers = b"".join(marker_lines)
        try:
            for file, path, data in appends:
                _done(self._files.append_file(path, data), f"append to {file}")
            if self._fsync:
                for file, path, _ in appends:
                    _done(self._files.flush_file(path), f"flush of {file}")
                # A sidecar this commit created has its content on disk, its
                # name not yet: a marker that survived it would make the next
                # open fail as corrupt.
                if any(file not in self._durable_sidecars for file, _, _ in appends):
                    self._flush_directory()
                    self._durable_sidecars.update(file for file, _, _ in appends)
            _done(
                self._files.append_file(self._main, markers), f"append to {MAIN_FILE}"
            )
            self._after_markers()
            self._memory.adopt(prepared[-1])
        except BaseException as error:
            self._failure = error
            # By type, as preparation: a ``__class__`` property cannot turn
            # process control into a poisoning error.
            if issubclass(type(error), Exception):
                raise JsonlStoragePoisonedError(
                    "JSONL storage is poisoned and must be reopened"
                ) from error
            raise

        self._reclaim(replacements)

    def _flush_directory(self) -> None:
        _done(self._files.flush_dir(self._directory), "flush of the storage directory")

    def _reclaim(self, replacements: dict[str, bytes]) -> None:
        if not replacements:
            return
        if self._fsync:
            try:
                if isinstance(self._files.flush_file(self._main), Err):
                    return
            except OSError:
                return
        for file, content in replacements.items():
            self._replace_sidecar(file, content)

    def _replace_sidecar(self, file: str, content: bytes) -> None:
        # A failed operation leaves either the original or the complete new
        # sidecar. A leftover temporary is discarded on the next open. After a
        # power loss its name may be the old one until the next flush.
        self._durable_sidecars.discard(file)
        with contextlib.suppress(OSError, RuntimeError):
            path = self._path(file)
            if not content:
                self._files.remove(path, force=True)
                return
            temp = self._path(file + RECLAIM_SUFFIX)
            _done(self._files.write_file(temp, content), "reclamation write")
            if self._fsync:
                _done(self._files.flush_file(temp), "reclamation flush")
            self._files.rename_file(temp, path)

    def _after_markers(self) -> None:
        """Test seam between the markers' append and the adoption (decision 5)."""

    def _path(self, file: str) -> str:
        return cast(
            str, _done(self._files.join_path([self._directory, file]), "path join")
        )

    # Reads -----------------------------------------------------------------

    def mint_id(self) -> int:
        with self._authority() as state:
            return state.mint_id()

    def conversation(self, id: ConversationId) -> ConversationRecord | None:
        with self._authority() as state:
            return state.conversation(id)

    def scan_conversations(
        self, query: ConversationQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[ConversationRecord]:
        with self._authority() as state:
            return state.scan_conversations(query, limit, cursor)

    def entry(
        self, id: EntryId, *, conversation_id: ConversationId | None = None
    ) -> EntryLookup | None:
        with self._authority() as state:
            return state.entry(id, conversation_id=conversation_id)

    def find_latest_head_marker(
        self,
        conversation_id: ConversationId,
        at_or_before_entry_id: EntryId | None = None,
    ) -> EntryRecord | None:
        with self._authority() as state:
            return state.find_latest_head_marker(conversation_id, at_or_before_entry_id)

    def scan_entries(
        self, query: EntryQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]:
        with self._authority() as state:
            return state.scan_entries(query, limit, cursor)

    def task(self, id: TaskId) -> TaskRecord | None:
        with self._authority() as state:
            return state.task(id)

    def scan_tasks(
        self, query: TaskQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[TaskRecord]:
        with self._authority() as state:
            return state.scan_tasks(query, limit, cursor)

    def submission(self, id: SubmissionId) -> SubmissionRecord | None:
        with self._authority() as state:
            return state.submission(id)

    def scan_submissions(
        self, query: SubmissionQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[SubmissionRecord]:
        with self._authority() as state:
            return state.scan_submissions(query, limit, cursor)

    def submission_by_request(
        self, conversation_id: ConversationId, request_id: str
    ) -> SubmissionRecord | None:
        with self._authority() as state:
            return state.submission_by_request(conversation_id, request_id)

    def find_document(
        self, address: DocumentAddress, at: DocumentPoint = "current"
    ) -> DocumentRecord | None:
        with self._authority() as state:
            return state.find_document(address, at)

    def document(
        self, id: DocumentId, at: DocumentPoint = "current"
    ) -> StoredDocument | None:
        with self._authority() as state:
            return state.document(id, at)

    def scan_documents(
        self, query: DocumentQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[DocumentRecord]:
        with self._authority() as state:
            return state.scan_documents(query, limit, cursor)

    def close(self) -> None:
        """Idempotent, also after poisoning; a forked child owns nothing."""

        if self._owner.forked:
            return
        with self._lock:
            # Retryable: a close interrupted before the owner released its
            # lock releases it on the next call (both closes are idempotent).
            self._closed = True
            try:
                self._memory.close()
            finally:
                self._owner.close()

    # Recovery --------------------------------------------------------------

    def _recover(self, names: list[str]) -> None:
        main = self._read_lines(self._main, MAIN_FILE, parse_main_marker)
        previous = 0
        for line in main:
            if line.value["seq"] <= previous:
                raise JsonlCorruptionError(
                    f"Commit sequence does not strictly increase in {MAIN_FILE}"
                )
            previous = line.value["seq"]
        for name in sorted(names):
            if _RECLAIM.fullmatch(name):
                # Best-effort as Pi's: a leftover is only ever removed again.
                self._replace_sidecar(name, b"")
        sidecars = sorted(name for name in names if _SIDECAR.fullmatch(name))
        if self._fsync:
            # A listed name may be only in memory (its process crashed before a
            # commit flushed the directory); one flush puts them all on disk.
            self._flush_directory()
            self._durable_sidecars.update(sidecars)
        parsed = {file: self._read_sidecar(file) for file in sidecars}
        records = {
            (file, line.value["seq"], line.value["ordinal"]): line.value["payload"]
            for file, (_, lines) in parsed.items()
            for line in lines
        }
        history = _ReclaimHistory.from_markers(main, records)
        confirmed: set[tuple[str, int, int]] = set()
        for line in main:
            self._replay(
                line.value, _Confirm(line.value["seq"], records, confirmed), history
            )
        replacements: dict[str, bytes] = {}
        for file, (path, lines) in parsed.items():
            count = self._truncate_unconfirmed(file, path, lines, confirmed)
            if file in history.removed:
                replacements[file] = b""
            elif (
                file in history.latest_base
                and count
                and lines[0].value["seq"] < history.latest_base[file]
            ):
                replacements[file] = b"".join(
                    line.raw
                    for line in lines[:count]
                    if line.value["seq"] >= history.latest_base[file]
                )
        self._reclaim(replacements)

    def _read_sidecar(self, file: str) -> tuple[str, list[_Line]]:
        path = self._path(file)

        def parse(raw: bytes, number: int) -> dict[str, Any]:
            return parse_sidecar_record(raw, file, number)

        lines = self._read_lines(path, file, parse)
        last: tuple[int, int] | None = None
        for line in lines:
            key = (line.value["seq"], line.value["ordinal"])
            if last is not None and key <= last:
                raise JsonlCorruptionError(
                    f"Sidecar records are out of order in {file}"
                )
            last = key
        return path, lines

    def _truncate_unconfirmed(
        self,
        file: str,
        path: str,
        lines: list[_Line],
        confirmed: set[tuple[str, int, int]],
    ) -> int:
        count = 0
        unconfirmed: int | None = None
        for line in lines:
            if (file, line.value["seq"], line.value["ordinal"]) in confirmed:
                count += 1
                if unconfirmed is not None:
                    raise JsonlCorruptionError(
                        f"Confirmed record follows an unconfirmed tail in {file}"
                    )
            elif unconfirmed is None:
                unconfirmed = line.start
        if unconfirmed is not None:
            _done(
                self._files.truncate_file(path, unconfirmed),
                f"tail truncation of {file}",
            )

        return count

    def _replay(
        self, marker: dict[str, Any], confirm: _Confirm, history: _ReclaimHistory
    ) -> None:
        seq = marker["seq"]
        writes = [
            tree
            for index, op in enumerate(marker["writes"])
            if (tree := _rebuild(op, index, confirm, history)) is not None
        ]
        try:
            batch = tuple(StorageWrite(tree) for tree in writes)
            self._memory.replay(batch, seq)
        except Exception:  # noqa: BLE001 - its message may quote stored data
            raise JsonlCorruptionError(
                f"Invalid committed state at sequence {seq}"
            ) from None

    def _read_lines(
        self, path: str, name: str, parse: Callable[[bytes, int], dict[str, Any]]
    ) -> list[_Line]:
        read = self._files.read_binary_file(path)
        if isinstance(read, Err):
            if read.error.code == "not_found" and name != MAIN_FILE:
                # A listed sidecar that vanished confirms nothing; its
                # confirmed records are then missing (corruption). A missing
                # main.jsonl would make every sidecar record unconfirmed and
                # truncate it, so it refuses the open before any change.
                return []
            raise _file_failure(f"read of {name}", read.error)
        data = read.value
        complete = len(data)
        if complete and data[-1:] != b"\n":
            complete = data.rfind(b"\n") + 1
            _done(
                self._files.truncate_file(path, complete),
                f"torn-line truncation of {name}",
            )
        lines: list[_Line] = []
        start = 0
        while start < complete:
            end = data.index(b"\n", start)
            lines.append(
                _Line(
                    parse(data[start:end], len(lines) + 1), start, data[start : end + 1]
                )
            )
            start = end + 1
        return lines


@dataclass(frozen=True, slots=True)
class _ReclaimHistory:
    latest_base: dict[str, int]
    retirement: dict[str, int]
    last_terminal: dict[int, tuple[int, int]]
    removed: set[str]

    @classmethod
    def from_markers(
        cls, main: list[_Line], records: dict[tuple[str, int, int], dict[str, Any]]
    ) -> _ReclaimHistory:
        # A marker reference and its matching payload prove a newer base.
        # An unconfirmed sidecar tail can never authorize reclamation.
        current_only = {
            op["record"]["id"]
            for line in main
            for op in line.value["writes"]
            if op["type"] == "document.create"
            and op["record"].get("history") != "rewindable"
        }
        latest_base: dict[str, int] = {}
        retirement: dict[str, int] = {}
        last_terminal: dict[int, tuple[int, int]] = {}
        removed: set[str] = set()
        for line in main:
            seq = line.value["seq"]
            for index, op in enumerate(line.value["writes"]):
                kind = op["type"]
                if kind == "task":
                    id = op["value"]["id"]
                    last_terminal[id] = (seq, index)
                    removed.add(f"task-{id}.jsonl")
                elif kind == "task.sidecar":
                    removed.discard(f"task-{op['id']}.jsonl")
                elif kind in ("document.create", "document.change", "document.retire"):
                    id = op["record"]["id"] if kind == "document.create" else op["id"]
                    if id not in current_only:
                        continue
                    file = f"doc-{id}.jsonl"
                    if kind == "document.retire":
                        retirement[file] = seq
                        removed.add(file)
                    else:
                        payload = records.get((file, seq, op["ordinal"]))
                        if (
                            payload is not None
                            and payload["type"] == "document"
                            and payload["id"] == id
                            and payload["content"]["kind"] == "base"
                        ):
                            latest_base[file] = seq
        return cls(latest_base, retirement, last_terminal, removed)


@dataclass(frozen=True, slots=True)
class _Confirm:
    """Confirms the sidecar records one marker names, each exactly once."""

    seq: int
    records: dict[tuple[str, int, int], dict[str, Any]]
    confirmed: set[tuple[str, int, int]]

    def __call__(
        self, file: str, ordinal: int, kind: str, id: int, optional: bool
    ) -> dict[str, Any] | None:
        key = (file, self.seq, ordinal)
        if key in self.confirmed:
            raise JsonlCorruptionError("Sidecar record is confirmed more than once")
        self.confirmed.add(key)
        payload = self.records.get(key)
        if payload is None:
            if optional:
                return None
            raise JsonlCorruptionError(
                f"Missing confirmed sidecar record {file} at sequence {self.seq}"
            )
        found = payload["value"]["id"] if payload["type"] == "task" else payload["id"]
        if payload["type"] != kind or found != id:
            raise JsonlCorruptionError(
                f"Confirmed {kind} sidecar data does not match commit {self.seq}"
            )
        return payload


def _rebuild(
    op: dict[str, Any], index: int, confirm: _Confirm, history: _ReclaimHistory
) -> dict[str, Any] | None:
    """The write a marker operation stands for, its sidecar record confirmed."""

    kind = op["type"]
    if kind == "task.sidecar":
        id = op["id"]
        optional = (confirm.seq, index) < history.last_terminal.get(id, (0, 0))
        payload = confirm(f"task-{id}.jsonl", op["ordinal"], "task", id, optional)
        if payload is None:
            return None
        return {"type": "task", "value": payload["value"]}
    if kind == "document.retire":
        # Pi's Memory reads only the fields it needs (DE40a's parser admits
        # an extra field such as an ordinal on a retirement).
        return {"type": kind, "id": op["id"]}
    if kind not in ("document.create", "document.change"):
        return {"type": kind, "value": op["value"]}
    create = kind == "document.create"
    id = op["record"]["id"] if create else op["id"]
    file = f"doc-{id}.jsonl"
    reclaimed = confirm.seq < history.latest_base.get(
        file, 0
    ) or confirm.seq <= history.retirement.get(file, 0)
    payload = confirm(file, op["ordinal"], "document", id, reclaimed)
    if create and payload is not None and payload["content"]["kind"] != "base":
        raise JsonlCorruptionError(
            f"Document creation lacks a confirmed base in commit {confirm.seq}"
        )
    if reclaimed:
        content = {"kind": "base", "version": 0, "value": {}}
    else:
        assert payload is not None
        content = payload["content"]
    if not create:
        return {"type": kind, "id": id, "content": content}
    return {"type": kind, "record": op["record"], "content": content}


_PRIVATE = object()


# Ownership (decision 7) ---------------------------------------------------------


class _DirectoryOwner:
    """The exclusive owner of one canonical JSONL store directory.

    Its lock is registered with the SQLite owner's registry, so a second owner
    in this process is refused before ``flock`` and the fork hook closes the
    lock in a child. It has no bash guard (``guard_fd`` is ``-1``).
    """

    __slots__ = ("directory", "_held", "_closed")

    def __init__(self, directory: str, held: ownership._Held) -> None:
        self.directory = directory
        self._held = held
        self._closed = False

    @property
    def forked(self) -> bool:
        return self._held.pid != os.getpid()

    def close(self) -> None:
        """Idempotent; closed only once the lock is released, so retryable."""

        if self.forked or self._closed:
            return
        _unlock(self._held)
        self._closed = True


def _unlock(held: ownership._Held) -> None:
    """Release a held lock; safe to repeat after an interruption anywhere.

    The descriptor is taken out of ``held`` and closed in ``finally``, so an
    exception (``KeyboardInterrupt`` included) raised while unregistering or
    unlocking still closes it, which releases the ``flock``; there is no
    interruption point between taking it and entering the ``try``. A repeated
    call only drops a registry entry an interrupted call left, and never
    touches a closed (and possibly reused) descriptor number.
    """

    with ownership._REGISTRY_LOCK:
        fd = held.fd
        try:
            held.fd = -1
            if ownership._REGISTRY.get(held.key) is held:
                del ownership._REGISTRY[held.key]
            if fd >= 0:
                # LOCK_UN also releases a stray inherited copy's description.
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            if fd >= 0:
                os.close(fd)


def _admit(path: object, mode: object, fsync: object) -> ownership.StoreRequest:
    if type(path) is not str:
        raise TypeError("A JSONL store path must be an exact str")
    if type(mode) is not str or mode not in ("create", "open"):
        raise ValueError("The open mode must be exactly 'create' or 'open'")
    if type(fsync) is not bool:
        raise TypeError("fsync must be a bool")
    if not path or "\x00" in path:
        raise ownership.StoragePathError(
            "A JSONL store path must be non-empty without NUL"
        )
    try:
        os.fsencode(path)
    except UnicodeError as error:
        raise ownership.StoragePathError(
            "A JSONL store path must be a filesystem name"
        ) from error
    head, name = os.path.split(path.rstrip("/") or path)
    if name in ("", ".", ".."):
        raise ownership.StoragePathError(
            "A JSONL store path must end in a directory name"
        )
    return ownership.StoreRequest(head, name, "create" if mode == "create" else "open")


def _check_directory(info: os.stat_result, directory: str) -> None:
    if not stat.S_ISDIR(info.st_mode):
        raise ownership.UnsupportedStoragePath(
            f"The JSONL store {directory!r} is not a directory"
        )
    if info.st_uid != os.geteuid():
        raise ownership.UnsupportedStoragePath(
            f"The JSONL store {directory!r} belongs to another user"
        )


def _store_name(name: str) -> bool:
    match = _SIDECAR.fullmatch(name) or _RECLAIM.fullmatch(name)
    if match is not None:
        return int(match[1]) <= SAFE_INTEGER
    return name in (MAIN_FILE, LOCK_FILE)


def _entries(dir_fd: int, directory: str) -> dict[str, os.stat_result]:
    """Every entry by a raw listing: only store names, each a private regular file."""

    found: dict[str, os.stat_result] = {}
    for name in os.listdir(dir_fd):
        if not _store_name(name):
            raise ownership.UnsupportedStoragePath(
                f"The JSONL store {directory!r} holds an entry that is not a store file"
            )
        info = ownership._lstat(name, dir_fd)
        if info is None:
            continue
        label = f"store file {os.path.join(directory, name)!r}"
        ownership._refuse_unusable(info, label, by_name=False)
        found[name] = info
    return found


def _check_mode(entries: dict[str, os.stat_result], mode: str, directory: str) -> None:
    if mode == "create":
        if set(entries) - {LOCK_FILE}:
            raise ownership.StorageExistsError(
                f"Cannot create the JSONL store {directory!r}: it is not empty"
            )
    elif MAIN_FILE not in entries:
        raise ownership.StorageNotFoundError(
            f"No JSONL store at {directory!r}: {MAIN_FILE} is missing"
        )


def _make_private(dir_fd: int, name: str, info: os.stat_result, label: str) -> None:
    """Set a checked store file to ``0600`` by name (it may be ``0000``)."""

    if stat.S_IMODE(info.st_mode) == ownership.FILE_MODE:
        return
    os.chmod(name, ownership.FILE_MODE, dir_fd=dir_fd)
    now = ownership._lstat(name, dir_fd)
    if (
        now is None
        or (now.st_dev, now.st_ino) != (info.st_dev, info.st_ino)
        or stat.S_IMODE(now.st_mode) != ownership.FILE_MODE
    ):
        raise ownership.UnsupportedStoragePath(
            f"The {label} changed while it was checked"
        )


def _lock_directory(dir_fd: int, directory: str) -> ownership._Held:
    label = f"lock file {os.path.join(directory, LOCK_FILE)!r}"
    with ownership._REGISTRY_LOCK:
        try:
            fd = os.open(
                LOCK_FILE,
                os.O_RDWR | os.O_CREAT | ownership._FILE_FLAGS,
                ownership.FILE_MODE,
                dir_fd=dir_fd,
            )
        except OSError as error:
            raise ownership.UnsupportedStoragePath(
                f"Cannot open the {label}"
            ) from error
        try:
            info = ownership._private_fd(fd, label)
            key = (info.st_dev, info.st_ino)
            if ownership._owned_here(key, None):
                raise ownership.StorageOwnershipError(
                    f"The JSONL store {directory!r} is already open in this process"
                )
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ownership.StorageOwnershipError(
                    f"The JSONL store {directory!r} is owned by another process"
                    + ownership._holder(fd)
                ) from None
            except OSError as error:
                raise ownership.UnsupportedStoragePath(
                    f"The filesystem refuses an exclusive lock on the {label}"
                ) from error
            current = ownership._lstat(LOCK_FILE, dir_fd)
            if current is None or (current.st_dev, current.st_ino) != key:
                raise ownership.StorageOwnershipError(
                    f"The {label} was replaced while it was being locked"
                )
            held = ownership._Held(key, fd, -1, os.getpid())
            ownership._REGISTRY[key] = held
            return held
        except BaseException:
            os.close(fd)
            raise


def _create_main(dir_fd: int, directory: str) -> None:
    label = f"store file {os.path.join(directory, MAIN_FILE)!r}"
    try:
        fd = os.open(
            MAIN_FILE,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            ownership.FILE_MODE,
            dir_fd=dir_fd,
        )
    except FileExistsError:
        raise ownership.StorageExistsError(
            f"Cannot create the JSONL store {directory!r}: {MAIN_FILE} exists"
        ) from None
    try:
        ownership._private_fd(fd, label)
    finally:
        os.close(fd)
    ownership._sync_directory(dir_fd)


def _classify_store(
    parent_fd: int, name: str, directory: str, mode: str
) -> os.stat_result | None:
    """Step 1: the store directory by ``lstat`` and its filesystem, no effect."""

    info = ownership._lstat(name, parent_fd)
    if info is None:
        if mode == "open":
            raise ownership.StorageNotFoundError(f"No JSONL store at {directory!r}")
        return None
    _check_directory(info, directory)
    if info.st_dev != os.fstat(parent_fd).st_dev:
        # A mount point: the classified parent says nothing about it.
        try:
            probe = os.open(name, ownership._DIRECTORY_FLAGS, dir_fd=parent_fd)
        except PermissionError:
            raise ownership.UnsupportedStoragePath(
                f"Cannot classify the filesystem of {directory!r}"
            ) from None
        try:
            ownership.classify_directory(probe)
        finally:
            os.close(probe)
    return info


def _private_directory(
    parent_fd: int, name: str, directory: str, info: os.stat_result | None
) -> tuple[int, os.stat_result]:
    """Step 2: create the directory ``0700`` or set it to ``0700``; open it."""

    if info is None:
        try:
            os.mkdir(name, ownership.DIRECTORY_MODE, dir_fd=parent_fd)
        except FileExistsError:
            # A concurrent create made it first: check it as an existing one.
            info = ownership._lstat(name, parent_fd)
            if info is None:
                raise
            _check_directory(info, directory)
        else:
            os.chmod(name, ownership.DIRECTORY_MODE, dir_fd=parent_fd)
            ownership._sync_directory(parent_fd)
    if info is not None and stat.S_IMODE(info.st_mode) != ownership.DIRECTORY_MODE:
        os.chmod(name, ownership.DIRECTORY_MODE, dir_fd=parent_fd)
    dir_fd = os.open(name, ownership._DIRECTORY_FLAGS, dir_fd=parent_fd)
    try:
        identity = os.fstat(dir_fd)
        _check_directory(identity, directory)
        if info is not None and _key(info) != _key(identity):
            raise ownership.UnsupportedStoragePath(
                f"The JSONL store {directory!r} changed while it was checked"
            )
        if stat.S_IMODE(identity.st_mode) != ownership.DIRECTORY_MODE:
            raise ownership.UnsupportedStoragePath(
                f"The filesystem cannot keep {directory!r} owner-only"
            )
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd, identity


def _key(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _own_directory(
    dir_fd: int, identity: os.stat_result, directory: str, mode: str
) -> tuple[ownership._Held, list[str]]:
    """Steps 3 to 5: check, lock, check again under the lock, then create."""

    entries = _entries(dir_fd, directory)
    _check_mode(entries, mode, directory)
    lock = entries.get(LOCK_FILE)
    if lock is not None:
        # Already checked as this user's regular file: a 0000 lock opens.
        _make_private(dir_fd, LOCK_FILE, lock, "lock file")
    held = _lock_directory(dir_fd, directory)
    try:
        now = ownership._lstat(directory)
        if now is None or _key(now) != _key(identity):
            raise ownership.UnsupportedStoragePath(
                f"The JSONL store {directory!r} changed while it was opened"
            )
        entries = _entries(dir_fd, directory)
        _check_mode(entries, mode, directory)
        # A competing creator may have completed since the first check.
        # Publish this owner's diagnostic only after admission under the lock.
        os.ftruncate(held.fd, 0)
        try:
            os.pwrite(held.fd, ownership._diagnostic(), 0)
        except OSError:
            pass  # Only the lock decides ownership.
        for entry, entry_info in entries.items():
            if entry != LOCK_FILE:
                _make_private(dir_fd, entry, entry_info, f"store file {entry!r}")
        if mode == "create":
            _create_main(dir_fd, directory)
            return held, [LOCK_FILE, MAIN_FILE]
        return held, sorted(entries)
    except BaseException:
        _unlock(held)
        raise


def _acquire(request: ownership.StoreRequest) -> tuple[_DirectoryOwner, list[str]]:
    """Own the store directory in decision 7's order; return its entry names.

    (1) Classify the existing ancestor and the store directory, no effect
    (``_open_directory`` classifies before it creates a missing parent of a
    ``create``); (2) the directory's mode; (3) every entry and the explicit
    mode; (4) the lock; (5) every check again under the lock.
    """

    plan = ownership._resolve(request)
    directory = plan.path.database
    name = plan.path.name
    parent_fd = ownership._open_directory(plan)
    try:
        info = _classify_store(parent_fd, name, directory, request.mode)
        dir_fd, identity = _private_directory(parent_fd, name, directory, info)
    finally:
        os.close(parent_fd)
    try:
        held, names = _own_directory(dir_fd, identity, directory, request.mode)
    finally:
        os.close(dir_fd)
    return _DirectoryOwner(directory, held), names


def open_jsonl_storage(
    path: str,
    *,
    mode: str,
    fsync: bool = False,
    _files: Callable[[_Files], _Files] | None = None,
) -> JsonlStorage:
    """Own the directory ``path`` and open (``mode="open"``) or create a store.

    ``fsync`` flushes every affected sidecar, and the directory when one of
    them is new, before the markers are appended
    (Pi's option; decision 8 states what it claims). ``_files`` is private:
    tests wrap the factory's file system to observe and fail operations.
    """

    request = _admit(path, mode, fsync)
    owner, names = _acquire(request)
    try:
        files: _Files = _PrivateFiles(cwd=owner.directory)
        if _files is not None:
            files = _files(files)
        storage = JsonlStorage(files, owner.directory, fsync, owner, _private=_PRIVATE)
        storage._recover(names)
    except BaseException:
        owner.close()
        raise
    return storage
