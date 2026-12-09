"""Watches of the local environment by polling (DE32b5).

Pi ``env/node-watch.ts`` (``NodeFileWatcher``) in its ``polling`` mode:
Python has no native watcher without a dependency, so the local
environment always compares snapshots. A snapshot records every existing
ancestor of each target by identity only, the target itself (following a
symbolic link, so a watched link reports changes to the file it points
to) and the entries below a target directory (all levels for a recursive
target, without following links, skipping excluded names). Files are
compared by kind, identity, size and modification time, and recently
modified small files by the hash of their content, because a second write
within the timestamp granularity can keep size and time. A file that ages
out of that window with unchanged metadata is hashed once more and
compared, so it is not reported again (Pi reports it once more) and an
edit that kept its metadata is still seen.

* :meth:`PollingWatcher.open` takes the first snapshot before it returns,
  so a host that watches before it loads cannot miss a change made during
  the load (coverage is established on return).
* A poll thread rescans every ``poll_interval_ms`` and calls ``on_change``
  with the changed paths, sorted as JavaScript sorts strings. A changed
  ancestor reports the targets below it.
* A tree past ``max_directories`` is ``invalid``: refused by ``open``, or
  ``failed`` once it grows past the limit; a watched directory that cannot
  be read for lack of permission is ``permission_denied`` likewise.
* A scan that cannot complete for another reason (out of descriptors, an
  I/O error) keeps the last complete snapshot and reports ``overflow`` once;
  the next complete scan reports differences against that snapshot.
* :meth:`PollingWatcher.stop` is idempotent; no ``on_change`` call starts
  after it returns. A raising ``on_change`` does not stop watching.
"""

from __future__ import annotations

import errno
import hashlib
import os
import posixpath
import stat
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from pipy_harness.native.durable.env.results import FileError
from pipy_harness.native.durable.env.types import (
    FailedChange,
    FileChange,
    OnChange,
    OverflowChange,
    PathsChange,
    WatchTarget,
)

DEFAULT_POLL_MS = 2000.0
DEFAULT_MAX_DIRECTORIES = 10_000
# Recently modified small files are also compared by content.
HASH_MAX_BYTES = 256 * 1024
HASH_RECENT_MS = 5000
_DENIED = (errno.EACCES, errno.EPERM)
# Failures of listing a directory below a target that skip it.
_SKIPPED = (errno.ENOENT, errno.EACCES, errno.EPERM, errno.ENOTDIR)

EntryKind = Literal["file", "directory", "symlink", "other"]


@dataclass(frozen=True, slots=True)
class LocalWatchOptions:
    """Pi ``NodeWatchOptions`` without ``mode`` (always ``polling``)."""

    poll_interval_ms: float = DEFAULT_POLL_MS
    max_directories: int = DEFAULT_MAX_DIRECTORIES


@dataclass(frozen=True, slots=True)
class _Target:
    path: str
    recursive: bool
    hidden: bool
    names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Entry:
    """What a snapshot remembers of one path."""

    kind: EntryKind
    dev: int
    ino: int
    size: int
    mtime_ns: int
    hash: str | None = None


class BudgetExceeded(Exception):
    """The watched tree has more directories than the watcher may cover."""


class _Stopped(Exception):
    pass


def _kind(mode: int) -> EntryKind:
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISLNK(mode):
        return "symlink"
    return "other"


def _entry(st: os.stat_result, digest: str | None = None) -> _Entry:
    kind = _kind(st.st_mode)
    if kind == "directory":
        # Directories are compared by identity; their entries say the rest.
        return _Entry(kind, st.st_dev, st.st_ino, 0, 0)
    return _Entry(kind, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, digest)


def _same(path: str, before: _Entry, after: _Entry) -> bool:
    """Pi ``sameEntry``, except for a file that aged out of the hash window
    with its metadata unchanged: its content is hashed once more and
    compared, so neither an unchanged file is reported again nor an edit
    that kept the metadata is missed."""

    if before.hash is None or after.hash is not None:
        return before == after
    if (before.kind, before.dev, before.ino, before.size, before.mtime_ns) != (
        after.kind,
        after.dev,
        after.ino,
        after.size,
        after.mtime_ns,
    ):
        return False
    return _digest(path) == before.hash


def _ancestors(path: str) -> list[str]:
    """Ancestors of ``path``, nearest first, up to the root."""

    result: list[str] = []
    current = posixpath.dirname(path)
    while True:
        result.append(current)
        parent = posixpath.dirname(current)
        if parent == current:
            return result
        current = parent


def _within(path: str, ancestor: str) -> bool:
    """Whether ``path`` is ``ancestor`` or below it."""

    prefix = ancestor if ancestor.endswith("/") else ancestor + "/"
    return path == ancestor or path.startswith(prefix)


def _js_order(path: str) -> bytes:
    # JavaScript compares strings by UTF-16 code units.
    return path.encode("utf-16-be", "surrogatepass")


def _excluded(target: _Target, name: str) -> bool:
    return (target.hidden and name.startswith(".")) or name in target.names


def _child(directory: str, name: str) -> str:
    return directory + name if directory.endswith("/") else f"{directory}/{name}"


def _denied(exc: OSError) -> bool:
    return exc.errno in _DENIED


def resolve_targets(
    targets: Sequence[WatchTarget], resolve: Callable[[str], str]
) -> tuple[_Target, ...]:
    return tuple(
        _Target(
            resolve(target.path),
            target.recursive is True,
            target.exclude is not None and target.exclude.hidden is True,
            frozenset(() if target.exclude is None else target.exclude.names),
        )
        for target in targets
    )


class PollingWatcher:
    """One watch of the local environment (Pi ``NodeFileWatcher``, polling)."""

    def __init__(
        self,
        targets: tuple[_Target, ...],
        on_change: OnChange,
        options: LocalWatchOptions,
    ) -> None:
        self._targets = targets
        self._on_change = on_change
        self._interval = options.poll_interval_ms / 1000
        self._max_directories = options.max_directories
        self._snapshot: dict[str, _Entry] = {}
        # Held while a call runs: stop waits for it, and a call checks
        # ``_stopped`` under it, so none starts after stop returns.
        self._deliver_lock = threading.RLock()
        self._stopped = False
        self._overflowed = False
        self._wake = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="pipy-env-watch", daemon=True
        )

    @classmethod
    def open(
        cls,
        targets: tuple[_Target, ...],
        on_change: OnChange,
        options: LocalWatchOptions,
    ) -> PollingWatcher:
        """Establish coverage: the snapshot later changes are compared with.
        Raises :class:`BudgetExceeded` or the ``OSError`` that refused it."""

        watcher = cls(targets, on_change, options)
        watcher._snapshot = watcher._scan()
        watcher._thread.start()
        return watcher

    @property
    def mode(self) -> Literal["polling"]:
        return "polling"

    def stop(self) -> None:
        self._wake.set()
        with self._deliver_lock:
            self._stopped = True
        # From the watcher's own callback there is nothing to wait for.
        if threading.current_thread() is not self._thread and self._thread.is_alive():
            self._thread.join()

    def _deliver(self, change: FileChange) -> None:
        with self._deliver_lock:
            if self._stopped:
                return
            try:
                self._on_change(change)
            except Exception:  # noqa: BLE001, S110 - a raising callback must not stop watching
                pass

    def _run(self) -> None:
        while not self._wake.wait(self._interval):
            self._flush()

    def _fail(self, error: FileError) -> None:
        self._deliver(FailedChange(error))
        self._wake.set()
        with self._deliver_lock:
            self._stopped = True

    def _flush(self) -> None:
        try:
            snapshot = self._scan()
        except _Stopped:
            return
        except BudgetExceeded as exc:
            self._fail(FileError("invalid", str(exc)))
            return
        except OSError as exc:
            if _denied(exc):
                path = exc.filename if isinstance(exc.filename, str) else None
                self._fail(
                    FileError("permission_denied", exc.strerror or str(exc), path)
                )
                return
            # The scan could not complete: compare the next complete one with
            # the last complete snapshot, and say coverage was uncertain.
            if not self._overflowed:
                self._overflowed = True
                self._deliver(OverflowChange())
            return
        except Exception as exc:  # noqa: BLE001 - Pi reports it as ``invalid``
            self._fail(FileError("invalid", str(exc) or type(exc).__name__))
            return
        self._overflowed = False
        changed = self._diff(self._snapshot, snapshot)
        self._snapshot = snapshot
        if changed:
            self._deliver(PathsChange(tuple(sorted(changed, key=_js_order))))

    def _diff(
        self, previous: dict[str, _Entry], following: dict[str, _Entry]
    ) -> set[str]:
        changed: set[str] = set()
        for path, entry in following.items():
            before = previous.get(path)
            if before is None or not _same(path, before, entry):
                changed.add(self._reported(path))
        for path in previous:
            if path not in following:
                changed.add(self._reported(path))
        return changed

    def _reported(self, path: str) -> str:
        """An ancestor that changed identity moved every target below it;
        report those targets."""

        if any(_within(path, target.path) for target in self._targets):
            return path
        for target in self._targets:
            if _within(target.path, path):
                return target.path
        return path

    def _scan(self) -> dict[str, _Entry]:
        return _Scan(self._max_directories, lambda: self._stopped).run(self._targets)


def _recorded(path: str, st: os.stat_result) -> _Entry:
    """The entry of ``path``; a recently modified small file with the hash
    of its content."""

    digest: str | None = None
    if (
        stat.S_ISREG(st.st_mode)
        and st.st_size <= HASH_MAX_BYTES
        and _now_ms() - st.st_mtime_ns / 1e6 < HASH_RECENT_MS
    ):
        digest = _digest(path)
    return _entry(st, digest)


def _now_ms() -> float:
    """The wall clock modification times are compared with, in milliseconds
    (the tests replace it to age a file out of the hash window)."""

    return time.time() * 1000


def _digest(path: str) -> str | None:
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read(HASH_MAX_BYTES + 1)).hexdigest()
    except OSError:
        return None


class _Scan:
    """One snapshot of every target (Pi ``NodeFileWatcher.#scan``)."""

    def __init__(self, max_directories: int, stopped: Callable[[], bool]) -> None:
        self._max_directories = max_directories
        self._stopped = stopped
        self.snapshot: dict[str, _Entry] = {}
        # Directories are counted once but traversed once per target: targets
        # differ in recursion and exclusions.
        self._counted: set[str] = set()
        self._traversed: set[tuple[int, str]] = set()
        # Kinds of listed entries, not following links.
        self._listed: dict[str, EntryKind] = {}

    def run(self, targets: tuple[_Target, ...]) -> dict[str, _Entry]:
        for index, target in enumerate(targets):
            self._ancestors(target.path)
            st = self._target(target.path)
            if st is None:
                continue
            self.snapshot[target.path] = _recorded(target.path, st)
            if stat.S_ISDIR(st.st_mode):
                self._count(target.path)
                self._directory(index, target, target.path)
        return self.snapshot

    def _ancestors(self, path: str) -> None:
        for ancestor in _ancestors(path):
            if ancestor in self.snapshot:
                continue
            try:
                st = os.lstat(ancestor)
            except OSError:
                continue
            # Identity only: an ancestor's times change with every sibling.
            self.snapshot[ancestor] = _Entry(
                _kind(st.st_mode), st.st_dev, st.st_ino, 0, 0
            )

    @staticmethod
    def _target(path: str) -> os.stat_result | None:
        """The target, following a symbolic link to what is watched. A
        missing target is watched for its creation; one that cannot be
        reached for lack of permission fails."""

        try:
            return os.stat(path)
        except OSError as exc:
            if _denied(exc):
                raise
            return None

    def _count(self, path: str) -> None:
        self._counted.add(path)
        if len(self._counted) > self._max_directories:
            raise BudgetExceeded(
                f"Watched paths exceed {self._max_directories} directories"
            )

    @staticmethod
    def _names(target: _Target, directory: str) -> list[str]:
        try:
            return os.listdir(directory)
        except OSError as exc:
            # The watched directory itself must be readable; below it,
            # unreadable directories are skipped.
            if directory == target.path and _denied(exc):
                raise
            if exc.errno in _SKIPPED:
                return []
            raise

    def _kind_of(self, path: str) -> EntryKind | None:
        kind = self._listed.get(path)
        if kind is not None:
            return kind
        try:
            st = os.lstat(path)
        except OSError:
            return None
        kind = _kind(st.st_mode)
        self._listed[path] = kind
        # A target's own entry (following links) wins.
        if path not in self.snapshot:
            self.snapshot[path] = _recorded(path, st)
        return kind

    def _directory(self, index: int, target: _Target, directory: str) -> None:
        if (index, directory) in self._traversed:
            return
        self._traversed.add((index, directory))
        for name in self._names(target, directory):
            if self._stopped():
                raise _Stopped
            if _excluded(target, name):
                continue
            path = _child(directory, name)
            kind = self._kind_of(path)
            if target.recursive and kind == "directory":
                self._count(path)
                self._directory(index, target, path)


__all__ = [
    "DEFAULT_MAX_DIRECTORIES",
    "DEFAULT_POLL_MS",
    "BudgetExceeded",
    "LocalWatchOptions",
    "PollingWatcher",
    "resolve_targets",
]
