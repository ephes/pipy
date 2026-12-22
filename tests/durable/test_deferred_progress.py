"""DE26: generation partials stream as deferred, throttled progress commits.

Real native generation over a streaming provider fake, on Memory and SQLite.
Partials are shown from memory at once and stored with the next reader, at the
deadline or at close; a crash loses only the unstored window. Ported from Pi
1.5.0 ``test/harness-deferred-progress.test.ts`` (f9a26365), generation part.
"""

from __future__ import annotations

import threading
import time

import pytest
from generation_support import Wire, admit, completion, definition, seed
from test_de17_generation import answer, cut, wait_held_partial
from test_de17_scheduler_sleep import Timers
from test_generation import entries

from pipy_harness.native.durable import generation, generation_partial
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_partial import PARTIAL_DOC
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import DocumentId
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage


class Stream:
    """A provider fake that streams deltas the test releases one by one."""

    supports_tool_calls = True
    name, model_id = "openai", "gpt-test"

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.steps = [threading.Event() for _ in self.script]
        self.emitted = [threading.Event() for _ in self.script]
        self.finish = threading.Event()

    def complete(self, request, **kwargs):
        self.calls += 1
        if self.calls == 1:
            for (kind, text), step, emitted in zip(
                self.script, self.steps, self.emitted, strict=True
            ):
                assert step.wait(10)
                sink = "stream_sink" if kind == "text" else "reasoning_sink"
                kwargs[sink](text)
                emitted.set()
            assert self.finish.wait(10)
        return answer(self)

    def set(self):
        """Release everything left: the cut's release of a held provider."""
        for step in self.steps:
            step.set()
        self.finish.set()

    def emit(self, index):
        self.steps[index].set()
        assert self.emitted[index].wait(10)


class Owners:
    """Successive Session/scheduler owners of one store, with manual timers."""

    def __init__(self, kind, tmp_path):
        self.kind, self.path = kind, tmp_path / "store.sqlite"
        self.memory = MemoryStorage()
        self.memory.close = lambda: None  # one store survives its owners
        self.clock = Timers()
        self.opened: list[Session] = []
        self.timers: list = []

    def set_timer(self, callback, delay):
        record = [callback, delay, False]
        self.timers.append(record)

        def disarm():
            record[2] = True

        return disarm

    def fire(self):
        # The cache shows a hold before its commit arms the deadline.
        deadline = time.monotonic() + 10
        while not any(not record[2] for record in self.timers):
            assert time.monotonic() < deadline, "no deadline armed"
            time.sleep(0.01)
        for record in list(self.timers):
            if not record[2]:
                record[2] = True
                record[0]()

    def store(self):
        if self.kind == "memory":
            return self.memory
        mode = "open" if self.opened else "create"
        return open_sqlite_storage(str(self.path), mode=mode)

    def open(self, task):
        session = Session(
            self.store(),
            set_timer=self.set_timer,
            persist_within_ms=1000,
            document_retention_ms=float("inf"),  # these timers are the held changes'
        )
        self.opened.append(session)
        scheduler = TaskScheduler(
            session,
            [task],
            now=lambda: self.clock.now,
            set_timer=self.clock.set_timer,
        )
        scheduler.open()
        return session, scheduler

    def close(self):
        for session in reversed(self.opened):
            if session.end is None:
                session.close(timeout=5)


@pytest.fixture(params=["memory", "sqlite"])
def owners(request, tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Owners(request.param, tmp_path)
    yield made
    made.close()


def start(owners, tmp_path, monkeypatch, script):
    stream = Stream(script)
    monkeypatch.setattr(generation, "reconstruct_provider", lambda *a, **kw: stream)
    task = definition(
        tmp_path, Wire(), retry=GenerationRetry(True, 1, 100), partial_interval_ms=0
    )
    session, scheduler = owners.open(task)
    cid, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    return stream, task, session, cid, tid


def stored_partial(session, tid):
    """What Storage holds for the task's partial, read past the Session cache."""
    found = session.snapshot(PARTIAL_DOC, task_id=tid)
    assert found is not None
    tree = session._owner.storage.document(DocumentId(found.record.id))
    blocks = tree.to_tree()["value"]["blocks"]
    return [text for _, text in generation_partial.partial_blocks(blocks)]


def settlements(session, cid):
    usage = session.snapshot(USAGE_DOC, conversation_id=cid)
    return {} if usage is None else usage.value.thaw()["settlements"]


def aborted_entries(session, cid):
    found = []
    for entry in entries(session, cid):
        tree = entry.to_tree()
        if tree.get("data", {}).get("intermediate"):
            found.append(decode_canonical(tree["model"][0]))
    return found


def resume(owners, task, tid):
    session, scheduler = owners.open(task)
    done, _ = completion(session, tid)
    scheduler.resume()
    return session, done


SCRIPT = [("thinking", "idea"), ("text", "hel"), ("text", "lo"), ("text", " more")]


def test_partials_show_at_once_and_store_together_at_the_deadline(
    owners, tmp_path, monkeypatch
):
    stream, task, session, cid, tid = start(owners, tmp_path, monkeypatch, SCRIPT)
    for index, shown in ((0, ["idea"]), (1, ["idea", "hel"]), (2, ["idea", "hello"])):
        stream.emit(index)
        wait_held_partial(session, tid, shown)
        assert stored_partial(session, tid) == []
    assert session.held_documents == 1
    # A tentative paint accepts no input and settles nothing.
    assert [e.to_tree()["kind"] for e in entries(session, cid)] == ["pi.user"]
    assert settlements(session, cid) == {}
    owners.fire()
    assert stored_partial(session, tid) == ["idea", "hello"]
    assert session.held_documents == 0
    # Terminal replacement: the answer clears the partial in its own commit.
    stream.emit(3)
    wait_held_partial(session, tid, ["idea", "hello more"])
    done, _ = completion(session, tid)
    stream.finish.set()
    assert done.wait(10)
    assert session.snapshot(PARTIAL_DOC, task_id=tid) is None  # retired with it
    assert aborted_entries(session, cid) == []
    assert len(settlements(session, cid)) == 1


@pytest.mark.parametrize("cut_at", ["before-store", "after-store"])
def test_a_crash_keeps_only_the_stored_window(owners, tmp_path, monkeypatch, cut_at):
    stream, task, session, cid, tid = start(owners, tmp_path, monkeypatch, SCRIPT)
    for index in range(3):
        stream.emit(index)
    wait_held_partial(session, tid, ["idea", "hello"])
    if cut_at == "after-store":
        owners.fire()
        stream.emit(3)
        wait_held_partial(session, tid, ["idea", "hello more"])
    cut(session, release=stream)
    session, done = resume(owners, task, tid)
    timer = owners.clock.armed.get(timeout=5)
    found = aborted_entries(session, cid)
    if cut_at == "before-store":
        # A stream that crashed before its first store leaves no aborted
        # entry and records no usage (bridge U20).
        assert found == [] and settlements(session, cid) == {}
    else:
        [partial] = found
        assert partial.stop_reason.value == "aborted"
        assert partial.content.value == "hello"
        assert partial.ordered_content()[0].thinking == "idea"
        assert len(settlements(session, cid)) == 1
    owners.clock.advance_to(timer.at)
    timer.late_fire()
    assert done.wait(10)
    assert len(aborted_entries(session, cid)) == (cut_at == "after-store")
    assert len(settlements(session, cid)) == 1 + (cut_at == "after-store")
    assert stream.calls == 2


def test_a_clean_close_stores_everything_held(owners, tmp_path, monkeypatch):
    stream, task, session, cid, tid = start(owners, tmp_path, monkeypatch, SCRIPT)
    for index in range(4):
        stream.emit(index)
    wait_held_partial(session, tid, ["idea", "hello more"])
    assert stored_partial(session, tid) == []
    cut(session, clean=True, release=stream)
    session, done = resume(owners, task, tid)
    assert done.wait(10)
    [partial] = aborted_entries(session, cid)
    assert partial.content.value == "hello more"
    assert stream.calls == 2


def test_a_third_party_reader_stores_the_held_partial_with_what_it_derived(
    owners, tmp_path, monkeypatch
):
    script = [("text", "hel"), ("text", "lo")]
    stream, task, session, cid, tid = start(owners, tmp_path, monkeypatch, script)
    stream.emit(0)
    wait_held_partial(session, tid, ["hel"])

    def derive(tx):
        text = tx.doc(PARTIAL_DOC, task_id=tid)["blocks"][0]["text"]
        tx.append_entry(cid, {"kind": "test.derived", "data": {"text": text}})

    session.commit(derive)
    assert stored_partial(session, tid) == ["hel"]
    assert session.held_documents == 0
    stream.emit(1)
    done, _ = completion(session, tid)
    stream.finish.set()
    assert done.wait(10)


def test_partial_commits_are_throttled_with_one_in_flight(
    owners, tmp_path, monkeypatch
):
    commits = []
    original = generation_partial.PartialThrottle._commit

    async def counted(self, taken):
        commits.append([list(chunk) for chunk in taken])
        await original(self, taken)

    monkeypatch.setattr(generation_partial.PartialThrottle, "_commit", counted)
    stream = Stream([("text", str(i)) for i in range(20)])
    monkeypatch.setattr(generation, "reconstruct_provider", lambda *a, **kw: stream)
    task = definition(
        tmp_path, Wire(), retry=GenerationRetry(True, 1, 100), partial_interval_ms=200
    )
    session, scheduler = owners.open(task)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    began = time.monotonic()
    for index in range(20):
        stream.emit(index)
    text = "".join(str(i) for i in range(20))
    wait_held_partial(session, tid, [text])
    # Twenty deltas inside one interval coalesce into few commits.
    assert len(commits) < 5, (commits, time.monotonic() - began)
    assert "".join(chunk[1] for taken in commits for chunk in taken) == text
    done, _ = completion(session, tid)
    stream.finish.set()
    assert done.wait(10)


CHILD = r"""
import signal, threading, time
from generation_support import Wire, admit, definition, seed
from pipy_harness.native.durable import generation
from pipy_harness.native.durable.generation_partial import PARTIAL_DOC
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pathlib import Path
root, cut = Path(sys.argv[1]), sys.argv[2]
timers = []
session = Session(open_sqlite_storage(str(root / "store.sqlite"), mode="create"),
                  set_timer=lambda cb, delay: timers.append(cb) or (lambda: None),
                  document_retention_ms=float("inf"))

def held(texts):
    deadline = time.monotonic() + 10
    while True:
        found = session.snapshot(PARTIAL_DOC, task_id=ids[2])
        if found is not None and [b["text"] for b in found.value.thaw()["blocks"]] == texts:
            return
        assert time.monotonic() < deadline
        time.sleep(0.01)

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

class Stream:
    supports_tool_calls = True
    name, model_id = "openai", "gpt-test"
    def complete(self, request, **kwargs):
        kwargs["stream_sink"]("stored")
        held(["stored"])
        if cut == "stored":
            deadline = time.monotonic() + 10
            while not timers:  # the cache shows a hold before its timer is armed
                assert time.monotonic() < deadline
                time.sleep(0.01)
            timers[0]()
        kwargs["stream_sink"](" lost")
        held(["stored lost"])
        die()

generation.reconstruct_provider = lambda *a, **kw: Stream()
task = definition(root, Wire(), retry=GenerationRetry(True, 1, 100), partial_interval_ms=0)
ids = admit(session, task, seed(root))
say("ids", ids=ids)
scheduler = TaskScheduler(session, [task], now=lambda: 1000)
scheduler.open()
scheduler.resume()
threading.Event().wait(20)
"""


PARTIAL_ENV = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")


def partial_env(root):
    return {name: str(root / name.lower()) for name in PARTIAL_ENV}


def kill_partial(root, cut_at):
    """Run ``CHILD`` to its SIGKILL; return the conversation and task IDs."""
    import json
    import signal
    import subprocess
    import sys

    from sqlite_child_support import PRELUDE

    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(root), cut_at],
        capture_output=True,
        timeout=60,
        env=partial_env(root),
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    cid, _, tid = json.loads(child.stdout.decode().splitlines()[0])["ids"]
    return cid, tid


@pytest.mark.parametrize("cut_at", ["held", "stored"])
def test_sigkill_loses_only_the_unstored_partial(tmp_path, cut_at):
    import os

    cid, tid = kill_partial(tmp_path, cut_at)
    env = partial_env(tmp_path)
    saved = {name: os.environ.get(name) for name in env}
    os.environ.update(env)
    try:
        recover_partial_kill(tmp_path, cut_at, cid, tid)
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def recover_partial_kill(root, cut_at, cid, tid):
    """The recovery after ``CHILD``'s kill: only the stored partial survives,
    the retry resumes at its deadline and the request is sent once more.
    DE45e2 runs it in a fresh writer process as well."""
    wire, clock = Wire(), Timers()
    task = definition(root, wire, retry=GenerationRetry(True, 1, 100))
    session = Session(open_sqlite_storage(str(root / "store.sqlite"), mode="open"))
    try:
        scheduler = TaskScheduler(
            session, [task], now=lambda: clock.now, set_timer=clock.set_timer
        )
        scheduler.open()
        done, _ = completion(session, tid)
        scheduler.resume()
        timer = clock.armed.get(timeout=5)
        found = aborted_entries(session, cid)
        if cut_at == "held":
            assert found == [] and settlements(session, cid) == {}
        else:
            [partial] = found
            assert partial.content.value == "stored"
        clock.advance_to(timer.at)
        timer.late_fire()
        assert done.wait(10)
        assert len(wire.calls) == 1
        return {
            "aborted": [entry.content.value for entry in found],
            "deadline": timer.at,
            "wire_calls": len(wire.calls),
        }
    finally:
        session.close(timeout=5)


def test_a_failed_progress_commit_does_not_fail_the_attempt(
    owners, tmp_path, monkeypatch
):
    failed = threading.Event()

    async def broken(self, taken):
        failed.set()
        raise RuntimeError("progress commit failed")

    monkeypatch.setattr(generation_partial.PartialThrottle, "_commit", broken)
    stream, task, session, cid, tid = start(owners, tmp_path, monkeypatch, SCRIPT)
    done, _ = completion(session, tid)
    for index in range(4):
        stream.emit(index)
    # The provider finishes only after a progress commit really failed.
    assert failed.wait(10)
    stream.finish.set()
    assert done.wait(10)
    outcome = session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"]
    assert outcome["status"] == "completed"
    assert len(settlements(session, cid)) == 1
    assert session.failure is None


def test_long_partials_grow_by_bounded_blocks_and_convert_whole(
    owners, tmp_path, monkeypatch
):
    chunk = "x" * 3000
    script = [("text", chunk)] * 4
    stream, task, session, cid, tid = start(owners, tmp_path, monkeypatch, script)
    for index in range(4):
        stream.emit(index)
        wait_held_partial(session, tid, [chunk * (index + 1)])
    blocks = session.snapshot(PARTIAL_DOC, task_id=tid).value.thaw()["blocks"]
    assert len(blocks) > 1
    assert all(
        len(b["text"]) < generation_partial.PARTIAL_BLOCK_CHARS + 3000 for b in blocks
    )
    cut(session, clean=True, release=stream)
    session, done = resume(owners, task, tid)
    assert done.wait(10)
    [partial] = aborted_entries(session, cid)
    assert partial.content.value == chunk * 4


def test_partial_blocks_join_adjacent_blocks_of_a_kind():
    blocks = [
        {"kind": "thinking", "text": "a"},
        {"kind": "thinking", "text": "b"},
        {"kind": "text", "text": "c"},
        {"kind": "text", "text": "d"},
        {"kind": "thinking", "text": "e"},
    ]
    assert generation_partial.partial_blocks(blocks) == [
        ("thinking", "ab"),
        ("text", "cd"),
        ("thinking", "e"),
    ]
