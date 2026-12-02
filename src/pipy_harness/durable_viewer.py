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

The store must already exist and carry the current schema; the viewer never
creates, migrates or checkpoints it. ``close()`` closes the connection.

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
    except Exception:  # noqa: BLE001 - private store payloads stay private
        connection.close()
        raise DurableProductError("incompatible") from None
    return connection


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
        self.conversation_id = self._stable(
            lambda: int(header(storage, path, workspace)["conversation"])
        )

    def _version(self) -> int:
        row = self._database.connection().execute("PRAGMA data_version").fetchone()
        return int(row[0])

    def _stable(self, read: Any) -> Any:
        """``read()`` while no other connection committed across it."""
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
    authorize_retry = adjudicate_interrupted = commit = _read_only
    steer = follow_up = abort = compact = configure = _read_only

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


__all__ = ["DurableViewer", "open_durable_viewer"]
