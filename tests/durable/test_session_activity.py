"""DE44a: the activity marker ranks a durable session by its writer's use."""

import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_legacy_staging import profile
from test_session_selection import (  # noqa: F401 - autouse isolation fixture
    born,
    bucket_of,
    isolated,
    legacy,
    reopen,
    run,
    select,
    workspace_of,
)

from pipy_harness.native import session_activity
from pipy_harness.native.durable.sqlite_connection import OwnedDatabase
from pipy_harness.native.session_activity import (
    activity_time,
    read_activity,
    record_activity,
)
from pipy_harness.native.session_discovery import (
    UNRANKED,
    DiscoveryBusy,
    SessionIdentityTaken,
    discover_sessions,
)
from pipy_harness.native.session_selection import SessionSelectionRefused
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.sdk import DurableProductError, open_durable_product_session

STEPS = ("write", "sync_file", "rename", "sync_directory")
REAL = session_activity.FILE_OPS


class Recording:
    """The real file operations, recorded; ``fail`` raises at one step."""

    def __init__(self, events, fail=None):
        self.events = events
        self.fail = fail

    def _step(self, name, call, *args):
        if self.fail == name:
            self.fail = None
            raise OSError(5, "injected")
        call(*args)
        self.events.append(name)

    def write(self, fd, data):
        self._step("write", REAL.write, fd, data)

    def sync_file(self, fd):
        self._step("sync_file", REAL.sync_file, fd)

    def rename(self, staged, target):
        self._step("rename", REAL.rename, staged, target)

    def sync_directory(self, directory):
        self._step("sync_directory", REAL.sync_directory, directory)


@pytest.fixture
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(session_activity, "time", SimpleNamespace(time=lambda: now[0]))
    return now


def staged_files() -> list[str]:
    directory = session_activity.activity_directory()
    return [p.name for p in directory.iterdir() if p.name.startswith(".")]


def test_marker_round_trip_and_invalid_markers_are_ignored(tmp_path):
    store = tmp_path / "s.sqlite"
    assert read_activity(store) is None
    written = record_activity(store, "abc", 4, now=12.5)
    assert read_activity(store) == written
    assert (written.identity, written.generation, written.time) == ("abc", 4, 12.5)
    # Any spelling of the store finds the same marker.
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path)
    assert read_activity(alias / "s.sqlite") == written
    marker = session_activity.marker_path(store)
    assert marker.parent == session_activity.activity_directory()
    assert marker.parent.parent == tmp_path / "locks"
    assert marker.stat().st_mode & 0o777 == 0o600
    assert marker.parent.stat().st_mode & 0o777 == 0o700
    for body in (
        "{",
        "[]",
        '{"version": 1}',
        '{"version":1,"identity":"a","generation":0,"path":"x","time":1}',
    ):
        marker.write_text(body)
        assert read_activity(store) is None
    # A marker naming another store path is not this store's.
    record_activity(tmp_path / "other.sqlite", "abc", None, now=1.0)
    marker.write_bytes(
        session_activity.marker_path(tmp_path / "other.sqlite").read_bytes()
    )
    assert read_activity(store) is None
    marker.unlink()
    record_activity(store, "abc", None, now=1.0)
    os.chmod(marker, 0o644)
    assert read_activity(store) is None
    marker.unlink()
    os.symlink(tmp_path / "elsewhere", marker)
    assert read_activity(store) is None
    assert staged_files() == []


def test_writer_marks_before_first_admission_and_before_release(tmp_path, monkeypatch):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "ordered")
    events: list[str] = []
    monkeypatch.setattr(session_activity, "FILE_OPS", Recording(events))

    async def scenario():
        product = await open_durable_product_session(
            store, workspace=workspace, tools={}
        )
        events.append("opened")
        release = OwnedDatabase.close

        def tracked(database):
            events.append("release")
            release(database)

        monkeypatch.setattr(OwnedDatabase, "close", tracked)
        with pytest.raises(DurableProductError, match="idle"):
            await product.submit("x", when_idle="reject")
        events.append("first admission attempt")
        await product.close()

    run(scenario())
    assert events == [
        *STEPS,
        "opened",
        "first admission attempt",
        *STEPS,
        "release",
    ]
    assert staged_files() == []


@pytest.mark.parametrize("step", STEPS)
def test_failed_acquisition_marker_refuses_the_open(tmp_path, monkeypatch, clock, step):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "acquired")
    before = read_activity(store)
    assert before is not None and before.time == clock[0]
    rival = legacy(workspace, "rival", clock[0] + 10)
    clock[0] += 20
    monkeypatch.setattr(session_activity, "FILE_OPS", Recording([], fail=step))
    with pytest.raises(DurableProductError, match="unavailable"):
        reopen(store, workspace)
    survived = read_activity(store)
    latest = select(tmp_path, workspace, False, continue_recent=True).path
    if step == "sync_directory":
        # The rename happened: the new marker is visible and ranks it.
        assert survived is not None and survived.time == clock[0]
        assert latest == store
    else:
        assert survived == before
        assert latest == rival
    assert staged_files() == []
    # Ownership was released: the next open succeeds and marks again.
    monkeypatch.setattr(session_activity, "FILE_OPS", REAL)
    clock[0] += 10
    reopen(store, workspace)
    marked = read_activity(store)
    assert (marked.identity, marked.generation, marked.time) == (
        "acquired",
        None,
        clock[0],
    )


@pytest.mark.parametrize("step", STEPS)
def test_failed_close_marker_is_a_diagnostic_and_close_completes(
    tmp_path, monkeypatch, clock, caplog, step
):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "closing")
    clock[0] += 10
    acquired_at = clock[0]
    caplog.set_level(logging.WARNING, logger=session_activity.__name__)

    async def scenario():
        product = await open_durable_product_session(
            store, workspace=workspace, tools={}
        )
        # Competing activity between this session's acquisition and close.
        legacy(workspace, "rival", acquired_at + 5)
        clock[0] += 10
        monkeypatch.setattr(session_activity, "FILE_OPS", Recording([], fail=step))
        await product.close()

    run(scenario())
    assert "activity marker was not recorded" in caplog.text
    assert str(store) not in caplog.text
    survived = read_activity(store)
    latest = select(tmp_path, workspace, False, continue_recent=True)
    if step == "sync_directory":
        assert survived is not None and survived.time == clock[0]
        assert latest.path == store
    else:
        assert survived is not None and survived.time == acquired_at
        assert latest.kind == "jsonl"
    # The lease was released.
    monkeypatch.setattr(session_activity, "FILE_OPS", REAL)
    reopen(store, workspace)


@pytest.mark.parametrize("durable", [False, True])
def test_close_moves_the_session_ahead_of_competing_activity(tmp_path, clock, durable):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "worked")
    clock[0] += 10

    rival = legacy(workspace, "rival", 0.0)

    async def scenario():
        product = await open_durable_product_session(
            store, workspace=workspace, tools={}
        )
        try:
            # Selection reads nothing while this process holds a store; the
            # rival is newer than the acquisition marker meanwhile.
            os.utime(rival, (clock[0] + 5, clock[0] + 5))
            assert activity_time(store, "worked", None) == clock[0]
            clock[0] += 10
        finally:
            await product.close()

    run(scenario())
    assert activity_time(store, "worked", None) == clock[0]
    assert rival.stat().st_mtime < clock[0]
    for flag in ("continue_recent", "resume"):
        chosen = select(tmp_path, workspace, durable, **{flag: True})
        assert (chosen.kind, chosen.path) == ("sqlite", store)


CHILD = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from pipy_harness.native import session_activity, session_discovery
from pipy_harness.native.session_discovery import create_session_store
from pipy_harness.sdk import open_durable_product_session
from test_legacy_staging import profile
real = session_activity.FILE_OPS
syncs = []
cut, store, workspace = sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])

def kill():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

class Ops:
    def write(self, fd, data):
        real.write(fd, data)
    def sync_file(self, fd):
        real.sync_file(fd)
    def rename(self, staged, target):
        real.rename(staged, target)
    def sync_directory(self, directory):
        real.sync_directory(directory)
        syncs.append(directory)
        if cut == "acquired" and len(syncs) == 1 or cut == "released" and len(syncs) == 2:
            kill()

session_activity.FILE_OPS = Ops()

def create():
    create_session_store(
        store.parent, "cut-create", path=store, workspace=workspace,
        profile=profile(Path(sys.argv[5])), tools={})

if cut == "create":
    create()
    # The acknowledgement is lost before any writer opened the store.
    kill()
elif cut in ("publish", "published"):
    rename = session_discovery.rename_no_replace
    def cut_rename(source, target):
        if cut == "publish":
            kill()
        rename(source, target)
        kill()
    session_discovery.rename_no_replace = cut_rename
    create()

async def main():
    product = await open_durable_product_session(store, workspace=workspace, tools={})
    if cut == "commit":
        async def note(tx):
            await tx.append_entry("test.note", {"n": 1})
        await product.commit(note)
        kill()
    await product.close()
    raise AssertionError("not cut")

asyncio.run(main())
"""


def child(tmp_path, cut, store, workspace):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            cut,
            str(store),
            str(workspace),
            str(tmp_path),
        ],
        timeout=30,
        env=dict(os.environ),
        check=False,
        capture_output=True,
    )
    assert result.returncode == -signal.SIGKILL, result.stderr.decode()[-2000:]


@pytest.mark.parametrize("cut", ["acquired", "released"])
def test_writer_killed_after_a_marker_leaves_that_marker(tmp_path, cut):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "killed")
    before = read_activity(store)
    child(tmp_path, cut, store, workspace)
    survived = read_activity(store)
    assert survived is not None and survived.identity == "killed"
    assert survived.time > before.time
    assert session_activity.marker_path(store).stat().st_mode & 0o777 == 0o600
    # The lease died with the process; a successor writes its own marker,
    # and the dead holder can never replace it.
    reopen(store, workspace)
    successor = read_activity(store)
    assert successor is not None and successor.time > survived.time
    assert discover_sessions(bucket_of(workspace))[0].path == store


@pytest.mark.parametrize("cut", ["publish", "published", "create"])
def test_create_cuts_leave_no_store_or_a_bound_one(tmp_path, cut):
    from test_session_selection import select as choose

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    legacy(workspace, "older", 1.0)
    chosen = choose(tmp_path, workspace, True, session_id="cut-create")
    store = chosen.path
    child(tmp_path, cut, store, workspace)
    assert [p.name for p in bucket.iterdir() if p.name.endswith(".sqlite")] == (
        [] if cut == "publish" else [store.name]
    )
    if cut == "publish":
        # Nothing under the final name: the identity is free again.
        assert discover_sessions(bucket)[0].session_id == "older"
        again = choose(tmp_path, workspace, True, session_id="cut-create")
        assert again.action == "new"
        return
    assert read_activity(store) is None
    inspected = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from pipy_harness import cli; "
            "sys.exit(cli.main(['durable', 'inspect', '--store', sys.argv[1]]))",
            str(store),
        ],
        timeout=30,
        env=dict(os.environ),
        check=False,
        capture_output=True,
    )
    assert inspected.returncode == 0, inspected.stderr.decode()[-2000:]
    assert read_activity(store) is None
    found = discover_sessions(bucket)
    assert [(c.session_id, c.rank) for c in found] == [
        ("older", 1.0),
        ("cut-create", UNRANKED),
    ]
    # The empty bound store reopens with zero inputs by its exact ID.
    chosen = choose(tmp_path, workspace, True, session_id="cut-create")
    assert (chosen.action, chosen.path) == ("open", store)
    reopen(store, workspace)
    assert discover_sessions(bucket)[0].session_id == "cut-create"


VIEW = """
import sys
from pathlib import Path
from pipy_harness import cli
from pipy_harness.durable_viewer import open_durable_viewer
store, workspace = Path(sys.argv[1]), Path(sys.argv[2])
assert cli.main(['durable', 'inspect', '--store', str(store)]) == 0
with open_durable_viewer(store, workspace=workspace) as viewer:
    viewer.completed()
    viewer.inspect()
"""


def test_inspect_and_viewer_on_committed_wal_frames_keep_the_order(tmp_path):
    from test_session_selection import LEGACY, activate

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    store = tmp_path / "stores" / "migrated.sqlite"
    activate(tmp_path, workspace, store)
    # A writer commits and dies: its frames stay in the WAL, not checkpointed.
    child(tmp_path, "commit", store, workspace)
    wal = Path(f"{store}-wal")
    assert wal.exists() and wal.stat().st_size > 0
    held = read_activity(store)
    assert held is not None and held.generation == 1
    newer = legacy(workspace, "newer", held.time + 100)
    assert [c.session_id for c in discover_sessions(bucket)] == ["newer", LEGACY]
    os.utime(newer, (held.time - 1, held.time - 1))
    route = session_activity_route()
    snapshot = [c.session_id for c in discover_sessions(bucket)]
    assert snapshot == [LEGACY, "newer"]
    result = subprocess.run(
        [sys.executable, "-c", VIEW, str(store), str(workspace)],
        timeout=30,
        env=dict(os.environ),
        check=False,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr.decode()[-2000:]
    assert read_activity(store) == held
    assert session_activity_route() == route
    assert [c.session_id for c in discover_sessions(bucket)] == snapshot


def session_activity_route():
    from test_session_selection import LEGACY

    from pipy_harness.native.session_routes import _route_path

    path = _route_path(LEGACY)
    return path.read_bytes(), path.stat().st_mtime_ns


def test_discovery_and_selection_write_nothing(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "quiet")
    legacy(workspace, "tree", 1.0)

    def state():
        # SQLite's own -wal/-shm of the read-only connection hold no state.
        return {
            p.name: (p.stat().st_mtime_ns, p.stat().st_size, p.read_bytes())
            for p in store.parent.iterdir()
            if not p.name.endswith(("-wal", "-shm"))
        }

    before = state()
    for flags in (
        {"continue_recent": True},
        {"session": "quiet"},
        {"session_id": "quiet"},
        {"fork": "quiet"},
        {},
    ):
        select(tmp_path, workspace, True, **flags)
    discover_sessions(bucket_of(workspace))
    assert state() == before
    assert profile(tmp_path) is not None


def test_a_huge_marker_time_is_an_invalid_marker(tmp_path):
    store = tmp_path / "s.sqlite"
    record_activity(store, "a", None)
    session_activity.marker_path(store).write_text(
        '{"version":1,"identity":"a","generation":null,"time":' + "9" * 400 + "}"
    )
    os.chmod(session_activity.marker_path(store), 0o600)
    assert read_activity(store) is None


def recorders(store, held, opened, reached):
    """``os.open`` and ``open`` that record descriptors reaching ``held``
    and file objects opened by the name of ``store``."""
    import builtins

    real = os.path.realpath(store)
    real_os_open, real_open = os.open, builtins.open

    def os_open(path, *args, **kwargs):
        fd = real_os_open(path, *args, **kwargs)
        found = os.fstat(fd)
        if (found.st_dev, found.st_ino) == held:
            reached.append(fd)
        return fd

    def open_(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and os.path.realpath(path) == real:
            opened.append(path)
        return real_open(path, *args, **kwargs)

    return os_open, open_


@pytest.mark.parametrize("holder", ["owner", "viewer", "jsonl-owner"])
def test_held_databases_are_never_opened_by_selection_or_discovery(tmp_path, holder):
    import builtins

    from pipy_harness.durable_viewer import open_durable_viewer
    from pipy_harness.sdk import create_durable_product_session

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    store = born(tmp_path, workspace, "held")
    if holder == "jsonl-owner":
        # The durable SDK accepts any database name, ``.jsonl`` too.
        store = bucket / "explicit.jsonl"

        async def made():
            product = await create_durable_product_session(
                store, workspace=workspace, profile=profile(tmp_path), tools={}
            )
            await product.close()

        run(made())
    info = os.stat(store)
    held = (info.st_dev, info.st_ino)
    opened: list[object] = []
    reached: list[int] = []

    def probe():
        # Closing any descriptor of the database would drop the holder's
        # SQLite record locks, and a name may be renamed to it at any time:
        # while this process holds a database nothing is read by name.
        with pytest.MonkeyPatch.context() as patch:
            os_open, open_ = recorders(store, held, opened, reached)
            patch.setattr(os, "open", os_open)
            patch.setattr(builtins, "open", open_)
            for flags in ({"session": str(store)}, {"continue_recent": True}):
                with pytest.raises(SessionSelectionRefused) as refused:
                    select(tmp_path, workspace, True, **flags)
                assert refused.value.reason == "busy"
            with pytest.raises(DiscoveryBusy):
                discover_sessions(bucket)
            assert select(tmp_path, workspace, True).action == "new"
        assert opened == [] and reached == []

    if holder == "viewer":
        with open_durable_viewer(store, workspace=workspace) as viewer:
            probe()
            viewer.completed()
        return

    async def scenario():
        product = await open_durable_product_session(
            store, workspace=workspace, tools={}
        )
        try:
            probe()
        finally:
            await product.close()

    run(scenario())


def test_every_marker_write_syncs_the_lock_root_first(tmp_path, monkeypatch):
    from pipy_harness.native.session_writer_fence import writer_lock_root

    synced: list[Path] = []
    real = session_activity._sync_path

    def recorded(directory):
        synced.append(Path(directory))
        real(directory)

    monkeypatch.setattr(session_activity, "_sync_path", recorded)
    store = tmp_path / "store.sqlite"
    root = writer_lock_root()
    for attempt in range(2):
        synced.clear()
        record_activity(store, "abc", None, now=float(attempt))
        # A creator that died before its syncs is repaired by the next write.
        assert synced[:2] == [root, root.parent]


def test_no_thread_acquires_a_database_during_passive_reads(tmp_path, monkeypatch):
    import threading

    from pipy_harness.native.durable import ownership

    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "gated")
    opened = threading.Event()
    preflights = []
    real_gate = ownership._gate_existing

    def gate(*args, **kwargs):
        # The preflight reads the database by name too.
        preflights.append(args)
        return real_gate(*args, **kwargs)

    monkeypatch.setattr(ownership, "_gate_existing", gate)

    def acquire():
        reopen(store, workspace)
        opened.set()

    with ownership.passive_reads() as idle:
        assert idle
        worker = threading.Thread(target=acquire)
        worker.start()
        # The owner registration waits for the scope to end.
        assert not opened.wait(1.0)
        assert ownership._REGISTRY == {} and preflights == []
    worker.join(60)
    assert opened.is_set()


def test_a_held_database_moves_the_identity_check_to_a_child(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    store = born(tmp_path, workspace, "kept")

    async def scenario():
        product = await open_durable_product_session(
            store, workspace=workspace, tools={}
        )
        try:
            with pytest.raises(SessionIdentityTaken):
                NativeSessionTree.create(
                    workspace, session_dir=bucket, session_id="kept"
                )
            tree = NativeSessionTree.create(
                workspace, session_dir=bucket, session_id="other"
            )
            tree.close_writer()
        finally:
            await product.close()

    run(scenario())


def test_a_store_still_committing_stops_discovery_instead_of_skipping_it(
    tmp_path, monkeypatch
):
    from pipy_harness.native import session_discovery

    workspace = workspace_of(tmp_path)
    born(tmp_path, workspace, "latest")
    legacy(workspace, "older", 1.0)
    # The header read never sees one committed state.
    monkeypatch.setattr(session_discovery, "_READ_ATTEMPTS", 0)
    with pytest.raises(DiscoveryBusy):
        discover_sessions(bucket_of(workspace))
    for flags in ({"continue_recent": True}, {"session_id": "latest"}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, False, **flags)
        assert refused.value.reason == "busy"


def test_a_fork_confirmation_runs_outside_the_read_scope(tmp_path):
    import threading

    from pipy_harness.native.session_selection import SessionRequest, select_session

    here = workspace_of(tmp_path)
    there = workspace_of(tmp_path, "elsewhere")
    born(tmp_path, there, "foreign-store")
    preview = born(tmp_path, there, "preview")

    def confirm(_candidate):
        # A host may open a preview on a worker thread and wait for it.
        worker = threading.Thread(target=reopen, args=(preview, there), daemon=True)
        worker.start()
        worker.join(10)
        return not worker.is_alive()

    child = select_session(
        here, SessionRequest("session", "foreign"), durable=True, confirm_fork=confirm
    )
    assert child.action == "fork"
