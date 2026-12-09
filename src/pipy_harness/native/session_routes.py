"""One routing record per native session identity (DE41 activation).

The record names the single writable store of a logical session: the native
JSONL tree or one durable SQLite store. It lives beside the writer lock files,
so every pipy process of the user finds it whatever its ``HOME`` or session
directory. A missing record means the legacy tree is the writer. The record is
only replaced, never deleted, by a holder of the exclusive identity fence:
written privately, synced, renamed over the old record and its directory
synced. Publishing it is the activation cut.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .session_writer_fence import WriterFenceUnavailable

ROUTE_VERSION = 1
Store = Literal["jsonl", "sqlite"]


class RouteRecoveryRequired(WriterFenceUnavailable):
    """The routing record is unreadable or inconsistent; writes are refused."""


class SessionMigrated(WriterFenceUnavailable):
    """The native tree is no longer the writer of its session.

    A ``WriterFenceUnavailable``, so every command that reports a fence
    refusal reports this one too.
    """


@dataclass(frozen=True, slots=True)
class Route:
    """The selected writer of one session and the source it was copied from."""

    identity: str
    generation: int
    store: Store
    path: str
    source: str
    sha256: str
    # The selected SQLite store's next commit sequence when it was selected;
    # reverse migration requires it unchanged (no commit since).
    seq: int | None = None

    def to_json(self) -> dict[str, object]:
        seq = {} if self.seq is None else {"seq": self.seq}
        return {
            **seq,
            "version": ROUTE_VERSION,
            "identity": self.identity,
            "generation": self.generation,
            "store": self.store,
            "path": self.path,
            "source": self.source,
            "sha256": self.sha256,
        }


def route_directory() -> Path:
    from .session_writer_fence import writer_lock_root

    return writer_lock_root() / "routes"


def _route_path(identity: str) -> Path:
    name = hashlib.sha256(identity.encode("utf-8", "surrogatepass")).hexdigest()
    return route_directory() / f"{name}.json"


def _usable_path(value: str) -> bool:
    """A path a file system call accepts: not empty, no NUL, encodable."""
    if not value or "\0" in value:
        return False
    try:
        os.fsencode(value)
    except UnicodeError:
        return False
    return True


def _decode(identity: str, raw: bytes) -> Route:
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        # A deeply nested record is damaged too, not a crash.
        raise RouteRecoveryRequired("native session route is unreadable") from exc
    if (
        type(body) is not dict
        or set(body) - {"seq"}
        != {"version", "identity", "generation", "store", "path", "source", "sha256"}
        or ("seq" in body and (type(body["seq"]) is not int or body["seq"] < 1))
        or body["version"] != ROUTE_VERSION
        or body["identity"] != identity
        or type(body["generation"]) is not int
        or body["generation"] < 1
        or body["store"] not in ("jsonl", "sqlite")
        or any(type(body[k]) is not str for k in ("path", "source", "sha256"))
        # A path no file system call accepts names no file.
        or any(not _usable_path(body[k]) for k in ("path", "source"))
    ):
        raise RouteRecoveryRequired("native session route is not valid")
    return Route(
        identity,
        body["generation"],
        body["store"],
        body["path"],
        body["source"],
        body["sha256"],
        body.get("seq"),
    )


def read_route(
    identity: str, *, settle: bool = False, repair: bool = True
) -> Route | None:
    """Return the published route of ``identity``; ``None`` if there is none.

    A damaged or foreign record raises ``RouteRecoveryRequired``: the caller
    must refuse writes rather than fall back to the legacy tree. ``settle``
    first makes a visible record durable (its directory chain is synced), so
    nothing acts on a rename that a power loss could still undo. Passive
    readers (DE44a discovery) pass ``repair=False``: an unreadable routes
    directory is then refused instead of being given owner access again.
    """
    path = _route_path(identity)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        # Non-blocking, so a FIFO planted at the name cannot hang admission.
        try:
            fd = os.open(path, flags)
        except PermissionError:
            if not repair:
                raise
            # A publisher killed between mkdir and chmod under a restrictive
            # umask leaves the directory unreadable; restore owner access
            # (or find it restored by another process) and retry once.
            _repair_directory(path.parent)
            fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RouteRecoveryRequired("native session route cannot be read") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise RouteRecoveryRequired("native session route is not valid")
        with os.fdopen(os.dup(fd), "rb") as reader:
            raw = reader.read()
    except OSError as exc:
        raise RouteRecoveryRequired("native session route cannot be read") from exc
    finally:
        os.close(fd)
    route = _decode(identity, raw)
    if settle:
        try:
            _sync_chain(path.parent)
        except OSError as exc:
            raise RouteRecoveryRequired(
                "native session route cannot be synced"
            ) from exc
    return route


def route_time(identity: str) -> float | None:
    """The modification time of the published route record, if any.

    Only activation and reverse replace the record, so this is the time of
    the last selection change (DE44a ranking). Never writes.
    """
    try:
        info = os.lstat(_route_path(identity))
    except OSError:
        return None
    return info.st_mtime if stat.S_ISREG(info.st_mode) else None


def same_file(path: Path, selected: str) -> bool:
    """Whether ``path`` names the selected file (any spelling of it)."""
    if str(path) == selected:
        return True
    try:
        return os.path.samestat(os.stat(path), os.stat(selected))
    except OSError:
        return False


def routes_selecting(path: Path) -> list[Route]:
    """Every durable route whose selected store is ``path`` (by name)."""
    return [
        route
        for route in _all_routes()
        if route.store == "sqlite" and _same_name(path, route.path)
    ]


def routes_reserving(path: Path) -> list[Route]:
    """Every route, of either kind, whose selected file is ``path`` (by
    name): no other session may be created there (DE44a)."""
    return [route for route in _all_routes() if _same_name(path, route.path)]


def _all_routes() -> list[Route]:
    """Every route; a damaged record or a routes directory that cannot be
    listed raises ``RouteRecoveryRequired``."""
    found = []
    directory = route_directory()
    try:
        names = _list_routes(directory)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise RouteRecoveryRequired("native session routes cannot be listed") from exc
    for name in names:
        if name.startswith(".") or not name.endswith(".json"):
            continue
        try:
            body = json.loads(_read_record(directory / name))
            identity = body["identity"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            raise RouteRecoveryRequired("native session route is not valid") from exc
        if type(identity) is not str or _route_path(identity).name != name:
            raise RouteRecoveryRequired("native session route is not valid")
        route = read_route(identity)
        if route is not None:
            found.append(route)
    return found


def _list_routes(directory: Path) -> list[str]:
    """List the records after restoring owner access to ``routes/``.

    As in ``read_route``: a publisher killed between mkdir and chmod must not
    block ordinary durable create and open, including a mode that lists
    names but cannot open them. One retry covers a directory created or
    repaired by another process meanwhile.
    """
    try:
        _repair_directory(directory)
        return sorted(os.listdir(directory))
    except PermissionError:
        _repair_directory(directory)
        return sorted(os.listdir(directory))


def _folded(name: str) -> str:
    """A name as a case- and normalization-insensitive volume compares it."""
    return unicodedata.normalize("NFD", name).casefold()


def _same_name(path: Path, selected: str) -> bool:
    """Same file, or the same name ignoring case in the same directory.

    The selected store may be missing; on a case- or normalization-
    insensitive volume another spelling would reach its name, so those
    variants are reserved too.
    """
    if same_file(path, selected):
        return True
    try:
        os.stat(selected)
    except OSError:
        pass
    else:
        # The selected file exists and is another file: no name fallback.
        return False
    other = Path(selected)
    if _folded(path.name) != _folded(other.name):
        return False
    try:
        return os.path.samestat(os.stat(path.parent), os.stat(other.parent))
    except OSError:
        return str(path.parent) == str(other.parent)


def _read_record(path: Path) -> bytes:
    """Read a record without blocking on a FIFO; only regular files count."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("not a regular route record")
        with os.fdopen(os.dup(fd), "rb") as reader:
            return reader.read()
    finally:
        os.close(fd)


def _repair_directory(directory: Path) -> bool:
    try:
        info = os.lstat(directory)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) == 0o700
        ):
            return False
        os.chmod(directory, 0o700)
    except OSError:
        return False
    return True


def admit_legacy_writer(identity: str, path: Path | None) -> None:
    """Admit a native writer only for the tree the session's route selects.

    Without a record the native tree is the writer. Once a record exists,
    only a writer opening exactly the selected tree is admitted; creating,
    importing or replacing a tree with that ID is refused.
    """
    route = read_route(identity, settle=True)
    if route is None:
        return
    if route.store != "jsonl":
        raise SessionMigrated(
            "native session was migrated to a durable store and is read-only"
        )
    if path is None or not same_file(path, route.path):
        raise SessionMigrated("native session route selects another tree")


def _sync_file(fd: int) -> None:
    # On macOS only F_FULLFSYNC reaches stable storage.
    from .durable.ownership import _sync_directory as full_sync

    full_sync(fd)


def _sync_path(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY)
    try:
        _sync_file(fd)
    finally:
        os.close(fd)


def _sync_directory(directory: Path) -> None:
    _sync_path(directory)


def _sync_chain(directory: Path) -> None:
    """Sync ``routes/``, the lock root and the lock root's parent.

    All three entries must reach stable storage; the writer fence synced
    every further ancestor it created.
    """
    _sync_path(directory)
    _sync_path(directory.parent)
    # A process can die after creating the lock root and before syncing
    # its parent; every publication repeats that sync.
    _sync_path(directory.parent.parent)


def _replace(staged: Path, target: Path) -> None:
    os.replace(staged, target)


def publish_route(route: Route) -> None:
    """Atomically replace the session's route; the caller holds the fence.

    The new record is complete and synced before the rename, and the
    directory is synced after it, so a crash or power loss leaves the whole
    old or the whole new record.
    """
    directory = route_directory()
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    else:
        _sync_path(directory.parent)
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise RouteRecoveryRequired("native session route directory is not valid")
    # The umask applies to mkdir, and a process can die before this repair;
    # every publication (and every reader) restores owner access.
    _repair_directory(directory)
    # Every directory entry on the way must survive a power loss before the
    # record is acknowledged, including a lock root created just now.
    _sync_chain(directory)
    target = _route_path(route.identity)
    fd, name = tempfile.mkstemp(dir=directory, prefix=".route-", suffix=".tmp")
    staged = Path(name)
    try:
        # Owner read/write whatever the umask, or readers could not open it.
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as writer:
            writer.write(json.dumps(route.to_json(), sort_keys=True).encode())
            writer.flush()
            _sync_file(writer.fileno())
        _replace(staged, target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    _sync_directory(directory)
