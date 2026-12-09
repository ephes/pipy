"""DE32b5: watches of the local and the fake remote environment.

Pi durable 1.5.0 ``env/node-watch.ts`` in ``polling`` mode and
``env-node-conformance.test.ts`` "NodeExecutionEnv watch limits"; the
conformance cases themselves run in ``test_env_local.py`` and
``test_env_remote.py``. Native rules: coverage is established when
``watch`` returns (the watch-before-load race), recently written small
files are compared by content, a scan that cannot complete reports
``overflow``, ``stop`` is idempotent and no call starts after it, and the
fake remote's reconnect establishes every watch again and reports
``overflow``.
"""

from __future__ import annotations

import errno
import os
import signal
import threading
import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path

import pytest
from env_conformance import WATCH_WAIT, aborted, covers, error_code

from pipy_harness.native.durable.env import local_watch
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.local_watch import (
    DEFAULT_MAX_DIRECTORIES,
    DEFAULT_POLL_MS,
    HASH_RECENT_MS,
    LocalWatchOptions,
    PollingWatcher,
)
from pipy_harness.native.durable.env.remote import FakeRemote
from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.env.types import (
    ExecutionEnv,
    FailedChange,
    FileChange,
    OverflowChange,
    PathsChange,
    WatchTarget,
)

FAST = LocalWatchOptions(poll_interval_ms=50)
MakeEnv = Callable[..., ExecutionEnv]


class Changes:
    def __init__(self) -> None:
        self.items: list[FileChange] = []
        self.lock = threading.Lock()

    def __call__(self, change: FileChange) -> None:
        with self.lock:
            self.items.append(change)

    def all(self) -> list[FileChange]:
        with self.lock:
            return list(self.items)

    def wait(self, test: Callable[[FileChange], bool], start: int = 0) -> FileChange:
        deadline = time.monotonic() + WATCH_WAIT
        while time.monotonic() < deadline:
            for change in self.all()[start:]:
                if test(change):
                    return change
            time.sleep(0.02)
        raise AssertionError(f"no such change; got {self.all()[start:]}")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "cwd"
    path.mkdir()
    return path.resolve()


@pytest.fixture(scope="module")
def remote() -> Iterator[FakeRemote]:
    server = FakeRemote.start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture(params=["local", "remote"])
def make_env(request, root: Path) -> Iterator[Callable[..., ExecutionEnv]]:
    made: list[ExecutionEnv] = []

    def make(options: LocalWatchOptions = FAST) -> ExecutionEnv:
        env: ExecutionEnv
        if request.param == "local":
            env = LocalExecutionEnv(cwd=str(root), watch=options)
        else:
            env = request.getfixturevalue("remote").env(cwd=str(root), watch=options)
        made.append(env)
        return env

    yield make
    for env in made:
        env.cleanup()


# Pi "NodeExecutionEnv watch limits", on both adapters.


def test_refuses_a_tree_over_the_directory_budget_and_fails_when_one_grows_past_it(
    make_env: MakeEnv,
) -> None:
    env = make_env(LocalWatchOptions(poll_interval_ms=50, max_directories=3))
    get_or_throw(env.create_dir("tree/a/b"))
    get_or_throw(env.create_dir("tree/c"))
    refused = env.watch([WatchTarget("tree", recursive=True)], lambda _: None)
    assert error_code(refused) == "invalid"
    assert "exceed 3 directories" in refused.error.message  # type: ignore[union-attr]

    get_or_throw(env.remove("tree/c", recursive=True))
    changes = Changes()
    watcher = get_or_throw(env.watch([WatchTarget("tree", recursive=True)], changes))
    get_or_throw(env.create_dir("tree/d"))
    failed = changes.wait(lambda change: change.kind == "failed")
    assert isinstance(failed, FailedChange) and failed.error.code == "invalid"
    # No calls follow a failure.
    get_or_throw(env.write_file("tree/a/x.md", "x"))
    time.sleep(0.3)
    assert changes.all()[-1] == failed
    watcher.stop()


def test_the_defaults_are_pis(root: Path) -> None:
    assert (DEFAULT_POLL_MS, DEFAULT_MAX_DIRECTORIES) == (2000.0, 10_000)
    assert LocalWatchOptions() == LocalWatchOptions(2000.0, 10_000)
    watcher = get_or_throw(
        LocalExecutionEnv(cwd=str(root)).watch([WatchTarget("x")], lambda _: None)
    )
    assert watcher.mode == "polling"
    watcher.stop()


# Coverage on return: the watch-before-load race.


def test_a_change_right_after_watch_returns_is_never_missed(make_env: MakeEnv) -> None:
    env = make_env()
    for round_ in range(15):
        name = f"r{round_}.md"
        get_or_throw(env.write_file(name, "before"))
        changes = Changes()
        watcher = get_or_throw(env.watch([WatchTarget(name)], changes))
        # Same size, written at once: only coverage taken before the return
        # (and the content of a recent small file) can see it.
        get_or_throw(env.write_file(name, "after!"))
        target = get_or_throw(env.absolute_path(name))
        changes.wait(partial(covers, path=target))
        watcher.stop()


def test_a_host_that_watches_before_it_loads_sees_a_change_made_during_the_load(
    make_env: MakeEnv,
) -> None:
    env = make_env()
    get_or_throw(env.write_file("skills/a/SKILL.md", "one"))
    changes = Changes()
    watcher = get_or_throw(env.watch([WatchTarget("skills", recursive=True)], changes))

    def load() -> str:
        text = get_or_throw(env.read_text_file("skills/a/SKILL.md"))
        # Another writer edits the file after the host read it.
        get_or_throw(env.write_file("skills/a/SKILL.md", "two"))
        return text

    assert load() == "one"
    target = get_or_throw(env.absolute_path("skills/a/SKILL.md"))
    changes.wait(lambda change: covers(change, target))
    assert get_or_throw(env.read_text_file("skills/a/SKILL.md")) == "two"
    watcher.stop()


def test_a_recent_small_file_is_compared_by_content(
    make_env: MakeEnv, root: Path
) -> None:
    env = make_env()
    get_or_throw(env.write_file("note.md", "aaa"))
    stat_before = os.stat(root / "note.md")
    changes = Changes()
    watcher = get_or_throw(env.watch([WatchTarget("note.md")], changes))
    # Same inode, size and modification time: only the content differs.
    with open(root / "note.md", "r+b") as handle:
        handle.write(b"bbb")
    os.utime(root / "note.md", ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns))
    target = str(root / "note.md")
    changes.wait(lambda change: covers(change, target))
    watcher.stop()


class Scans:
    """Scans a local watch on a fake wall clock (``local_watch._now_ms``).

    The poll thread waits an hour between scans, so only ``scan`` compares
    snapshots: none runs inside a write (whose truncation a scan would see
    as one more change) and none depends on how long a step took.
    """

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        monkeypatch.setattr(local_watch, "_now_ms", lambda: self.now)
        self.env = LocalExecutionEnv(
            cwd=str(root), watch=LocalWatchOptions(poll_interval_ms=3_600_000)
        )
        self.changes = Changes()
        self.watcher: PollingWatcher | None = None

    def written(self, path: Path) -> None:
        """Set the clock to ``path``'s modification: the file is recent."""
        self.now = path.stat().st_mtime_ns / 1e6

    def watch(self, name: str) -> PollingWatcher:
        watcher = get_or_throw(self.env.watch([WatchTarget(name)], self.changes))
        assert isinstance(watcher, PollingWatcher)
        self.watcher = watcher
        return watcher

    def hashed(self, path: Path) -> bool:
        assert self.watcher is not None
        return self.watcher._snapshot[str(path)].hash is not None

    def scan(self) -> list[FileChange]:
        assert self.watcher is not None
        self.watcher._flush()
        return self.changes.all()


@pytest.fixture
def scans(root: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Scans]:
    made = Scans(root, monkeypatch)
    yield made
    if made.watcher is not None:
        made.watcher.stop()


def test_a_file_that_ages_out_of_the_hash_window_is_not_a_change(
    root: Path, scans: Scans
) -> None:
    note = root / "note.md"
    get_or_throw(scans.env.write_file("note.md", "aaa"))
    scans.written(note)
    scans.watch("note.md")
    # Hashed while recent, then no longer: nothing about the file changed.
    assert scans.hashed(note)
    scans.now += HASH_RECENT_MS
    assert scans.scan() == []
    assert not scans.hashed(note)
    get_or_throw(scans.env.write_file("note.md", "bbbb"))
    scans.written(note)
    assert scans.scan() == [PathsChange((str(note),))]
    assert scans.hashed(note)
    scans.now += HASH_RECENT_MS
    assert scans.scan() == [PathsChange((str(note),))]
    assert not scans.hashed(note)


def test_an_edit_seen_only_after_the_file_aged_out_is_still_reported(
    root: Path, scans: Scans
) -> None:
    # The first scan after the edit no longer hashes the file, and its
    # metadata is unchanged.
    note = root / "note.md"
    get_or_throw(scans.env.write_file("note.md", "aaa"))
    before = os.stat(note)
    scans.written(note)
    scans.watch("note.md")
    assert scans.hashed(note)
    with open(note, "r+b") as handle:
        handle.write(b"bbb")
    os.utime(note, ns=(before.st_atime_ns, before.st_mtime_ns))
    scans.now += HASH_RECENT_MS
    assert scans.scan() == [PathsChange((str(note),))]
    assert not scans.hashed(note)


def test_reports_sorted_paths_and_a_moved_ancestor_as_the_target(
    make_env: MakeEnv,
) -> None:
    env = make_env()
    get_or_throw(env.create_dir("p/q/skills"))
    changes = Changes()
    watcher = get_or_throw(
        env.watch([WatchTarget("p/q/skills"), WatchTarget("other.md")], changes)
    )
    get_or_throw(env.rename_file("p", "moved"))
    skills = get_or_throw(env.absolute_path("p/q/skills"))
    change = changes.wait(lambda change: covers(change, skills))
    assert isinstance(change, PathsChange)
    # The moved ancestor reports the target below it, not itself.
    assert get_or_throw(env.absolute_path("p")) not in change.paths
    start = len(changes.all())
    get_or_throw(env.create_dir("p/q/skills/b"))
    get_or_throw(env.create_dir("p/q/skills/a"))
    get_or_throw(env.write_file("other.md", "x"))
    other = get_or_throw(env.absolute_path("other.md"))
    changes.wait(lambda change: covers(change, other), start)
    reported = [
        path
        for c in changes.all()[start:]
        if isinstance(c, PathsChange)
        for path in c.paths
    ]
    assert reported == sorted(reported)
    watcher.stop()


# A scan that cannot complete reports overflow (local).


def test_a_scan_that_cannot_complete_reports_overflow_once_and_recovers(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = LocalExecutionEnv(cwd=str(root), watch=FAST)
    get_or_throw(env.write_file("skills/a.md", "a"))
    changes = Changes()
    watcher = get_or_throw(env.watch([WatchTarget("skills", recursive=True)], changes))
    real = os.listdir
    failing = threading.Event()
    failing.set()
    calls = {"failed": 0}

    def listdir(path: str) -> list[str]:
        if failing.is_set():
            calls["failed"] += 1
            raise OSError(errno.EMFILE, "Too many open files", path)
        return real(path)

    monkeypatch.setattr(os, "listdir", listdir)
    changes.wait(lambda change: change.kind == "overflow")
    # Changed while no scan completes; several polls fail meanwhile.
    get_or_throw(env.write_file("skills/b.md", "b"))
    deadline = time.monotonic() + WATCH_WAIT
    while calls["failed"] < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    failing.clear()
    target = get_or_throw(env.absolute_path("skills/b.md"))
    changes.wait(lambda change: covers(change, target) and change.kind == "paths")
    kinds = [change.kind for change in changes.all()]
    assert kinds.count("overflow") == 1 and "failed" not in kinds
    # Healthy again: a later failure is a new overflow.
    failing.set()
    changes.wait(lambda change: change.kind == "overflow", len(changes.all()))
    failing.clear()
    watcher.stop()


def test_a_watched_directory_that_cannot_be_read_is_permission_denied(
    root: Path,
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads every directory")
    env = LocalExecutionEnv(cwd=str(root), watch=FAST)
    get_or_throw(env.create_dir("closed"))
    os.chmod(root / "closed", 0)
    try:
        refused = env.watch([WatchTarget("closed")], lambda _: None)
        assert error_code(refused) == "permission_denied"
        os.chmod(root / "closed", 0o755)
        changes = Changes()
        watcher = get_or_throw(env.watch([WatchTarget("closed")], changes))
        os.chmod(root / "closed", 0)
        failed = changes.wait(lambda change: change.kind == "failed")
        assert isinstance(failed, FailedChange)
        assert failed.error.code == "permission_denied"
        watcher.stop()
    finally:
        os.chmod(root / "closed", 0o755)


# stop and the callback.


def test_a_set_cancel_answers_aborted_without_a_watcher(make_env: MakeEnv) -> None:
    env = make_env()
    before = threading.active_count()
    assert error_code(
        env.watch([WatchTarget("x")], lambda _: None, cancel=aborted())
    ) == ("aborted")
    assert threading.active_count() == before


def test_a_raising_callback_keeps_watching(make_env: MakeEnv) -> None:
    env = make_env()
    seen: list[FileChange] = []

    def on_change(change: FileChange) -> None:
        seen.append(change)
        raise RuntimeError("boom")

    watcher = get_or_throw(env.watch([WatchTarget("f.md")], on_change))
    get_or_throw(env.write_file("f.md", "1"))
    deadline = time.monotonic() + WATCH_WAIT
    while not seen and time.monotonic() < deadline:
        time.sleep(0.02)
    get_or_throw(env.write_file("f.md", "22"))
    while len(seen) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(seen) >= 2
    watcher.stop()


def test_stop_waits_for_a_running_callback_and_no_call_starts_after_it(
    make_env: MakeEnv,
) -> None:
    env = make_env()
    entered = threading.Event()
    release = threading.Event()
    calls: list[FileChange] = []

    def on_change(change: FileChange) -> None:
        calls.append(change)
        entered.set()
        release.wait(10)

    watcher = get_or_throw(env.watch([WatchTarget("f.md")], on_change))
    get_or_throw(env.write_file("f.md", "1"))
    assert entered.wait(WATCH_WAIT)
    stopped = threading.Event()

    def stop() -> None:
        watcher.stop()
        stopped.set()

    stopper = threading.Thread(target=stop)
    stopper.start()
    # The callback still runs: stop has not returned.
    assert not stopped.wait(0.3)
    get_or_throw(env.write_file("f.md", "22"))
    release.set()
    stopper.join(10)
    assert stopped.is_set()
    count = len(calls)
    get_or_throw(env.write_file("f.md", "333"))
    time.sleep(0.3)
    assert len(calls) == count == 1
    watcher.stop()


def test_stop_from_the_callback_does_not_wait_for_itself(make_env: MakeEnv) -> None:
    env = make_env()
    calls: list[FileChange] = []
    holder: dict[str, object] = {}
    done = threading.Event()

    def on_change(change: FileChange) -> None:
        calls.append(change)
        holder["watcher"].stop()  # type: ignore[attr-defined]
        done.set()

    holder["watcher"] = get_or_throw(env.watch([WatchTarget("f.md")], on_change))
    get_or_throw(env.write_file("f.md", "1"))
    assert done.wait(WATCH_WAIT)
    get_or_throw(env.write_file("f.md", "22"))
    time.sleep(0.3)
    assert len(calls) == 1


# The fake remote: watches across the boundary and the reconnect.


def test_a_remote_watch_crosses_the_boundary_and_stops_in_the_remote(
    remote: FakeRemote, root: Path
) -> None:
    env = remote.env(cwd=str(root), watch=FAST)
    changes = Changes()
    watcher = get_or_throw(env.watch([WatchTarget("a.md")], changes))
    assert watcher.mode == "polling"
    get_or_throw(env.write_file("a.md", "x"))
    change = changes.wait(lambda change: change.kind == "paths")
    assert change == PathsChange((str(root / "a.md"),))
    watcher.stop()
    watcher.stop()
    get_or_throw(env.write_file("a.md", "yy"))
    time.sleep(0.3)
    assert changes.all() == [change]


def test_a_dead_remote_answers_watch_with_unknown(root: Path) -> None:
    server = FakeRemote.start()
    try:
        env = server.env(cwd=str(root), watch=FAST)
        os.kill(server.pid, signal.SIGKILL)
        deadline = time.monotonic() + WATCH_WAIT
        while server.alive and time.monotonic() < deadline:
            time.sleep(0.02)
        refused = env.watch([WatchTarget("a.md")], lambda _: None)
        assert error_code(refused) == "unknown"
    finally:
        server.close()


def _kill(server: FakeRemote) -> None:
    os.kill(server.pid, signal.SIGKILL)
    deadline = time.monotonic() + WATCH_WAIT
    while server.alive and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not server.alive


def test_a_reconnect_establishes_watches_again_and_reports_overflow(
    root: Path,
) -> None:
    server = FakeRemote.start(fs_id="fake-remote:reconnect")
    try:
        env = server.env(cwd=str(root), watch=FAST)
        get_or_throw(env.write_file("skills/a.md", "a"))
        reader = get_or_throw(env.open_binary_reader("skills/a.md"))
        changes = Changes()
        watcher = get_or_throw(
            env.watch([WatchTarget("skills", recursive=True)], changes)
        )
        with pytest.raises(RuntimeError, match="still connected"):
            server.reconnect()
        old_pid = server.pid
        _kill(server)
        # Changed while no server watched: only the overflow tells.
        (root / "skills" / "b.md").write_text("b")
        assert changes.all() == []
        server.reconnect()
        assert server.alive and server.pid != old_pid
        assert server.id == "fake-remote:reconnect"
        assert changes.wait(lambda change: True) == OverflowChange()
        # The environment works again, and the watch covers changes now.
        target = str(root / "skills" / "c.md")
        get_or_throw(env.write_file("skills/c.md", "c"))
        changes.wait(lambda change: change.kind == "paths" and covers(change, target))
        # A reader of the dead server stays gone; one opened now works.
        assert error_code(reader.read(0, 1)) == "unknown"
        fresh = get_or_throw(env.open_binary_reader("skills/a.md"))
        assert get_or_throw(fresh.read(0, 1)) == b"a"
        fresh.close()
        reader.close()
        watcher.stop()
        # A stopped watcher is not established again.
        _kill(server)
        server.reconnect()
        time.sleep(0.3)
        assert [c.kind for c in changes.all()].count("overflow") == 1
    finally:
        server.close()
    with pytest.raises(RuntimeError, match="closed"):
        server.reconnect()


def test_a_watch_that_cannot_be_established_again_fails(root: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads every directory")
    server = FakeRemote.start()
    try:
        env = server.env(cwd=str(root), watch=FAST)
        get_or_throw(env.create_dir("closed"))
        changes = Changes()
        watcher = get_or_throw(env.watch([WatchTarget("closed")], changes))
        _kill(server)
        os.chmod(root / "closed", 0)
        try:
            server.reconnect()
            failed = changes.wait(lambda change: change.kind == "failed")
        finally:
            os.chmod(root / "closed", 0o755)
        assert isinstance(failed, FailedChange)
        assert failed.error.code == "permission_denied"
        get_or_throw(env.write_file("closed/x.md", "x"))
        time.sleep(0.3)
        assert changes.all() == [failed]
        watcher.stop()
    finally:
        server.close()
