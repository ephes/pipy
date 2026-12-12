"""Read-only viewer of one durable product store beside its writer (DE43d, U56).

``open_durable_viewer(path, workspace=...)`` opens an existing durable SQLite
store without the store lease: one read-only SQLite connection
(``mode=ro`` and ``query_only``) reads committed state from WAL snapshots
while another process, or another session in this process, writes it. The
viewer never writes, never recovers or resumes anything and never wakes a
task (Pi ``HarnessOptions.readOnly``): every product call that would write
or execute refuses ``read_only`` before it reaches storage.

Coordinator decision (2026-12-02): option A of the DE43 work orders, the
passive path instead of a lease, because the use case is a viewer beside the
running TUI, RPC or SDK process.

Reads:

- ``completed()``: the committed conversation view (the same
  ``CompletedSnapshot`` the product's completed watch delivers). A capture
  reads several tables; it is accepted only when SQLite's ``data_version``
  did not change across it, so it shows one committed state, and is retried
  a bounded number of times while a writer commits (``busy`` after that).
- ``inspect()``: allowlisted task metadata, as passive inspection (no task
  definitions, so compatibility is ``unknown`` for live tasks).
- ``changed()`` / ``wait_changed(timeout)``: whether another connection has
  committed since the last read (``data_version`` polling; there is no
  in-process publication across processes).

- ``imported_history()``: a migrated store's imported native branch
  (DE44j), as the writer's ``imported_history()`` reads it (DE44f), without
  writing or settling anything.
- ``compacting()``: whether the committed ``pipy.live`` lists a compaction
  (Pi ``isCompacting``; it leaves the ``changed()`` mark), and
  ``completed_compacting()`` both reads of one committed state; ``model``:
  the store's committed provider and model.

The store must already exist and carry the current schema; the viewer never
creates, migrates or checkpoints it. ``close()`` closes the connection.

``ViewerFollow`` (DE43d2) polls one viewer on a private thread and hands each
newly committed state to a callback; the read-only modes of ``pipy durable
rpc`` and ``pipy durable tui`` draw their events and rows from it.

The viewer is for another process than the writer: a store owned in this
process refuses ``busy`` (a second connection beside the owning one is
outside the ownership contract), and while a viewer is open an owner open of
the same store in this process refuses (``ownership.claim_viewer``). Refusals are ``DurableProductError``
(an inspection refusal keeps its code).
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import weakref
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, TypeVar

from pipy_harness.native.agent.messages import AgentTranscriptMessage
from pipy_harness.native.durable import sqlite_schema
from pipy_harness.native.durable.completed_values import CompletedSnapshot, capture
from pipy_harness.native.durable.inspection import inspect_live, inspect_task
from pipy_harness.native.durable.inspection_values import (
    InspectionError,
    InspectionPage,
    TaskInspection,
)
from pipy_harness.native.durable.ownership import (
    StorageNotFoundError,
    StorageOwnershipError,
    StoragePath,
    claim_viewer,
)
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.product_compaction import compacting
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import SqliteStorage
from pipy_harness.native.durable.sqlite_connection import (
    BUSY_TIMEOUT_SECONDS,
    _uri,
)
from pipy_harness.native.durable.storage import Cursor

T = TypeVar("T")

# Captures retried while a writer keeps committing before ``busy``.
CAPTURE_ATTEMPTS = 16
POLL_SECONDS = 0.05


class _NotOwned:
    """The viewer holds no PathOwner: nothing to fork-guard or release."""

    forked = False


class _ReadOnlyDatabase:
    """The ``OwnedDatabase`` surface ``SqliteStorage`` reads through, over one
    read-only connection and without the store lease."""

    def __init__(
        self,
        path: StoragePath,
        connection: sqlite3.Connection,
        release: Callable[[], None],
    ) -> None:
        self.path = path
        self.owner = _NotOwned()
        self._connection = connection
        self._lock = threading.Lock()
        self._closed = False
        # Closes the connection, then gives the claim back: on ``close()``, or
        # when a viewer that was never closed is collected, so an unclosed
        # viewer cannot keep this process's owner opens refused for good.
        self._finalizer = weakref.finalize(self, _let_go, connection, release)

    def connection(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise DurableProductError("closed")
            return self._connection

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._finalizer()


def _let_go(connection: sqlite3.Connection, release: Callable[[], None]) -> None:
    try:
        # A read-only connection never checkpoints; it only lets go.
        connection.close()
    finally:
        # Only after the connection (and its locks) is gone may an owner in
        # this process open the store.
        release()


def _connect(
    path: Path,
) -> tuple[StoragePath, sqlite3.Connection, Callable[[], None]]:
    try:
        database = os.path.realpath(path, strict=True)
    except OSError:
        raise DurableProductError("not_found") from None
    if not os.path.isfile(database):
        raise DurableProductError("not_found")
    storage_path = StoragePath(os.path.dirname(database), os.path.basename(database))
    try:
        # A second connection beside this process's own writer is outside the
        # ownership contract: view a store from another process than its
        # writer. While claimed, an owner open of it here is refused too.
        release = claim_viewer(storage_path)
    except StorageNotFoundError:
        raise DurableProductError("not_found") from None
    except StorageOwnershipError:
        raise DurableProductError("busy") from None
    try:
        return storage_path, _validated(database), release
    except BaseException:
        release()
        raise


def _validated(database: str) -> sqlite3.Connection:
    try:
        connection = sqlite3.connect(
            _uri(database, "ro"),
            uri=True,
            timeout=BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
            check_same_thread=False,
        )
    except sqlite3.Error:
        raise DurableProductError("unavailable") from None
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        if connection.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raise DurableProductError("incompatible")
        migrations = sqlite_schema._active()
        version = sqlite_schema.validate_store(
            connection, migrations, label=f"database {database!r}"
        )
        if version != sqlite_schema._target(migrations):
            raise DurableProductError("incompatible")
    except DurableProductError:
        connection.close()
        raise
    except Exception as failed:  # noqa: BLE001 - private store payloads stay private
        connection.close()
        # A lock held elsewhere is no verdict on the store's format.
        code = "busy" if sqlite_lock_error(failed) else "incompatible"
        raise DurableProductError(code) from None
    return connection


def sqlite_lock_error(failed: BaseException) -> bool:
    """Whether ``failed`` (or what it wraps) is SQLite's BUSY or LOCKED."""
    seen: set[int] = set()
    current: BaseException | None = failed
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, sqlite3.Error):
            code = getattr(current, "sqlite_errorcode", None)
            if type(code) is int and code & 0xFF in (5, 6):  # BUSY, LOCKED
                return True
        current = current.__cause__ or current.__context__
    return False


class DurableViewer:
    """Read-only access to one durable store; never writes or executes."""

    def __init__(
        self,
        path: Path,
        workspace: Path,
        database: _ReadOnlyDatabase,
        storage: SqliteStorage,
    ) -> None:
        self.path = path
        self._workspace = workspace
        self._database = database
        self._storage = storage
        self._session = Session(storage)
        self._lock = threading.Lock()
        self._closed = False
        self._seen: int | None = None
        # The proven seed draft of an unseeded migrated store (``_draft``).
        self._proven: dict[str, Any] | None = None
        bound = self._stable(lambda: header(storage, path, workspace))
        self.conversation_id = int(bound["conversation"])
        # The committed provider and model selection of the store's profile.
        self.model: tuple[str, str] = (
            str(bound["selection"][0]),
            str(bound["selection"][1]),
        )

    def _version(self) -> int:
        row = self._database.connection().execute("PRAGMA data_version").fetchone()
        return int(row[0])

    def _stable(self, read: Any, *, mark: bool = True) -> Any:
        """``read()`` while no other connection committed across it.

        ``mark`` makes the read's state the one ``changed()`` compares
        against; a read whose result is not a view of the conversation
        (``compacting()``) leaves the mark, so it never hides a commit from
        a caller polling ``changed()`` before ``completed()``.
        """
        with self._lock:
            if self._closed:
                raise DurableProductError("closed")
            for _ in range(CAPTURE_ATTEMPTS):
                before = self._version()
                try:
                    value = read()
                except Exception as error:  # noqa: BLE001 - mapped to fixed codes below
                    if self._version() != before:
                        # Torn by a writer's commit (inspection wraps that as
                        # ``unavailable``): read again.
                        continue
                    if isinstance(error, DurableProductError):
                        raise
                    if isinstance(error, InspectionError):
                        raise DurableProductError(error.code) from None
                    # Not torn by a commit: the committed state is refused.
                    raise DurableProductError("incompatible") from None
                if self._version() == before:
                    if mark:
                        self._seen = before
                    return value
            raise DurableProductError("busy")

    # -- reads ----------------------------------------------------------------

    def completed(self) -> CompletedSnapshot:
        """The committed conversation view as of one committed state."""
        cid = self.conversation_id
        return self._stable(lambda: capture(self._storage, cid))  # type: ignore[no-any-return]

    def inspect(
        self,
        task_id: int | None = None,
        *,
        limit: int = 128,
        cursor: Cursor | None = None,
    ) -> TaskInspection | InspectionPage | None:
        """Passive task metadata (no definitions: live tasks are ``unknown``)."""
        if task_id is not None:
            return self._stable(lambda: inspect_task(self._session, task_id))  # type: ignore[no-any-return]
        return self._stable(  # type: ignore[no-any-return]
            lambda: inspect_live(
                self._session,
                conversation_id=self.conversation_id,
                limit=limit,
                cursor=cursor,
            )
        )

    def imported_history(self) -> tuple[AgentTranscriptMessage, ...]:
        """A migrated store's imported branch (DE44j), read as the product's
        ``imported_history()`` reads it: the seed entry once the writer's
        first admission wrote it, before that the proven seed draft, built
        here read-only while the store's route selects this path. Empty for
        any other store and for history that cannot be seeded. Never writes
        and does not move the ``changed()`` mark."""
        from pipy_harness.native.legacy_seed import imported_transcript

        storage = self._storage

        def read() -> tuple[AgentTranscriptMessage, ...]:
            value = header(storage, self.path, self._workspace)
            # The conversation bound at open, as ``completed()`` reads it.
            return imported_transcript(
                storage, value, self.conversation_id, lambda: self._draft(value)
            )

        return self._stable(read, mark=False)  # type: ignore[no-any-return]

    def _draft(self, value: dict[str, Any]) -> dict[str, Any] | None:
        """The seed draft of an activated store not seeded yet, or ``None``.

        Passive: the route is read without settling or repairing it (the
        writer's open does both), and a store the route does not select
        (staged, reversed or another copy) shows no imported history. The
        proof runs once per viewer; the staged rows it reads never change.
        """
        from pipy_harness.native.durable.legacy_import import import_record
        from pipy_harness.native.legacy_seed import SeedRefused, legacy_seed
        from pipy_harness.native.session_routes import read_route

        legacy = value["legacy_import"]
        try:
            record = import_record(self._storage)
            route = read_route(legacy, repair=False)
        except Exception:  # noqa: BLE001 - passive: no draft, never a failed view
            # An unreadable or malformed import record, route or lock
            # directory shows no draft instead of failing the view's reads
            # (``_stable`` still reads again when a commit tore the read).
            return None
        if (
            record is None
            or record.get("identity") != legacy
            or route is None
            or route.store != "sqlite"
            or route.path != str(self.path)
            or (record.get("source"), record.get("sha256"))
            != (route.source, route.sha256)
        ):
            return None
        if self._proven is None:
            try:
                # Passive: the writer's agent is unknown here. The draft
                # is the same with or without one (DE44r); a store whose
                # writer cannot seed it refuses input on its own.
                self._proven = legacy_seed(self._storage, value, agent=True)
            except SeedRefused:
                return None
        return self._proven

    def compacting(self) -> bool:
        """Whether the committed ``pipy.live`` lists a compaction (does not
        move the ``changed()`` mark)."""
        cid = self.conversation_id
        return bool(self._stable(lambda: compacting(self._storage, cid), mark=False))

    def completed_compacting(self) -> tuple[CompletedSnapshot, bool]:
        """``completed()`` and ``compacting()`` of one committed state."""
        cid = self.conversation_id
        return self._stable(  # type: ignore[no-any-return]
            lambda: (capture(self._storage, cid), compacting(self._storage, cid))
        )

    def changed(self) -> bool:
        """Whether another connection committed since the last read."""
        with self._lock:
            if self._closed:
                raise DurableProductError("closed")
            return self._version() != self._seen

    def wait_changed(self, timeout: float) -> bool:
        """Poll ``data_version`` until a commit or ``timeout`` seconds pass."""
        deadline = time.monotonic() + timeout
        while True:
            if self.changed():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(POLL_SECONDS, remaining))

    # -- refused writes -------------------------------------------------------
    # Pi readOnly: rejected before storage, also for an empty commit.

    def _read_only(self, *args: object, **kwargs: object) -> None:
        raise DurableProductError("read_only")

    submit = submit_continue = resume = _read_only
    authorize_retry = adjudicate_interrupted = verify_blocked = commit = _read_only
    steer = follow_up = abort = abort_retry = compact = configure = _read_only

    # -- lifetime -------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._database.close()

    def __enter__(self) -> DurableViewer:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class ViewerFollow:
    """Hand each committed state another connection publishes to ``apply``.

    One daemon thread polls ``viewer.changed()`` every ``interval`` seconds;
    on a change it reads ``viewer.completed()`` and calls ``apply`` with it,
    both under ``lock`` (the caller's readers take the same lock, so what
    they answer and what ``apply`` writes stay in one order). Polling sees
    the committed state at each poll, not every commit in between; the
    committed projections take such a coalesced snapshot as the commits
    that led to it. A capture refused ``busy`` (a writer kept committing)
    is retried at the next poll. Any other failure, also one raised by
    ``apply``, ends the follow: ``on_end(code)`` is called once on the
    follow thread, unless ``stop()`` came first. The caller reads its own
    baseline before ``start()``. ``changed()`` compares with the viewer's
    last marking read, so a caller that reads ``completed()`` itself must
    hand what it read to ``apply`` under ``lock`` too, or that state is
    never followed.
    """

    def __init__(
        self,
        viewer: DurableViewer,
        apply: Callable[[CompletedSnapshot], object],
        *,
        lock: threading.Lock,
        on_end: Callable[[str], object],
        interval: float = POLL_SECONDS,
        name: str = "pipy-durable-viewer-follow",
    ) -> None:
        self._viewer = viewer
        self._apply = apply
        self._lock = lock
        self._on_end = on_end
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop polling and join the thread (no ``on_end`` after this)."""
        self._stop.set()
        if self._thread.ident is not None and self._thread is not (
            threading.current_thread()
        ):
            self._thread.join()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                with self._lock:
                    if self._stop.is_set():
                        return
                    if self._viewer.changed():
                        self._apply(self._viewer.completed())
                continue
            except DurableProductError as error:
                if error.code == "busy":
                    continue
                code = error.code
            except Exception:  # noqa: BLE001 - private payloads stay private
                code = "unavailable"
            if not self._stop.is_set():
                self._on_end(code)
            return


def open_durable_viewer(path: Path, *, workspace: Path) -> DurableViewer:
    """Open an existing durable store read-only, beside any writer."""
    if type(path) is not type(Path()) or type(workspace) is not type(Path()):
        raise DurableProductError("invalid_request")
    # The product's binding names the absolute path and workspace.
    exact = path.absolute().parent.resolve() / path.name
    workspace = workspace.resolve()
    storage_path, connection, release = _connect(exact)
    database = _ReadOnlyDatabase(storage_path, connection, release)
    try:
        storage = SqliteStorage(database)  # type: ignore[arg-type]
        return DurableViewer(exact, workspace, database, storage)
    except DurableProductError:
        database.close()
        raise
    except Exception:  # noqa: BLE001 - private store payloads stay private
        database.close()
        raise DurableProductError("incompatible") from None


__all__ = ["DurableViewer", "ViewerFollow", "open_durable_viewer"]
