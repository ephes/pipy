"""The private activity marker that ranks a durable session by its use (DE44a).

SQLite recency never comes from database or WAL file times: checkpoints and
passive opens can move them or leave them unchanged. One owner-only marker
per store records the store identity, the DE41 route generation it was
written under (``None`` for a born-durable store), the store's canonical
path and a wall-clock time. It lives in the per-user writer lock directory
beside the route records (``<lock root>/activity/<sha256 of the path>.json``),
so it can never collide with a session or user file and every pipy process
of the user finds it.

Exactly three holders write it, each while holding the store's exclusive
writer lease or the activation fence: activation after it publishes the
route, the product writer after product validation at acquisition (before
its first admission), and the product writer at close (before the lease is
released). A write is staged privately, synced, renamed over the old marker
and the directory synced (:data:`FILE_OPS` is the seam tests replace). A
failure before the rename leaves the previous marker in force; a failure of
the directory sync leaves the new one visible. Discovery, preview, the
viewer and ``pipy durable inspect`` only read it. The marker is never a
session candidate and confers no write authority.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import math
import os
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .session_writer_fence import WriterFenceUnavailable, writer_lock_root

MARKER_VERSION = 1
_MAX_BYTES = 8192
_STAGE_PREFIX = ".activity-"

logger = logging.getLogger(__name__)


class FileOps(Protocol):
    """The four steps of a marker replacement, in this order."""

    def write(self, fd: int, data: bytes) -> None: ...

    def sync_file(self, fd: int) -> None: ...

    def rename(self, staged: Path, target: Path) -> None: ...

    def sync_directory(self, directory: Path) -> None: ...


def _full_sync(fd: int) -> None:
    from .durable.ownership import _sync_directory

    # On macOS only F_FULLFSYNC reaches stable storage, for files too.
    _sync_directory(fd)


def _sync_path(directory: Path) -> None:
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        _full_sync(fd)
    finally:
        os.close(fd)


class _RealFileOps:
    def write(self, fd: int, data: bytes) -> None:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]

    def sync_file(self, fd: int) -> None:
        _full_sync(fd)

    def rename(self, staged: Path, target: Path) -> None:
        os.replace(staged, target)

    def sync_directory(self, directory: Path) -> None:
        _sync_path(directory)


FILE_OPS: FileOps = _RealFileOps()


@dataclass(frozen=True, slots=True)
class ActivityMarker:
    """One recorded use of a durable session identity at one store path."""

    identity: str
    generation: int | None
    path: str
    time: float


def canonical_store(database: Path) -> Path:
    """The spelling a product header binds: resolved directory, same name."""
    expanded = database.expanduser().absolute()
    return expanded.parent.resolve() / expanded.name


def activity_directory() -> Path:
    return writer_lock_root() / "activity"


def marker_path(database: Path) -> Path:
    """The marker file of the store at ``database`` (any spelling of it)."""
    key = str(canonical_store(database)).encode("utf-8", "surrogatepass")
    return activity_directory() / f"{hashlib.sha256(key).hexdigest()}.json"


def _ensure_directory() -> Path:
    """Create the activity directory durably; repair owner access."""
    from .session_writer_fence import _open_lock_root

    root = writer_lock_root()
    os.close(_open_lock_root(root))
    directory = root / "activity"
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    # The entries must survive a power loss before a marker in them; a
    # creator may have died before its syncs, so every write repeats them,
    # as route publication does (the lock root and the root's parent).
    _sync_path(root)
    _sync_path(root.parent)
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(errno.ENOTDIR, "activity directory is not valid")
    if stat.S_IMODE(info.st_mode) != 0o700:
        os.chmod(directory, 0o700)
    return directory


def record_activity(
    database: Path, identity: str, generation: int | None, *, now: float | None = None
) -> ActivityMarker:
    """Replace the marker of ``database``; the caller holds its lease or fence.

    Raises ``OSError`` when a step fails, or ``WriterFenceUnavailable``
    without a lock directory. The staged file is removed after a failure
    before the rename, so the previous marker stays in force.
    """
    store = str(canonical_store(database))
    marker = ActivityMarker(
        identity, generation, store, time.time() if now is None else now
    )
    body = json.dumps(
        {
            "version": MARKER_VERSION,
            "identity": identity,
            "generation": generation,
            "path": store,
            "time": marker.time,
        },
        sort_keys=True,
    ).encode()
    ops = FILE_OPS
    directory = _ensure_directory()
    target = marker_path(database)
    fd, name = tempfile.mkstemp(dir=directory, prefix=_STAGE_PREFIX, suffix=".tmp")
    staged = Path(name)
    renamed = False
    try:
        try:
            # Owner read/write whatever the umask.
            os.fchmod(fd, 0o600)
            ops.write(fd, body)
            ops.sync_file(fd)
        finally:
            os.close(fd)
        ops.rename(staged, target)
        renamed = True
        ops.sync_directory(directory)
    finally:
        if not renamed:
            staged.unlink(missing_ok=True)
    return marker


def read_activity(database: Path) -> ActivityMarker | None:
    """The marker of ``database``, or ``None`` when absent or not valid.

    Never writes or repairs anything, never blocks on a FIFO and never
    follows a symbolic link; a marker that is not an owner-only regular
    file of this user, or that names another store path, is ignored.
    """
    try:
        target = marker_path(database)
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (OSError, WriterFenceUnavailable):
        return None
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > _MAX_BYTES
        ):
            return None
        raw = os.read(fd, _MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    marker = _decode(raw)
    if marker is None or marker.path != str(canonical_store(database)):
        return None
    return marker


def _decode(raw: bytes) -> ActivityMarker | None:
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if type(body) is not dict or set(body) != {
        "version",
        "identity",
        "generation",
        "path",
        "time",
    }:
        return None
    identity, generation, when = body["identity"], body["generation"], body["time"]
    if (
        body["version"] != MARKER_VERSION
        or type(identity) is not str
        or not identity
        or type(body["path"]) is not str
        or (generation is not None and (type(generation) is not int or generation < 1))
        or type(when) not in (int, float)
    ):
        return None
    try:
        moment = float(when)
    except OverflowError:
        return None
    if not math.isfinite(moment):
        return None
    return ActivityMarker(identity, generation, body["path"], moment)


def activity_time(
    database: Path, identity: str, generation: int | None
) -> float | None:
    """The marker's time if it was written for this identity and generation."""
    marker = read_activity(database)
    if marker is None or (marker.identity, marker.generation) != (identity, generation):
        return None
    return marker.time


def record_or_report(database: Path, identity: str, generation: int | None) -> None:
    """Record a marker; a failure is a content-free diagnostic, not an error.

    Used at close, where the caller still performs its cleanup and lease
    release, and after activation, which already published its route.
    """
    try:
        record_activity(database, identity, generation)
    except (OSError, WriterFenceUnavailable) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else None
        logger.warning(
            "durable session activity marker was not recorded: %s",
            reason or type(exc).__name__,
        )


__all__ = [
    "FILE_OPS",
    "MARKER_VERSION",
    "ActivityMarker",
    "FileOps",
    "activity_directory",
    "activity_time",
    "canonical_store",
    "marker_path",
    "read_activity",
    "record_activity",
    "record_or_report",
]
