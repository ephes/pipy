"""Passive discovery of ordinary sessions of both kinds (DE44a).

A workspace bucket holds native JSONL trees (``*.jsonl``) and born-durable
SQLite stores (``*.sqlite``). Discovery lists both as candidates without
opening a writer, a lease or a fence, and without writing anything (not the
activity marker, not a route):

- A JSONL tree is one candidate. Its DE41 route is resolved first: the tree
  a route moved to SQLite is one candidate of kind ``sqlite`` targeting the
  selected store (wherever that store lives), listed here in the frozen
  tree's bucket; a damaged route, or a destination that does not bind the
  route's identity and generation, is one candidate that refuses with
  ``recovery`` set; a same-ID copy that is not the routed tree is not listed.
- A SQLite store is a candidate only when its committed product header
  names an outer ``session_id`` (born durable) that no DE41 route reserves.
  A store that names ``legacy_import`` (a stage or a routed destination) is
  never listed on its own; a store without either key is an explicit
  path-bound store, reachable by exact path only.

Ranking (newest first): a JSONL tree by its file modification time as before;
a SQLite candidate by its activity marker when the marker's identity and
route generation match, otherwise a routed candidate by its route record's
modification time, otherwise it ranks oldest (:data:`UNRANKED`).

Discovery is a snapshot: a listing confers no write authority, and the
writer validates the selected binding again under its lease
(``expected_binding``), so a session changed after it was listed is refused
``stale`` rather than opened. What discovery cannot judge it refuses
instead of guessing (:class:`DiscoveryBusy`): a store locked or committing
through its header read (``busy``), a bucket, tree or store this process
may not read (``unreadable``). Damaged files are skipped, as the native
listing skips them.

Closing any descriptor of a database drops this process's SQLite record
locks on it, so discovery reads by name only inside
``ownership.passive_reads()``, i.e. while this process holds no database
(other threads' acquisitions wait for the scope). While this process holds
one, discovery refuses ``busy`` and the identity check of a creation runs
in a short-lived child process.

New born-durable stores are made by :func:`create_session_store`: built
under a private name, then published under the bucket's exclusive directory
claim and the identity's writer fence with a no-replace rename after the
identity check, so a store name is either absent or a bound store.

The known limits of this design are listed in the DE44a section of
``docs/specs/2026-12-09-durable-de44-slices.md``.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from .durable.ownership import passive_reads
from .session_activity import activity_time
from .session_routes import (
    Route,
    RouteRecoveryRequired,
    SessionMigrated,
    read_route,
    route_time,
    same_file,
)
from .session_tree import validate_session_id
from .session_writer_fence import (
    WriterFenceUnavailable,
    _make_durable_directory,
    claim_directory,
    claim_identity,
    rename_no_replace,
)

if TYPE_CHECKING:
    from .agent.request import AgentProviderRequestSnapshot
    from .durable.generation_agent import AgentSource
    from .durable.product_values import DurableProviderProfile
    from .durable.session_core import SyncTx
    from .durable.tool_execution import ToolRegistration
    from .session_tree_commands import SessionListEntry

Kind = Literal["jsonl", "sqlite"]
STORE_SUFFIX = ".sqlite"
TREE_SUFFIX = ".jsonl"
UNRANKED = float("-inf")
RECOVERY = "recovery_required"
_NEW_PREFIX = ".pipy-new-"
# Header reads retried while a writer keeps committing (as the viewer does).
_READ_ATTEMPTS = 16
_SQLITE_MAGIC = b"SQLite format 3\x00"
# Open errors that say the name reaches no file (or a link loop): skipped.
_ABSENT = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG)


class SessionIdentityTaken(ValueError):
    """A session with this identity exists in the bucket or has a route."""


class DiscoveryBusy(RuntimeError):
    """Discovery cannot list completely now; ``reason`` says why.

    ``busy``: this process holds a durable database (nothing is read by
    name), or a store is locked or kept committing through its header read
    (retry). ``unreadable``: a bucket or session file exists that cannot be
    read (fix its permissions); it may be the latest or the asked ID.
    """

    def __init__(
        self,
        message: str = (
            "a durable session is open in this process; discover sessions "
            "from another process"
        ),
        reason: Literal["busy", "unreadable"] = "busy",
    ) -> None:
        super().__init__(message)
        self.reason = reason


class SessionFileUnreadable(Exception):
    """A name that may be a session cannot be read: the open or read failed
    and the name is not confirmed absent. Discovery stops (``unreadable``)
    and identity checks fail closed, since it may be any session."""


class BindingUnreadable(Exception):
    """A store's binding cannot be read here; ``reason`` says why.

    ``busy``: this process holds a database, or a writer holds the store
    locked or kept committing; ``unreadable``: the file or its SQLite files
    cannot be reached here (permissions, I/O, extra hard links);
    ``invalid``: the file is not a valid product store (another schema, no
    product header, a corrupt database, no regular file).
    """

    def __init__(self, reason: Literal["busy", "invalid", "unreadable"]) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class StoreBinding:
    """What a store's committed header binds, read passively.

    ``session_id`` is the outer identity (born durable or, for a store its
    DE41 route selects, the migrated one) and ``None`` for an explicit
    path-bound store, a stage or a store a reverse deselected; ``routed``
    marks an imported store; ``generation`` is the generation of the route
    that selects it; ``path`` is the spelling of the store's path its
    header binds (the one an open must use; it names the same file).
    """

    session_id: str | None
    workspace: str
    routed: bool
    generation: int | None = None
    path: str = ""
    name: str | None = None
    file: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class SessionCandidate:
    """One listed session; ``kind`` and ``path`` name the store an open uses."""

    session_id: str
    kind: Kind
    path: Path
    listed: Path
    rank: float
    cwd: str
    name: str | None = None
    message_count: int = 0
    generation: int | None = None
    recovery: str | None = None
    # Listed in the bucket a global scan was asked to list first.
    here: bool = False
    # The (device, inode) of the tree it was listed by: links to one file
    # are one session.
    file: tuple[int, int] | None = None


# -- discovery -----------------------------------------------------------------


def discover_sessions(bucket: Path) -> list[SessionCandidate]:
    """Every candidate of one workspace bucket, most recently used first.

    Raises :class:`DiscoveryBusy` while this process holds a database, or
    when a session file cannot be judged now.
    """
    with passive_reads() as idle:
        if not idle:
            raise DiscoveryBusy
        return _ranked(_collect([bucket]))


def discover_all_sessions(
    sessions_root: Path, first: Path | None = None
) -> list[SessionCandidate]:
    """Candidates of every bucket under ``sessions_root``, most recent first.

    Each physical directory is listed once, so an alias of a bucket does not
    list its sessions twice. The directory of bucket ``first`` (this
    workspace's) is listed before the others, and its rows are marked
    ``here``, so a file linked into it and another bucket keeps its local
    row.
    """
    with passive_reads() as idle:
        if not idle:
            raise DiscoveryBusy
        buckets, local = _buckets(sessions_root.expanduser(), first)
        found = _collect(buckets)
        if local:
            found = [
                replace(c, here=True) if c.listed.parent == buckets[0] else c
                for c in found
            ]
        return _ranked(found)


def _buckets(root: Path, first: Path | None) -> tuple[list[Path], bool]:
    """The bucket directories under ``root``, each physical one once, and
    whether the first is the directory of ``first``. A missing root holds
    nothing; one that cannot be listed stops discovery."""
    try:
        names = sorted(os.listdir(root))
    except (FileNotFoundError, NotADirectoryError):
        return [], False
    except OSError:
        raise _unreadable_stop(root) from None
    local = None if first is None else _dir_id(first)
    seen: set[tuple[int, int]] = set()
    buckets: list[Path] = []
    found_local = False
    for name in names:
        if not (name.startswith("--") and name.endswith("--")):
            continue
        path = root / name
        try:
            info = os.stat(path)
        except OSError as failed:
            if failed.errno in _ABSENT:
                continue
            raise _unreadable_stop(path) from None
        key = (info.st_dev, info.st_ino)
        if not stat.S_ISDIR(info.st_mode) or key in seen:
            continue
        seen.add(key)
        if key == local:
            buckets.insert(0, path)
            found_local = True
        else:
            buckets.append(path)
    return buckets, found_local


def _dir_id(directory: Path) -> tuple[int, int] | None:
    try:
        info = os.stat(directory)
    except OSError:
        return None
    return (info.st_dev, info.st_ino) if stat.S_ISDIR(info.st_mode) else None


def _collect(buckets: list[Path]) -> list[SessionCandidate]:
    rows: list[SessionCandidate] = []
    for bucket in buckets:
        trees, stores = _session_files(bucket)
        for path in trees:
            row = _tree_row(path)
            if row is not None:
                rows.append(row)
        for path in stores:
            row = _store_row(path)
            if row is not None:
                rows.append(row)
    return _one_per_file(rows)


def _ranked(found: list[SessionCandidate]) -> list[SessionCandidate]:
    # Stable: equal ranks keep the listing order.
    found.sort(key=lambda candidate: candidate.rank, reverse=True)
    return found


def _one_per_file(rows: list[SessionCandidate]) -> list[SessionCandidate]:
    """One row per tree file (the first listed): links to one tree, or to
    one routed tree, are one session."""
    seen: set[tuple[int, int]] = set()
    kept: list[SessionCandidate] = []
    for row in rows:
        if row.file is not None:
            if row.file in seen:
                continue
            seen.add(row.file)
        kept.append(row)
    return kept


def _session_files(bucket: Path) -> tuple[list[Path], list[Path]]:
    """The bucket's tree and store names, by suffix (hidden names are never
    sessions). A missing bucket is empty; one that cannot be listed stops
    discovery, since it may hold any session."""
    try:
        names = sorted(os.listdir(bucket))
    except (FileNotFoundError, NotADirectoryError):
        return [], []
    except OSError:
        raise _unreadable_stop(bucket) from None
    trees = [bucket / n for n in names if _visible(n, TREE_SUFFIX)]
    stores = [bucket / n for n in names if _visible(n, STORE_SUFFIX)]
    return trees, stores


def _visible(name: str, suffix: str) -> bool:
    return not name.startswith(".") and name.endswith(suffix)


def _unreadable_stop(path: Path) -> DiscoveryBusy:
    return DiscoveryBusy(
        f"{str(path)!r} cannot be read; fix its permissions", "unreadable"
    )


def _stop(path: Path, refused: BindingUnreadable) -> DiscoveryBusy:
    if refused.reason == "busy":
        return DiscoveryBusy("a session store is being written; retry")
    return DiscoveryBusy(
        f"the session store {str(path)!r} cannot be read or opened here; "
        "fix the permissions of it and its -wal and -shm files, or remove "
        "its extra hard links",
        "unreadable",
    )


# -- trees ---------------------------------------------------------------------


def _tree_row(path: Path) -> SessionCandidate | None:
    try:
        read = read_tree(path)
    except SessionFileUnreadable:
        raise _unreadable_stop(path) from None
    if read is None:
        return None
    entry, key = read
    return follow_route(
        SessionCandidate(
            entry.session_id,
            "jsonl",
            path,
            path,
            entry.mtime,
            entry.cwd,
            entry.name,
            entry.message_count,
            file=key,
        )
    )


def read_head(path: Path) -> bytes | None:
    """The first bytes of regular file ``path`` (enough for the SQLite
    magic); ``None`` when the name is absent or no regular file. Raises
    :class:`SessionFileUnreadable`. Called inside ``passive_reads()``."""
    read = _read_regular(path, len(_SQLITE_MAGIC))
    return None if read is None else read[0]


def is_store_head(head: bytes) -> bool:
    return head == _SQLITE_MAGIC


def _read_regular(path: Path, size: int = -1) -> tuple[bytes, os.stat_result] | None:
    """Read regular file ``path`` through one non-blocking descriptor (a
    FIFO or device is never waited on); ``None`` when the name is absent or
    no regular file. Any other failure raises :class:`SessionFileUnreadable`.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as failed:
        if failed.errno in _ABSENT:
            return None
        raise SessionFileUnreadable(str(path)) from None
    try:
        info = os.fstat(fd)
    except OSError:
        os.close(fd)
        raise SessionFileUnreadable(str(path)) from None
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as handle:
        try:
            return handle.read(size), info
        except OSError:
            raise SessionFileUnreadable(str(path)) from None


def read_tree(path: Path) -> tuple[SessionListEntry, tuple[int, int]] | None:
    """A native tree's listing entry and its file's (device, inode);
    ``None`` for an absent, non-regular or damaged file, or a database.
    Raises :class:`SessionFileUnreadable`. Called inside ``passive_reads()``.

    The one header rule for discovery and identity checks: the permissive
    loader's header, as the native writer requires one.
    """
    from .session_tree import MessageEntry, NativeSessionTree, _decode_file_entries
    from .session_tree_commands import SessionListEntry

    read = _read_regular(path)
    if read is None:
        return None
    raw, info = read
    if raw.startswith(_SQLITE_MAGIC):
        return None
    try:
        header, entries = _decode_file_entries(raw.decode("utf-8"))
        if header is None:
            return None
        tree = NativeSessionTree(header=header, path=None, persist=False)
        tree._load_entries(entries)
    except Exception:  # noqa: BLE001 - a damaged tree is no session
        return None
    entry = SessionListEntry(
        path=path,
        session_id=tree.session_id,
        name=tree.name,
        message_count=sum(1 for e in entries if isinstance(e, MessageEntry)),
        cwd=header.cwd,
        mtime=info.st_mtime,
    )
    return entry, (info.st_dev, info.st_ino)


def follow_route(
    base: SessionCandidate, *, exact: bool = False
) -> SessionCandidate | None:
    """Tree candidate ``base`` as its identity's DE41 route selects it.

    The one rule for listings and exact tree paths: no route, the tree
    itself; after a reverse, the tree the route records (a copy is
    ``None``); an active route, its store as one ``sqlite`` candidate when
    ``base`` is the route's frozen source (a copy is ``None``) and the
    store's header binds the route's identity and generation; a route that
    cannot be read, or a store that does not bind it, refuses
    ``recovery_required`` at the tree. A listing recognises the frozen
    source only in its own directory (one row, in its bucket); an
    ``exact`` path is the source when it reaches the same file.
    """
    try:
        # Passive: listing never repairs the routes directory.
        route = read_route(base.session_id, repair=False)
    except RouteRecoveryRequired:
        return replace(base, recovery=RECOVERY)
    except WriterFenceUnavailable:
        # Without a writer lock directory no session can have been migrated.
        return base
    if route is None:
        return base
    if route.store == "jsonl":
        return base if same_file(base.path, route.path) else None
    source = Path(route.source)
    if not (
        (exact or same_file(base.path.parent, str(source.parent)))
        and same_file(base.path, route.source)
    ):
        # Only the frozen tree in its own directory is the session: one
        # row, in the source's bucket.
        return None
    return _routed(base, route)


def _routed(base: SessionCandidate, route: Route) -> SessionCandidate:
    target = Path(route.path)
    bound = _read_binding(target)
    if isinstance(bound, BindingUnreadable) and bound.reason != "invalid":
        # Wherever the store lives, it refuses as an in-bucket store does.
        raise _stop(target, bound)
    if not (
        isinstance(bound, StoreBinding)
        and bound.routed
        and bound.session_id == route.identity
        and bound.generation == route.generation
    ):
        return replace(base, recovery=RECOVERY)
    marked = activity_time(target, route.identity, route.generation)
    if marked is None:
        marked = route_time(route.identity)
    return replace(
        base,
        kind="sqlite",
        path=target,
        rank=UNRANKED if marked is None else marked,
        generation=route.generation,
        # The store's committed binding names the workspace it opens in.
        cwd=bound.workspace,
    )


# -- stores --------------------------------------------------------------------


def _store_row(path: Path) -> SessionCandidate | None:
    bound = _read_binding(path)
    if isinstance(bound, BindingUnreadable):
        if bound.reason == "invalid":
            return None
        raise _stop(path, bound)
    if isinstance(bound, RouteRecoveryRequired):
        # An imported store is listed through its frozen tree.
        return None
    if bound.routed or bound.session_id is None:
        return None
    recovery: str | None = None
    try:
        if read_route(bound.session_id, repair=False) is not None:
            # An ID a DE41 route reserves names the route's session.
            return None
    except RouteRecoveryRequired:
        recovery = RECOVERY
    except WriterFenceUnavailable:
        pass  # Without a writer lock directory no ID can be routed.
    # The spelling the header binds is the one an open accepts.
    store = Path(bound.path) if bound.path else path
    marked = activity_time(store, bound.session_id, None)
    return SessionCandidate(
        bound.session_id,
        "sqlite",
        store,
        path,
        UNRANKED if marked is None else marked,
        bound.workspace,
        name=bound.name,
        file=bound.file,
        recovery=recovery,
    )


Outcome = StoreBinding | BindingUnreadable | RouteRecoveryRequired


def exact_binding(path: Path) -> StoreBinding:
    """A store's binding, read passively through a read-only connection.

    Raises :class:`BindingUnreadable`, or ``RouteRecoveryRequired`` when the
    route of an imported store cannot be read. Never writes and never
    repairs a route.
    """
    with passive_reads() as idle:
        if not idle:
            raise BindingUnreadable("busy")
        bound = _read_binding(path)
    if isinstance(bound, StoreBinding):
        return bound
    raise bound


def _read_binding(path: Path) -> Outcome:
    """The binding of the store at ``path``. Called inside an idle
    ``passive_reads()`` scope only.

    The writer's file rules come first, so nothing it would refuse is
    opened: a final link or a non-regular file is no store (``invalid``);
    extra hard links (SQLite would keep separate sidecars per name) are
    ``unreadable``.
    """
    try:
        info = os.lstat(path)
    except OSError as failed:
        absent = failed.errno in _ABSENT
        return BindingUnreadable("invalid" if absent else "unreadable")
    if not stat.S_ISREG(info.st_mode):
        return BindingUnreadable("invalid")
    if info.st_nlink != 1:
        return BindingUnreadable("unreadable")
    try:
        return replace(_binding(path), file=(info.st_dev, info.st_ino))
    except (BindingUnreadable, RouteRecoveryRequired) as refused:
        return refused


def _binding(path: Path) -> StoreBinding:
    exact = path.absolute().parent.resolve() / path.name
    bound, spelled = _read_header(exact)
    workspace = str(bound["workspace"])
    named = str(spelled)
    session_id = bound.get("session_id")
    legacy = bound.get("legacy_import")
    if type(session_id) is str or type(legacy) is not str:
        return StoreBinding(
            session_id if type(session_id) is str else None,
            workspace,
            False,
            path=named,
            name=str(bound["session_name"]) if bound.get("session_name") else None,
        )
    try:
        route = read_route(legacy, repair=False)
    except RouteRecoveryRequired:
        # (A subclass of ``WriterFenceUnavailable``.)
        raise
    except WriterFenceUnavailable:
        # Without a writer lock directory no store can have been activated.
        route = None
    if route is None or route.store != "sqlite" or not same_file(spelled, route.path):
        # A stage, or a store a reverse deselected: no session identity.
        return StoreBinding(None, workspace, True, path=named)
    return StoreBinding(legacy, workspace, True, route.generation, named)


def _read_header(exact: Path) -> tuple[dict[str, object], Path]:
    """The validated header of one committed state and the path spelling it
    binds, read through the viewer's read-only connection.

    The header check takes several reads; they are accepted only when no
    commit came between them (SQLite ``data_version``), retried a bounded
    number of times while a writer keeps committing, as the viewer does.
    """
    from pipy_harness.durable_viewer import _connect, _ReadOnlyDatabase

    from .durable.product_values import DurableProductError
    from .durable.sqlite import SqliteStorage

    try:
        storage_path, connection, release = _connect(exact)
    except DurableProductError as failed:
        if failed.code == "not_found":
            raise BindingUnreadable("invalid") from None
        raise _refusal(failed) from None
    database = _ReadOnlyDatabase(storage_path, connection, release)

    def version() -> int:
        return int(connection.execute("PRAGMA data_version").fetchone()[0])

    try:
        storage = SqliteStorage(database)  # type: ignore[arg-type]
        for _attempt in range(_READ_ATTEMPTS):
            before = version()
            bound = _checked_header(storage, exact)
            if version() == before:
                if bound is None:
                    raise BindingUnreadable("invalid")
                return bound
    except BindingUnreadable:
        raise
    except Exception as failed:  # noqa: BLE001 - a store that is not a session
        raise _refusal(failed) from None
    finally:
        database.close()
    raise BindingUnreadable("busy")


def _checked_header(
    storage: object, exact: Path
) -> tuple[dict[str, object], Path] | None:
    """The header and the path spelling it binds, or ``None``.

    The header binds the store's path as spelled at creation; read through
    another spelling of the same file (a case-insensitive file system), it
    is checked against its own spelling, so one store keeps one identity.
    """
    from .durable.product_binding import header, stored_header

    try:
        value = stored_header(storage)  # type: ignore[arg-type]
        if type(value) is not dict or type(value.get("workspace")) is not str:
            return None
        recorded = value.get("path")
        spelled = (
            Path(recorded)
            if type(recorded) is str and _same_entry(exact, recorded)
            else exact
        )
        bound = header(storage, spelled, Path(value["workspace"]))  # type: ignore[arg-type]
        return bound, spelled
    except Exception as failed:  # noqa: BLE001 - checked against a commit by the caller
        refused = _refusal(failed)
        if refused.reason != "invalid":
            raise refused from None
        return None


def _same_entry(path: Path, recorded: str) -> bool:
    """Whether ``path`` and ``recorded`` name one file without following a
    final link (the writer opens no store through one)."""
    try:
        return os.path.samestat(os.lstat(path), os.lstat(recorded))
    except (OSError, ValueError):
        return False


# SQLite result codes that say the file could not be reached, not what it
# holds: PERM, NOMEM, READONLY, INTERRUPT, IOERR, FULL, CANTOPEN, PROTOCOL,
# AUTH.
_SQLITE_ACCESS = (3, 7, 8, 9, 10, 13, 14, 15, 23)


def _refusal(failed: BaseException) -> BindingUnreadable:
    """Why a header read failed; only the file's content makes it ``invalid``.

    A lock held elsewhere (BUSY, LOCKED, or the viewer's ``busy``) is
    ``busy``; a failure to reach the file (CANTOPEN, PERM, IOERR, ..., or a
    connection that could not be made) is ``unreadable``, never a verdict
    on the store; anything else (another schema, no product header, a
    corrupt database) is ``invalid``.
    """
    from pipy_harness.durable_viewer import sqlite_lock_error

    from .durable.product_values import DurableProductError

    if sqlite_lock_error(failed) or (
        isinstance(failed, DurableProductError) and failed.code == "busy"
    ):
        return BindingUnreadable("busy")
    if isinstance(failed, DurableProductError) and failed.code == "unavailable":
        return BindingUnreadable("unreadable")
    code = _sqlite_code(failed)
    if code is not None and code & 0xFF in _SQLITE_ACCESS:
        return BindingUnreadable("unreadable")
    return BindingUnreadable("invalid")


def _sqlite_code(failed: BaseException) -> int | None:
    """The result code of the first SQLite error ``failed`` is or wraps."""
    seen: set[int] = set()
    current: BaseException | None = failed
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, sqlite3.Error):
            code = getattr(current, "sqlite_errorcode", None)
            if type(code) is int:
                return code
        current = current.__cause__ or current.__context__
    return None


# -- identity checks and creation ----------------------------------------------


def identity_taken(bucket: Path, session_id: str, *, routes: bool = True) -> bool:
    """Whether a session in ``bucket`` (either kind) uses ``session_id``.

    The same identity rule as discovery: a JSONL tree by the header the
    native loader accepts, a store by its committed header. A store whose
    header cannot be read now (``busy`` or ``unreadable``), a session file
    or a bucket that may not be read takes every identity (fail closed); a
    damaged file holds none. With ``routes``, an identity that has a DE41
    route (or whose route cannot be read) is taken too. While this process
    holds a database the check runs in a short-lived child process.
    """
    with passive_reads() as idle:
        if not idle:
            return _taken_elsewhere(bucket, session_id, routes)
        return _taken(bucket, session_id, routes)


def _taken(bucket: Path, session_id: str, routes: bool) -> bool:
    try:
        trees, stores = _session_files(bucket)
    except DiscoveryBusy:
        return True
    for path in trees:
        try:
            read = read_tree(path)
        except SessionFileUnreadable:
            return True
        if read is not None and read[0].session_id == session_id:
            return True
    for path in stores:
        bound = _read_binding(path)
        if isinstance(bound, StoreBinding) and bound.session_id == session_id:
            return True
        if isinstance(bound, BindingUnreadable) and bound.reason != "invalid":
            # Its identity is unknown until its header can be read.
            return True
    return routes and _route_takes(session_id)


def _route_takes(session_id: str) -> bool:
    try:
        return read_route(session_id, repair=False) is not None
    except RouteRecoveryRequired:
        return True
    except WriterFenceUnavailable:
        return False


def _taken_elsewhere(bucket: Path, session_id: str, routes: bool) -> bool:
    """:func:`identity_taken` in a child process, which holds no database.

    Fails closed: a check that cannot complete reports the identity taken.
    Isolated (no current directory on the path), but with this process's
    import path, so the child imports the same pipy however it was loaded.
    """
    command = [
        sys.executable,
        "-I",
        "-c",
        "import json, sys; sys.path[:0] = json.loads(sys.argv[1]); "
        "from pipy_harness.native.session_discovery import _child_main; "
        "_child_main(sys.argv[2:])",
        json.dumps([entry for entry in sys.path if entry]),
        str(bucket),
        session_id,
        "routes" if routes else "local",
    ]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=120, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return done.returncode != 0 or done.stdout.strip() != "free"


def _child_main(argv: list[str]) -> None:
    """The child of :func:`_taken_elsewhere`; it holds no database."""
    bucket, identity, scope = argv
    found = identity_taken(Path(bucket), identity, routes=scope == "routes")
    print("taken" if found else "free")


def _named_id(name: str) -> str | None:
    """The ID in a store name ``<timestamp>_<id>.sqlite``, if any.

    Timestamps never contain ``_``, so the ID is everything after the first.
    Hidden names are never sessions.
    """
    if name.startswith(".") or not name.endswith(STORE_SUFFIX):
        return None
    return name[: -len(STORE_SUFFIX)].partition("_")[2] or None


def new_store_path(bucket: Path, session_id: str, timestamp: str | None = None) -> Path:
    """The file a born-durable session gets: ``<timestamp>_<id>.sqlite``."""
    stamp = timestamp or datetime.now(UTC).isoformat()
    file_ts = stamp.replace(":", "-").replace(".", "-")
    return bucket / f"{file_ts}_{validate_session_id(session_id)}{STORE_SUFFIX}"


def create_session_store(
    bucket: Path,
    session_id: str,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    path: Path | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    request_template: AgentProviderRequestSnapshot | None = None,
    system_prompt: str = "",
    tool_stops: bool = False,
    initialize: Callable[[SyncTx], None] = lambda _tx: None,
    agent: AgentSource | None = None,
) -> Path:
    """Create one born-durable store with zero inputs and publish it.

    Synchronous; call it off the event loop. The store is built and closed
    under a private name in the bucket, its header binding the final name
    (``path``, a selection's chosen ``<timestamp>_<id>.sqlite``, or a new
    one) and ``session_id``. Under the bucket's exclusive directory claim,
    which native tree creation takes too, and the identity's writer fence,
    which activation takes, the identity is checked against both kinds and
    the routes and the store is renamed to its final name without replacing
    any name; the directory chain is then synced. A crash or refusal before
    the rename leaves no store under the final name (only a private
    leftover). Once the rename succeeded the store is published: a crash or
    a failed directory sync after it can leave (or raise with) the complete
    store under its final name, which resolving ``session_id`` again
    finds.
    Open it with ``open_durable_product_session(...,
    expected_binding=(session_id, None))``.
    Raises :class:`SessionIdentityTaken` when the identity is in use.
    ``system_prompt`` seeds a request template built here (without
    ``request_template``); ``tool_stops`` stores the ordinary loop's tool
    stops (DE44i), as the ordinary entry points do; ``initialize`` writes
    more of the creation transaction after them (a child's branch, name
    and inherited stops, DE44a2); ``agent`` adds the ordinary route's
    extension and MCP tools to the bound catalog (DE44l).
    """
    from pipy_harness.durable_product_store import create_bound_store

    from .durable.ownership import SIDECARS
    from .durable.tool_stops import write_ordinary

    def extra(tx: SyncTx) -> None:
        if tool_stops:
            write_ordinary(tx)
        initialize(tx)

    validate_session_id(session_id)
    final = path if path is not None else new_store_path(bucket, session_id)
    if final.parent != bucket or _named_id(final.name) != session_id:
        raise ValueError("store name does not match the session id")
    # Every new directory entry on the way is synced in its parent.
    _make_durable_directory(bucket, 0o700)
    _require_free(final)
    private = Path(tempfile.mkdtemp(prefix=_NEW_PREFIX, dir=bucket))
    try:
        private.chmod(0o700)
        staged = private / "new.sqlite"
        create_bound_store(
            staged,
            final,
            workspace=workspace,
            profile=profile,
            request_template=request_template,
            tools=tools,
            session_id=session_id,
            system_prompt=system_prompt,
            extra=extra,
            agent=agent,
        )
        if any(os.path.lexists(f"{staged}{suffix}") for suffix in SIDECARS):
            raise OSError("new store did not close cleanly")
        with claim_directory(bucket, exclusive=True), ExitStack() as fenced:
            # As native tree creation: the identity's writer fence first, so
            # no activation can publish a route for it until this store is
            # published (a route already there refuses).
            try:
                fenced.enter_context(claim_identity(session_id))
            except SessionMigrated:
                raise SessionIdentityTaken(
                    f"a migrated session already uses id {session_id!r}"
                ) from None
            if identity_taken(bucket, session_id):
                raise SessionIdentityTaken(
                    f"a session already exists with id {session_id!r}"
                )
            _require_free(final)
            try:
                rename_no_replace(staged, final)
            except FileExistsError:
                raise SessionIdentityTaken(
                    "a session file already exists with that name"
                ) from None
        # The bucket, the sessions root and its parent: a creator may have
        # died after making one of them and before syncing its parent, so
        # every creation repeats those syncs (as route publication does).
        for directory in (bucket, bucket.parent, bucket.parent.parent):
            _sync_directory(directory)
    finally:
        shutil.rmtree(private, ignore_errors=True)
    return final


def _require_free(final: Path) -> None:
    """Refuse a final name a product open would not accept as this store.

    As product creation checks it: no database, journal, WAL, lock or guard
    file under that name, and no DE41 route that reserves the path.
    """
    from .durable.ownership import (
        GUARD_SUFFIX,
        LOCK_SUFFIX,
        StoragePathError,
        _precheck,
        _resolve,
        admit_request,
    )

    taken = SessionIdentityTaken("a session file already exists with that name")
    if any(os.path.lexists(f"{final}{s}") for s in (LOCK_SUFFIX, GUARD_SUFFIX)):
        raise taken
    try:
        _precheck(_resolve(admit_request(str(final), "create")), "create")
    except (StoragePathError, OSError):
        raise taken from None
    if route_reserves(final):
        raise taken


def route_reserves(path: Path) -> bool:
    """Whether a DE41 route of either kind selects the file ``path`` names
    (a reversed route's tree too): no new session may be created there.
    Routes that cannot be read reserve every path (fail closed)."""
    from .session_routes import routes_reserving

    try:
        return bool(routes_reserving(path))
    except RouteRecoveryRequired:
        return True
    except WriterFenceUnavailable:
        # Without a writer lock directory no path can be route-reserved.
        return False


def _sync_directory(directory: Path) -> None:
    from .durable.ownership import _sync_directory as full_sync

    fd = os.open(directory, os.O_DIRECTORY)
    try:
        full_sync(fd)
    finally:
        os.close(fd)


def refuse_store_identity(
    directory: Path, session_id: str, path: Path | None = None
) -> None:
    """Refuse a new native tree whose ID a session in ``directory`` uses,
    or whose ``path`` a DE41 route selects.

    Called by native tree creation under its exclusive directory claim, with
    the identity rule discovery uses, so two creators of one ID (either
    kind) cannot both publish. The ID's own route is checked by the native
    writer fence itself.
    """
    if identity_taken(directory, session_id, routes=False):
        raise SessionIdentityTaken(f"a session already exists with id {session_id!r}")
    if path is not None and route_reserves(path):
        raise SessionIdentityTaken(
            f"a migration route selects {str(path)!r}; create the session elsewhere"
        )


__all__ = [
    "RECOVERY",
    "STORE_SUFFIX",
    "UNRANKED",
    "BindingUnreadable",
    "DiscoveryBusy",
    "SessionCandidate",
    "SessionFileUnreadable",
    "SessionIdentityTaken",
    "StoreBinding",
    "create_session_store",
    "discover_all_sessions",
    "discover_sessions",
    "exact_binding",
    "follow_route",
    "identity_taken",
    "is_store_head",
    "new_store_path",
    "read_head",
    "read_tree",
    "refuse_store_identity",
]
