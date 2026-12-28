"""DE40d. Process death and byte cuts on a real, owned JSONL directory."""

import json
import os
import signal
import stat
import threading
from contextlib import closing
from pathlib import Path

import pytest
from sqlite_child_support import Child
from test_durable_jsonl import (
    Instrumented,
    base,
    commit,
    create,
    delta,
    entry,
    retire,
    root,
    snapshot,
    task,
    value,
    w,
)

from pipy_harness.native.durable.jsonl import open_jsonl_storage
from pipy_harness.native.durable.jsonl_format import JsonlCorruptionError
from pipy_harness.native.durable.memory import MemoryStorage


def test_append_after_replacement_uses_new_inode(tmp_path):
    directory = tmp_path / "store"
    path = directory / "doc-2.jsonl"
    with closing(open_jsonl_storage(str(directory), mode="create")) as store:
        commit(store, root(), create(2, {"count": 0}))
        with path.open("rb") as old:
            old_inode = os.fstat(old.fileno()).st_ino
            assert path.stat().st_ino == old_inode
            commit(store, base(2, 1))
            new_inode = path.stat().st_ino
            assert new_inode != old_inode
            before = path.read_bytes()
            unlinked = old.read()
            commit(store, delta(2, [["s", ["count"], 2]]))
            assert path.stat().st_ino == new_inode
            after = path.read_bytes()
            assert after.startswith(before) and len(after) > len(before)
            old.seek(0)
            assert old.read() == unlinked
    with closing(open_jsonl_storage(str(directory), mode="open")) as store:
        assert value(store, 2) == {"count": 2}


def setup_batch():
    return (root(), create(2, {"count": 0}), task(3), create(4, {}, kind="retire"))


def batches_for(scenario):
    if scenario == "reclaim":
        return ((w(base(2, 1)), w(retire(4)), w(task(3, terminal=True))),)
    return tuple(
        (w(delta(2, [["s", ["count"], n]])), w(task(3, phase=f"étape{n}")))
        for n in (1, 2)
    )


def die():
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")


def run_cut(path, scenario, fsync, cut, say):
    completed = []

    class Files(Instrumented):
        def _run(self, op, label, run, data=None):
            operation = f"{op}:{label}"
            if cut == f"before:{operation}":
                say("cut", at=cut, completed=completed)
                die()
            result = super()._run(op, label, run, data)
            completed.append(operation)
            if cut == f"after:{operation}":
                say("cut", at=cut, completed=completed)
                die()
            return result

    def receive(index, seq):
        say("receipt", index=index, seq=seq)
        if cut == f"receipt:{index}":
            say("cut", at=cut, completed=completed)
            die()

    with closing(
        open_jsonl_storage(path, mode="open", fsync=fsync, _files=Files)
    ) as store:
        store.commit(batches_for(scenario), receive)
    raise AssertionError(f"unreached cut {cut}")


def operations(scenario, fsync):
    if fsync:
        # Opening flushes the directory once, for names a crashed process
        # had left only in memory; both sidecars exist then.
        yield "flushdir:store"
    sidecars = ["doc-2.jsonl"]
    if scenario == "publish":
        sidecars.append("task-3.jsonl")
    yield from ("append:" + name for name in sidecars)
    if fsync:
        yield from ("flush:" + name for name in sidecars)
    yield "append:main.jsonl"
    if scenario == "reclaim":
        if fsync:
            yield "flush:main.jsonl"
        yield "remove:doc-4.jsonl"
        yield "write:doc-2.jsonl.reclaim"
        if fsync:
            yield "flush:doc-2.jsonl.reclaim"
        yield "rename:doc-2.jsonl.reclaim->doc-2.jsonl"
        yield "remove:task-3.jsonl"


def cut_cases():
    for scenario in ("publish", "reclaim"):
        for fsync in (False, True):
            for op in operations(scenario, fsync):
                for edge in ("before", "after"):
                    yield scenario, fsync, f"{edge}:{op}"
            for index in range(len(batches_for(scenario))):
                yield scenario, fsync, f"receipt:{index}"


def committed_images(path, scenario):
    """Undamaged bytes through each batch, and the final bytes of the actual call."""
    images = []
    with closing(open_jsonl_storage(str(path), mode="create")) as store:
        assert commit(store, *setup_batch()) == 1
        images.append(snapshot(path, lock=False))
        batches = batches_for(scenario)
        assert store.commit(batches, lambda *_: None).stored == len(batches)
        full = snapshot(path, lock=False)
    if len(batches) == 2:
        images.append(
            {
                name: b"".join(
                    line
                    for line in data.splitlines(keepends=True)
                    if json.loads(line)["seq"] <= 2
                )
                for name, data in full.items()
            }
        )
    if scenario == "reclaim":
        assert "doc-4.jsonl" not in full and "task-3.jsonl" not in full
        assert [
            json.loads(line)["seq"] for line in full["doc-2.jsonl"].splitlines()
        ] == [2]
    images.append(full)
    return images


def restore_image(path, image):
    for name, data in image.items():
        (path / name).write_bytes(data)


def confirmed_batches(markers):
    seqs = [json.loads(line)["seq"] for line in markers.split(b"\n")[:-1]]
    assert seqs and seqs == list(range(1, len(seqs) + 1))
    return len(seqs) - 1  # the seed commit precedes the call under test


def assert_recovery(path, scenario, count, expected_image, *, fsync=False):
    with (
        closing(MemoryStorage()) as memory,
        closing(open_jsonl_storage(str(path), mode="open", fsync=fsync)) as store,
    ):
        commit(memory, *setup_batch())
        for batch in batches_for(scenario)[:count]:
            assert memory.commit((batch,), lambda *_: None).stored == 1
        assert store.conversation(1) == memory.conversation(1)
        assert store.task(3) == memory.task(3)
        for id in (2, 4):
            assert store.document(id) == memory.document(id)
        assert snapshot(path, lock=False) == expected_image
        assert commit(store, entry(5)) == count + 2


@pytest.mark.parametrize("scenario,fsync,cut", list(cut_cases()))
def test_sigkill_at_file_or_receipt_boundary(tmp_path, scenario, fsync, cut):
    path = tmp_path / "store"
    images = committed_images(tmp_path / "reference", scenario)
    with closing(open_jsonl_storage(str(path), mode="create")) as store:
        commit(store, *setup_batch())
    with Child(
        "from test_jsonl_crash import run_cut\n"
        "run_cut(sys.argv[1], sys.argv[2], sys.argv[3] == '1', sys.argv[4], say)",
        str(path),
        scenario,
        str(int(fsync)),
        cut,
        home=tmp_path,
    ) as child:
        receipts = []
        event = child.next_event()
        while event["event"] == "receipt":
            receipts.append((event["index"], event["seq"]))
            event = child.next_event()
        assert event["event"] == "cut" and event["at"] == cut
        assert child.wait() == -signal.SIGKILL
    raw = snapshot(path, lock=False)
    count = confirmed_batches(raw["main.jsonl"])
    # The marker append is a single completed operation at these edges.
    ops = list(operations(scenario, fsync))
    completed = ops
    if not cut.startswith("receipt:"):
        edge, op = cut.split(":", 1)
        completed = ops[: ops.index(op) + int(edge == "after")]
    assert event["completed"] == completed
    if scenario == "reclaim":
        for name in ("doc-4.jsonl", "task-3.jsonl"):
            assert (name not in raw) == (f"remove:{name}" in completed)
        doc = "doc-2.jsonl"
        temp = doc + ".reclaim"
        renamed = f"rename:{temp}->{doc}" in completed
        assert (temp in raw) == (f"write:{temp}" in completed and not renamed)
        if temp in raw:
            assert raw[temp] == images[-1][doc]
        if renamed:
            assert raw[doc] == images[-1][doc]
        elif f"append:{doc}" in completed:
            assert raw[doc] == images[0][doc] + images[-1][doc]
        else:
            assert raw[doc] == images[0][doc]
    assert count == (len(images) - 1 if "append:main.jsonl" in completed else 0)
    assert all(0 <= i < count and seq == i + 2 for i, seq in receipts)
    if cut.startswith("receipt:"):
        assert receipts == [(i, i + 2) for i in range(int(cut.split(":")[1]) + 1)]
    else:
        assert receipts == []
    assert_recovery(path, scenario, count, images[count], fsync=fsync)


@pytest.mark.parametrize("name", ["main.jsonl", "doc-2.jsonl", "task-3.jsonl"])
def test_every_byte_of_last_append(tmp_path, name):
    path = tmp_path / "store"
    images = committed_images(path, "publish")
    seed, first, full = images
    for end in range(len(seed[name]), len(full[name]) + 1):
        # For sidecar cuts, try each complete marker prefix. A marker which
        # refers past the last complete sidecar line must refuse the open.
        markers = (
            (full[name][:end],)
            if name == "main.jsonl"
            else (
                seed["main.jsonl"],
                first["main.jsonl"],
                full["main.jsonl"],
            )
        )
        for main in markers:
            image = {**full, name: full[name][:end], "main.jsonl": main}
            count = confirmed_batches(main)
            if count == 0 and name == "doc-2.jsonl":
                image["task-3.jsonl"] = seed["task-3.jsonl"]  # appended next
            restore_image(path, image)
            if name != "main.jsonl" and end < len(images[count][name]):
                with pytest.raises(JsonlCorruptionError, match="Missing"):
                    with closing(open_jsonl_storage(str(path), mode="open")):
                        pass
            else:
                assert_recovery(path, "publish", count, images[count])


def creation_cut(path, target, say):
    # Intercept the returning syscall, before the factory can chmod or write.
    mkdir, open_fd = os.mkdir, os.open

    def stop():
        say("cut", target=target)
        die()

    def made_dir(name, *args, **kwargs):
        mkdir(name, *args, **kwargs)
        if target == "directory" and name == path.name:
            stop()

    def opened(name, flags, *args, **kwargs):
        file = Path(name).name
        if target == "before-main" and file == "main.jsonl" and flags & os.O_CREAT:
            stop()
        fd = open_fd(name, flags, *args, **kwargs)
        if file == target and flags & os.O_CREAT:
            assert stat.S_IMODE(os.fstat(fd).st_mode) == 0
            stop()
        return fd

    os.umask(0o777)
    os.mkdir = made_dir
    os.open = opened
    mode = "create" if target in ("directory", "before-main") else "open"
    with closing(open_jsonl_storage(str(path), mode=mode)) as store:
        if target == "task-5.jsonl":
            commit(store, task(5))
        elif target.endswith(".reclaim"):
            commit(store, base(2, 1))
    raise AssertionError(f"unreached creation cut {target}")


@pytest.mark.parametrize(
    "target",
    ["directory", "before-main", "lock", "task-5.jsonl", "doc-2.jsonl.reclaim"],
)
def test_creation_under_denying_umask_survives_kill(tmp_path, target):
    path = tmp_path / "store"
    fresh = target in ("directory", "before-main")
    if not fresh:
        with closing(open_jsonl_storage(str(path), mode="create")) as store:
            assert commit(store, *setup_batch()) == 1
        if target == "lock":
            (path / "lock").unlink()  # First native owner of Pi's lockless layout.
    with Child(
        "from pathlib import Path\nfrom test_jsonl_crash import creation_cut\n"
        "creation_cut(Path(sys.argv[1]), sys.argv[2], say)",
        str(path),
        target,
        home=tmp_path,
    ) as child:
        assert child.expect("cut")["target"] == target
        assert child.wait() == -signal.SIGKILL
    if target == "directory":
        assert stat.S_IMODE(path.stat().st_mode) == 0
    elif target == "before-main":
        assert {file.name for file in path.iterdir()} == {"lock"}
    else:
        assert stat.S_IMODE((path / target).stat().st_mode) == 0
    with closing(
        open_jsonl_storage(str(path), mode="create" if fresh else "open")
    ) as store:
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        assert all(
            stat.S_IMODE(file.stat().st_mode) == 0o600 for file in path.iterdir()
        )
        assert not list(path.glob("*.reclaim"))
        assert store.task(5) is None
        if fresh:
            assert commit(store, root()) == 1
        else:
            assert store.conversation(1) is not None
            assert store.task(3).to_tree() == task(3)["value"]
            assert value(store, 4) == {}
            replaced = target.endswith(".reclaim")
            assert value(store, 2) == {"count": int(replaced)}
            assert commit(store, entry(6)) == (3 if replaced else 2)
