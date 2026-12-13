"""Kill two successive SQLite owners in transport and at the charge COMMIT."""

import json
import signal
import subprocess
import sys

import pytest
from generation_support import Wire, completion, definition
from sqlite_child_support import PRELUDE
from test_de17_generation import Deferred, answer
from test_de17_scheduler_sleep import Timers
from test_generation import entries

from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

CHILD = r"""
import signal, threading
from pathlib import Path
from generation_support import Wire, admit, definition, seed
from pipy_harness.native.durable import generation, sqlite
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_transport import DeferredResponse
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
root, phase, cut = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
def effect(*event):
    with (root / "effects").open("a") as log:
        log.write(json.dumps(event) + "\n")
        log.flush()
        os.fsync(log.fileno())

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal, so a cut before
    # COMMIT can never commit under load.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

class Remote:
    binding = "fixture.remote-jobs.v1"
    async def start(self, provider, request, context):
        effect("start")
        return DeferredResponse("job-47", 0)
    async def poll(self, provider, request, handle, context):
        effect("poll", handle)
        die()
    async def cancel(self, provider, handle, context):
        effect("cancel", handle)

class Stream:
    supports_tool_calls = True
    name, model_id = "openai", "gpt-test"
    def complete(self, request, **kwargs):
        effect("start")
        kwargs["stream_sink"]("committed delta")
        # DE26: the partial is held, then stored at the deadline; die after.
        assert stored.wait(10), "partial never stored"
        die()

first = cut == "transport"
store = open_sqlite_storage(str(root / "cuts.sqlite"), mode="create" if first else "open")
stored = threading.Event()
original_store = Session._store_holds
def store_holds(self):
    held = bool(self._holds)
    original_store(self)
    if held and not self._holds:
        stored.set()
Session._store_holds = store_holds
session = Session(store, persist_within_ms=0)
remote = Remote() if phase == "poll" else None
task = definition(root, Wire(), retry=GenerationRetry(True, 1, 100), deferred=remote,
                  partial_interval_ms=0)
if first:
    ids = admit(session, task, seed(root))
    (root / "ids").write_text(json.dumps(ids))
    generation.reconstruct_provider = lambda *a, **kw: Stream()
else:
    def barrier(connection):
        row = sqlite._decode(connection.execute("SELECT record FROM tasks").fetchone()[0])
        if row["state"]["status"] == "sleeping" and row["state"]["checkpoint"]["phase"] == "retry":
            die()
    setattr(sqlite, "_" + cut + "_commit", barrier)
scheduler = TaskScheduler(session, [task], now=lambda: 1010 if first else 1000)
scheduler.open()
scheduler.resume()
assert threading.Event().wait(10), "missing cut"
"""


TWO_DEATHS_ENV = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")


def two_deaths_env(root):
    return {name: str(root / name) for name in TWO_DEATHS_ENV}


def kill_twice(root, phase, cut):
    """Kill the first owner in transport, the second at the charge COMMIT."""
    env = two_deaths_env(root)
    for barrier in ("transport", cut):
        child = subprocess.run(
            [sys.executable, "-I", "-c", PRELUDE + CHILD, str(root), phase, barrier],
            capture_output=True,
            timeout=20,
            env=env,
        )
        assert child.returncode == -signal.SIGKILL, child.stderr.decode()


@pytest.mark.parametrize("phase", ["request", "poll"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_atomic_charge_across_two_process_deaths(tmp_path, phase, cut, monkeypatch):
    for name, value in two_deaths_env(tmp_path).items():
        monkeypatch.setenv(name, value)
    kill_twice(tmp_path, phase, cut)
    recover_two_deaths(tmp_path, phase, cut)


def recover_two_deaths(root, phase, cut):
    """The recovery after both deaths; DE45e2 runs it in a fresh process too."""
    original = [
        json.loads(line) for line in (root / "effects").read_text().splitlines()
    ]
    assert original == (
        [["start"], ["poll", "job-47"]] if phase == "poll" else [["start"]]
    )

    class Remote(Deferred):
        async def poll(self, provider, request, handle, context):
            self.polls.append(handle)
            return answer(provider)

    wire, remote, clock = Wire(), Remote(), Timers()
    task = definition(
        root,
        wire,
        retry=GenerationRetry(True, 1, 100),
        deferred=remote if phase == "poll" else None,
    )
    session = Session(open_sqlite_storage(str(root / "cuts.sqlite"), mode="open"))
    cid, _, tid = json.loads((root / "ids").read_text())
    try:
        # A committed charge keeps the first deadline. A rolled-back charge
        # and partial conversion both happen once, at the replacement clock.
        clock.advance_to(950)
        scheduler = TaskScheduler(
            session, [task], now=lambda: clock.now, set_timer=clock.set_timer
        )
        scheduler.open()
        row = session.commit(lambda tx: tx.task(tid)).to_tree()
        assert row["state"]["status"] == ("pending" if cut == "before" else "sleeping")
        assert len(entries(session, cid)) == 1 + (cut == "after" and phase == "request")
        done, _ = completion(session, tid)
        scheduler.resume()
        alarm = clock.armed.get(timeout=5)
        assert alarm.at == (1050 if cut == "before" else 1100)
        if phase == "request":
            [partial] = [
                e.to_tree()
                for e in entries(session, cid)
                if e.to_tree()["kind"] == "pi.assistant"
            ]
            msg = decode_canonical(partial["model"][0])
            assert (msg.content.value, msg.stop_reason.value) == (
                "committed delta",
                "aborted",
            )
        assert not wire.calls and not remote.polls
        clock.advance_to(alarm.at)
        alarm.late_fire()
        assert done.wait(5)
        assert (
            session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"][
                "status"
            ]
            == "completed"
        )
        assert len(wire.calls) == (phase == "request")
        assert remote.requests == 0 and remote.polls == (
            ["job-47"] if phase == "poll" else []
        )
        assert remote.cancelled == []
        return {
            "original": original,
            "deadline": alarm.at,
            "wire_calls": len(wire.calls),
            "requests": remote.requests,
            "polls": list(remote.polls),
            "cancelled": list(remote.cancelled),
        }
    finally:
        session.close(timeout=5)


def test_a_poll_cut_at_the_restart_limit_cancels_its_job_once(tmp_path, monkeypatch):
    for name, value in two_deaths_env(tmp_path).items():
        monkeypatch.setenv(name, value)
    kill_twice(tmp_path, "poll", "before")
    recover_two_deaths_at_limit(tmp_path, "poll", "before")


def recover_two_deaths_at_limit(root, phase, cut):
    """Both deaths left the poll phase pending; a recovery whose restart
    limit equals the stored count ends ``restart_limit`` and cancels the
    original handle once, with no poll and no request (DE45e2 also runs it
    in a fresh process)."""
    assert (phase, cut) == ("poll", "before")
    # The killed owners started and polled the job once and cancelled nothing.
    original = [
        json.loads(line) for line in (root / "effects").read_text().splitlines()
    ]
    assert original == [["start"], ["poll", "job-47"]]
    wire, remote, clock = Wire(), Deferred(), Timers()
    task = definition(root, wire, retry=GenerationRetry(True, 1, 100), deferred=remote)
    session = Session(open_sqlite_storage(str(root / "cuts.sqlite"), mode="open"))
    _, _, tid = json.loads((root / "ids").read_text())
    try:
        clock.advance_to(950)
        scheduler = TaskScheduler(
            session, [task], now=lambda: clock.now, set_timer=clock.set_timer
        )
        scheduler.open()
        row = session.commit(lambda tx: tx.task(tid)).to_tree()
        assert row["state"]["status"] == "pending" and row["restarts"] == 2
        assert row["state"]["checkpoint"]["phase"] == "poll"
        scheduler.set_restart_limit(row["restarts"])
        done, _ = completion(session, tid)
        scheduler.resume()
        assert done.wait(5)
        outcome = session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"]
        assert outcome["error"]["detail"]["reason"] == "restart_limit"
        assert remote.cancelled == ["job-47"]
        assert remote.polls == [] and remote.requests == 0 and not wire.calls
        return {
            "original": original,
            "outcome": outcome,
            "wire_calls": len(wire.calls),
            "requests": remote.requests,
            "polls": list(remote.polls),
            "cancelled": list(remote.cancelled),
        }
    finally:
        session.close(timeout=5)
