"""DE40c. The local factory's two checks, ownership and on-disk effects."""

import errno
import os
import socket
import stat
from contextlib import closing

import pytest
from sqlite_child_support import Child
from test_memory_storage import commit, entry, task

from pipy_harness.native.durable import ownership
from pipy_harness.native.durable.jsonl import open_jsonl_storage


def snapshot(directory):
    """Include modes, link identities, raw names and regular-file contents."""
    found = {}
    for p in directory.iterdir():
        info = p.lstat()
        payload = p.read_bytes() if stat.S_ISREG(info.st_mode) else None
        if p.is_symlink():
            payload = os.readlink(p)
        found[p.name] = (info.st_ino, info.st_mode, info.st_nlink, payload)
    return found


@pytest.mark.parametrize("directory_mode", [0o700, 0])
@pytest.mark.parametrize(
    "name", ["main.jsonl", "lock", "doc-2.jsonl", "task-2.jsonl", "doc-2.jsonl.reclaim"]
)
@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo", "socket", "directory"])
def test_nonregular_and_linked_entries_refused_before_recovery(
    tmp_path, monkeypatch, directory_mode, name, kind
):
    store = tmp_path / "store"
    store.mkdir()
    target = tmp_path / "outside"
    target.write_bytes(b"outside torn tail")
    (store / "main.jsonl").write_bytes(b"torn")
    path = store / name
    path.unlink(missing_ok=True)
    if kind == "symlink":
        path.symlink_to(target)
    elif kind == "hardlink":
        os.link(target, path)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "socket":
        # sockaddr_un has a small path limit on macOS and Linux.
        with monkeypatch.context() as patch:
            patch.chdir(store)
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(name)
    else:
        path.mkdir()
    before = snapshot(store)
    store.chmod(directory_mode)
    with pytest.raises(ownership.UnsupportedStoragePath):
        open_jsonl_storage(str(store), mode="open")
    assert stat.S_IMODE(store.stat().st_mode) == 0o700
    assert snapshot(store) == before
    assert target.read_bytes() == b"outside torn tail"


@pytest.mark.parametrize("directory_mode", [0, 0o700])
@pytest.mark.parametrize(
    "mode,name",
    [
        ("create", "main.jsonl"),
        ("create", "notes.txt"),
        ("open", "doc-2.jsonl"),
        *(
            ("open", name)
            for name in (
                "MAIN.jsonl",
                "DOC-2.jsonl",
                "doc-2.jsonl.RECLAIM",
                "ｍain.jsonl",
                "ｄoc-2.jsonl",
                "doc-2.jsonl.ｒeclaim",
                "ma\u200cin.jsonl",
                "do\u200cc-2.jsonl",
                "doc-2.jsonl.rec\u200claim",
                "notes.reclaim",
                "notes.txt",
            )
        ),
    ],
)
def test_refused_names_and_modes_change_only_directory_mode(
    tmp_path, mode, name, directory_mode
):
    store = tmp_path / "store"
    store.mkdir()
    if name != "doc-2.jsonl":
        (store / "main.jsonl").write_bytes(b"torn marker")
    # Replace the canonical name if the local filesystem treats it as an alias.
    path = store / name
    path.unlink(missing_ok=True)
    path.write_bytes(b"torn")
    before = snapshot(store)
    store.chmod(directory_mode)
    expected = {
        ("open", "doc-2.jsonl"): ownership.StorageNotFoundError,
        ("create", "main.jsonl"): ownership.StorageExistsError,
    }.get((mode, name), ownership.UnsupportedStoragePath)
    with pytest.raises(expected):
        open_jsonl_storage(str(store), mode=mode)
    assert stat.S_IMODE(store.stat().st_mode) == 0o700
    assert snapshot(store) == before


@pytest.mark.parametrize("mask", [0, 0o777])
def test_create_and_open_normalize_private_modes(tmp_path, mask):
    path = tmp_path / "store"
    old = os.umask(mask)
    try:
        with closing(open_jsonl_storage(str(path), mode="create")) as store:
            commit(store, task(2))
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        for p in path.iterdir():
            assert stat.S_IMODE(p.stat().st_mode) == 0o600
        for mode in (0o644, 0):
            path.chmod(0o755)
            for p in path.iterdir():
                p.chmod(mode)
            with closing(open_jsonl_storage(str(path), mode="open")) as store:
                assert store.task(2).id == 2
                commit(store, task(2, "running"))
            assert stat.S_IMODE(path.stat().st_mode) == 0o700
            assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in path.iterdir())
    finally:
        os.umask(old)


def test_invalid_input_and_shared_filesystem_have_no_effect(tmp_path, monkeypatch):
    store = tmp_path / "store"
    store.mkdir()
    store.chmod(0)
    for kwargs in ({"mode": "bad"}, {"mode": "open", "fsync": 1}):
        with pytest.raises((ValueError, TypeError)):
            open_jsonl_storage(str(store), **kwargs)
        assert stat.S_IMODE(store.stat().st_mode) == 0
    monkeypatch.setattr(ownership, "_PLATFORM", "linux")
    monkeypatch.setattr(ownership, "_linux_filesystem", lambda fd: "nfs")
    for mode in ("open", "create"):
        with pytest.raises(ownership.UnsupportedStoragePath):
            open_jsonl_storage(str(store), mode=mode)
        assert stat.S_IMODE(store.stat().st_mode) == 0
    store.chmod(0o700)
    assert snapshot(store) == {}


def test_missing_open_creates_nothing_and_lock_only_create_resumes(tmp_path):
    with pytest.raises(ownership.StorageNotFoundError):
        open_jsonl_storage(str(tmp_path / "missing" / "store"), mode="open")
    assert list(tmp_path.iterdir()) == []
    path = tmp_path / "store"
    path.mkdir()
    (path / "lock").touch(mode=0)
    with closing(open_jsonl_storage(str(path), mode="create")) as store:
        assert commit(store, entry(2)) == 1
    with closing(open_jsonl_storage(str(path), mode="open")) as store:
        assert store.entry(2).commit_seq == 1


def test_second_owner_through_aliases(tmp_path, monkeypatch):
    path = tmp_path / "store"
    alias = tmp_path / "parent"
    alias.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    with closing(open_jsonl_storage(str(path), mode="create")):
        aliases = ["store", str(alias / "store"), str(path / ".." / "store")]
        if (tmp_path / "STORE").exists():
            aliases.append("STORE")
        else:
            with pytest.raises(ownership.StorageNotFoundError):
                open_jsonl_storage("STORE", mode="open")
        for spelling in aliases:
            with pytest.raises(ownership.StorageOwnershipError):
                open_jsonl_storage(spelling, mode="open")
    with closing(open_jsonl_storage("store", mode="open")):
        pass


def test_losing_creator_cannot_change_winners_files(tmp_path):
    path = tmp_path / "store"
    code = """
from pipy_harness.native.durable import jsonl
lock = jsonl._lock_directory
def after_first_check(fd, directory):
    say("checked")
    assert command() == "resume"
    return lock(fd, directory)
jsonl._lock_directory = after_first_check
try:
    jsonl.open_jsonl_storage(sys.argv[1], mode="create")
except ownership.StorageExistsError:
    say("refused")
"""
    with Child(code, str(path), home=tmp_path) as child:
        child.expect("checked")
        with closing(open_jsonl_storage(str(path), mode="create")) as store:
            commit(store, entry(2), task(3))
        winner = snapshot(path)
        child.send("resume")
        child.expect("refused")
        assert child.wait() == 0
    assert snapshot(path) == winner


_CHILD_OWNER = """
from pipy_harness.native.durable.jsonl import open_jsonl_storage
from test_memory_storage import commit, entry
store = open_jsonl_storage(sys.argv[1], mode="create")
commit(store, entry(2))
fd = store._owner._held.fd
if sys.argv[2] == "exec":
    os.execl(sys.executable, sys.executable, "-I", "-c", sys.argv[3], str(fd))
pid = os.fork()
if pid == 0:
    try:
        store.mint_id()
    except ownership.StorageForkedError:
        pass
    else:
        os._exit(10)
    try:
        os.fstat(fd)
    except OSError as error:
        say("forked", errno=error.errno)
    command()
    os._exit(0)
say("owner")
command()
"""

_EXEC = """
import os, sys, json
try:
    os.fstat(int(sys.argv[1]))
except OSError as error:
    print(json.dumps({"event":"exec", "errno":error.errno}), flush=True)
sys.stdin.readline()
"""


@pytest.mark.parametrize("cut", ["fork", "exec"])
def test_fork_and_exec_keep_no_lock_copy(tmp_path, cut):
    path = str(tmp_path / "store")
    with Child(_CHILD_OWNER, path, cut, _EXEC, home=tmp_path) as child:
        if cut == "fork":
            events = {
                event["event"]: event
                for event in (child.next_event(), child.next_event())
            }
            assert events["forked"]["errno"] == errno.EBADF
            with pytest.raises(ownership.StorageOwnershipError):
                open_jsonl_storage(path, mode="open")
            child.kill_child_only()
        else:
            assert child.expect("exec")["errno"] == errno.EBADF
        with closing(open_jsonl_storage(path, mode="open")) as store:
            assert store.entry(2).commit_seq == 1
        child.close_stdin()
        child.wait_stdout_eof()
