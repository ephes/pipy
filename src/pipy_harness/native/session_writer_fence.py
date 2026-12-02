"""Cooperative POSIX fences for native JSONL writers (DE41 preparation).

A tree holds a shared logical-ID lease from admission until it can no longer
append. The exclusive claim is the future migration interlock. Separate short
directory claims serialize pathname replacement/deletion against publication
of a new tree. A shared claim also reads the session's routing record and is
refused once the record selects a durable store (``session_routes``).
A new tree's file is published here, with its header already written
where hard links or a no-replace rename are available.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import pwd
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from itertools import chain
from pathlib import Path
from typing import BinaryIO, TextIO


class LegacyWriterBusy(ValueError):
    """Another process holds the conflicting native-session lease."""


class WriterFenceUnavailable(ValueError):
    """The per-user writer lock directory cannot be used on this host."""


LOCK_DIR_ENV = "PIPY_NATIVE_WRITER_LOCK_DIR"
_CLAIM_ATTEMPTS = 8

# A no-replace rename reports a platform or filesystem without it like this.
_NO_EXCLUSIVE_RENAME = frozenset(
    {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS}
)


def writer_lock_root() -> Path:
    """Return the one lock directory all pipy processes of this user share.

    The account home comes from the password database, so processes with a
    different ``HOME``, ``TMPDIR`` or ``XDG_STATE_HOME`` still meet the same
    fence, and age-based temporary-directory cleaners never see the files.
    ``PIPY_NATIVE_WRITER_LOCK_DIR`` replaces it for tests, sandboxes and users
    without an account home; every pipy process of the user must then see the
    same value.
    """

    override = os.environ.get(LOCK_DIR_ENV)
    if override:
        if not os.path.isabs(override):
            # A relative value would resolve per working directory.
            raise WriterFenceUnavailable(f"{LOCK_DIR_ENV} must be an absolute path")
        return Path(override)
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        home = ""
    if not home:
        # HOME is per process; falling back to it could split the lease.
        raise WriterFenceUnavailable(
            "native writer lock directory is unavailable: this user has no "
            f"account home; set {LOCK_DIR_ENV} for every pipy process"
        )
    return Path(home) / ".local" / "state" / "pipy" / "native-writer-locks"


def _unavailable(root: Path, reason: str) -> WriterFenceUnavailable:
    return WriterFenceUnavailable(
        f"native writer lock directory {root} is unavailable: {reason}; "
        f"fix it or set {LOCK_DIR_ENV} for every pipy process"
    )


def _make_durable_directory(path: Path, mode: int) -> bool:
    """Create ``path`` (and missing parents), syncing each new entry's parent.

    A routing record (DE41) below a directory created here must not lose
    that directory on power loss, so a new entry whose parent cannot be
    synced fails. Returns whether ``path`` itself was created.
    """
    if path.is_dir():
        return False
    if path.parent != path:
        _make_durable_directory(path.parent, 0o777)
    try:
        path.mkdir(mode=mode)
    except FileExistsError:
        return False
    if mode == 0o700:
        # The umask applies to mkdir; a restrictive one must not leave a
        # directory that this and later processes cannot open.
        os.chmod(path, 0o700)
    parent = os.open(path.parent, os.O_DIRECTORY)
    try:
        from .durable.ownership import _sync_directory

        _sync_directory(parent)
    finally:
        os.close(parent)
    return True


def _open_lock_root(root: Path) -> int:
    try:
        _make_durable_directory(root, 0o700)
        directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise _unavailable(root, exc.strerror or type(exc).__name__) from exc
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid():
            raise _unavailable(root, "owned by another user")
        if stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(directory, 0o700)
    except OSError as exc:
        os.close(directory)
        raise _unavailable(root, exc.strerror or type(exc).__name__) from exc
    except BaseException:
        os.close(directory)
        raise
    return directory


def claim_identity(
    session_id: str, *, exclusive: bool = False, tree: Path | None = None
) -> BinaryIO:
    # One host/user namespace, including processes with independent HOME,
    # session directories or temporary-directory overrides. Lock files have
    # no payload and must never be renamed or unlinked while in use.
    root = writer_lock_root()
    name = hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()
    operation = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
    directory = _open_lock_root(root)
    try:
        for _attempt in range(_CLAIM_ATTEMPTS):
            handle = _lock_named_file(root, directory, name, operation)
            if handle is not None:
                break
        else:
            raise _unavailable(root, "lock files keep disappearing")
    finally:
        os.close(directory)
    if not exclusive:
        # A migrator publishes the route under the exclusive claim, so a
        # shared holder admitted here stays the writer until it releases
        # the claim (DE41). ``tree`` is the resolved file a writer opens;
        # once a route exists, only the selected tree is admitted.
        from .session_routes import admit_legacy_writer

        try:
            admit_legacy_writer(session_id, tree)
        except BaseException:
            handle.close()
            raise
    return handle


def _lock_named_file(
    root: Path, directory: int, name: str, operation: int
) -> BinaryIO | None:
    """Lock the file currently named ``name``; ``None`` asks for a retry."""
    try:
        fd = os.open(
            name,
            os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=directory,
        )
    except OSError as exc:
        raise _unavailable(root, exc.strerror or type(exc).__name__) from exc
    handle = os.fdopen(fd, "rb")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise _unavailable(root, "lock entry is not a regular file")
        if stat.S_IMODE(info.st_mode) != 0o600 and info.st_uid == os.getuid():
            # A restrictive umask must not leave a lock later opens cannot read.
            os.fchmod(fd, 0o600)
        fcntl.flock(fd, operation)
        # A lock on an unlinked or replaced inode would not meet the next
        # claimant, so the name must still denote the locked file.
        try:
            current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            current = None
    except BlockingIOError as exc:
        handle.close()
        raise LegacyWriterBusy("native session writer fence is held") from exc
    except OSError as exc:
        handle.close()
        raise _unavailable(root, exc.strerror or type(exc).__name__) from exc
    except BaseException:
        handle.close()
        raise
    if current is None or not os.path.samestat(current, os.fstat(fd)):
        handle.close()
        return None
    return handle


@contextmanager
def claim_directory(directory: Path, *, exclusive: bool = False) -> Iterator[None]:
    # The directory inode is common to all path spellings. Shared holders
    # append; creating, importing, replacing or deleting a name is exclusive.
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def rename_no_replace(source: Path, target: Path) -> None:
    """Rename without ever replacing an existing name, or raise ``OSError``.

    Without hard links, only the kernel's no-replace rename publishes a
    completed file atomically against every creator, including processes
    outside the directory claim, and without a visible empty placeholder.
    An existing target raises ``FileExistsError``; a platform or filesystem
    without the operation raises ``ENOTSUP``, ``EINVAL`` or ``ENOSYS``.
    """

    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename_excl = 0x00000004
        result = libc.renamex_np(old, new, ctypes.c_uint(rename_excl))
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        at_fdcwd, rename_noreplace = -100, 1
        result = libc.renameat2(
            at_fdcwd, old, at_fdcwd, new, ctypes.c_uint(rename_noreplace)
        )
    else:
        raise OSError(errno.ENOTSUP, "no exclusive rename on this platform")
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def publish_new_file(path: Path, encode: Callable[[], str]) -> TextIO:
    """Create ``path`` holding ``encode()`` and return the held writer handle.

    The caller holds the exclusive directory claim. The handle is the
    published inode and already carries the backing-file mark.
    """
    handle = _publish_staged(path, encode)
    if handle is None:
        handle = _create_in_place(path, encode)
    return handle


def _publish_staged(path: Path, encode: Callable[[], str]) -> TextIO | None:
    """Lock and write the header privately, then give it the final name.

    The final name only ever appears complete and is never removed here:
    a failure leaves at most the private staging name to clean up. The
    held descriptor is the published inode. ``None`` means the filesystem
    supports neither hard links nor a no-replace rename.
    """

    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".pipy-session-", suffix=".tmp")
    staged = Path(name)
    renamed = False
    try:
        handle = os.fdopen(fd, "w+", encoding="utf-8")
    except BaseException:
        with suppress(OSError):
            os.close(fd)
        staged.unlink(missing_ok=True)
        raise
    try:
        hold_backing_file(fd)
        handle.write(encode())
        handle.flush()
        try:
            os.link(staged, path)
        except FileExistsError:
            raise
        except OSError:
            # Some mounts (FUSE, SMB, exFAT) refuse hard links.
            try:
                rename_no_replace(staged, path)
            except OSError as exc:
                if exc.errno not in _NO_EXCLUSIVE_RENAME:
                    raise
                handle.close()
                return None
            renamed = True
        return handle
    except BaseException:
        handle.close()
        raise
    finally:
        if not renamed:
            with suppress(OSError):
                staged.unlink()


def _create_in_place(path: Path, encode: Callable[[], str]) -> TextIO:
    # Fallback without hard links or a no-replace rename: the name exists
    # while the header is written, and cleanup must check it first.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    handle = os.fdopen(fd, "w+", encoding="utf-8")
    try:
        hold_backing_file(fd)
        handle.write(encode())
        handle.flush()
    except BaseException:
        # Remove only the file this call created, never a replacement.
        # pipy writers rename only under the directory claim held here;
        # a foreign rename between the stat and the unlink is accepted
        # as a residual risk on such filesystems.
        with suppress(OSError):
            if os.path.samestat(os.stat(path), os.fstat(fd)):
                path.unlink()
        handle.close()
        raise
    return handle


def stored_identity(handle: TextIO) -> str | None:
    """Find the header the permissive native loader would select."""
    for line in chain.from_iterable(chunk.splitlines() for chunk in handle):
        try:
            body = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(body, dict)
            and body.get("type") == "session"
            and isinstance(body.get("id"), str)
        ):
            return str(body["id"])
    return None


def hold_backing_file(fd: int) -> None:
    """Mark this exact file as open in a writer until ``fd`` is closed.

    The identity lease cannot tell copies apart: an export or import keeps the
    session ID. Deletion and replacement therefore also probe the file itself.
    """
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise LegacyWriterBusy("native session file is being replaced") from exc
    except OSError as exc:
        # Fail closed: an unmarked writer could be deleted under its feet.
        raise WriterFenceUnavailable(
            "native session file cannot be locked: "
            f"{exc.strerror or type(exc).__name__}"
        ) from exc


@contextmanager
def _no_open_writer(path: Path) -> Iterator[None]:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LegacyWriterBusy("native session file is open in a writer") from exc
        except OSError as exc:
            # Fail closed: without the probe a live writer cannot be ruled out.
            raise WriterFenceUnavailable(
                "cannot lock the native session file to check for writers: "
                f"{exc.strerror or type(exc).__name__}"
            ) from exc
        yield
    finally:
        os.close(fd)


@contextmanager
def guard_replacement(
    path: Path,
    expected_id: str | None = None,
    *,
    published_id: str | None = None,
    deletion: bool = False,
) -> Iterator[None]:
    """Admit deleting or replacing the file currently at ``path``.

    It is refused while any writer, in this or another process, has that
    exact file open, and while an exclusive DE41 claimant holds the identity
    stored there or the ``published_id`` a replacement brings. Only a
    ``deletion`` may remove the tree a DE41 route selects; a replacement
    (any export format) never overwrites it.
    """
    with claim_directory(path.parent, exclusive=True), ExitStack() as claims:
        session_id = None
        if path.is_file():
            claims.enter_context(_no_open_writer(path))
            with path.open("rb") as probe:
                if probe.read(16) == b"SQLite format 3\x00":
                    # A durable store, possibly the one a route selects
                    # (DE41), is never a native session to replace.
                    raise LegacyWriterBusy("a durable store cannot be replaced")
            with path.open(encoding="utf-8", errors="replace") as reader:
                session_id = stored_identity(reader)
        if expected_id is not None and session_id != expected_id:
            raise ValueError("selected native session was replaced")
        tree = path if deletion else None
        for identity in dict.fromkeys((session_id, published_id)):
            if identity is not None:
                claims.enter_context(_claim_for_replacement(identity, path, tree))
        yield


def _claim_for_replacement(identity: str, path: Path, tree: Path | None) -> BinaryIO:
    from .session_routes import SessionMigrated, read_route, same_file

    try:
        return claim_identity(identity, tree=tree)
    except SessionMigrated as exc:
        route = read_route(identity)
        if (
            tree is None
            and route is not None
            and route.store == "jsonl"
            and same_file(path, route.path)
        ):
            # The route selects this very file; only deleting it is allowed.
            raise SessionMigrated(
                "native session route selects this tree; it can be deleted "
                "but not replaced"
            ) from exc
        raise
