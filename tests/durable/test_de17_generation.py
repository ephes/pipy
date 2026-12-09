"""Run the pinned U04 request and poll traces through real native Session owners."""

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from generation_support import Wire, admit, completion, definition, seed
from test_de17_scheduler_sleep import Timers
from test_generation import entries

from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.models import ProviderResult
from pipy_harness.status import HarnessStatus

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/durable"


def answer(provider):
    now = datetime.now(UTC)
    return ProviderResult(
        HarnessStatus.SUCCEEDED, provider.name, provider.model_id, now, now, "answer"
    )


class Deferred:
    binding = "fixture.remote-jobs.v1"

    def __init__(self):
        self.requests = 0
        self.polls = []
        self.cancelled = []
        self.entered = threading.Event()

    async def start(self, provider, request, context):
        from pipy_harness.native.durable.generation_transport import DeferredResponse

        self.requests += 1
        return DeferredResponse("job-47", 10)

    async def poll(self, provider, request, handle, context):
        self.polls.append(handle)
        if len(self.polls) == 1:
            self.entered.set()
            await context.signal.wait()
        return answer(provider)

    async def cancel(self, provider, handle, context):
        self.cancelled.append(handle)


@pytest.fixture(params=["memory", "sqlite"])
def owners(request, tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    memory = MemoryStorage()
    monkeypatch.setattr(memory, "close", lambda: None)
    opened = []

    def make(task, clock):
        store = (
            memory
            if request.param == "memory"
            else open_sqlite_storage(
                str(tmp_path / "store.sqlite"), mode="open" if opened else "create"
            )
        )
        session = Session(store)
        opened.append(session)
        from generation_support import agent_of

        scheduler = TaskScheduler(
            session,
            [task],
            now=lambda: clock.now,
            set_timer=clock.set_timer,
            agent=agent_of([task]),
        )
        scheduler.open()
        return session, scheduler

    yield make
    for session in reversed(opened):
        if session.end is None:
            session.close(timeout=5)


def wait_held_partial(session, task_id, texts, timeout=5.0):
    """Poll the Session's memory view of a task's partial until it shows ``texts``."""
    import time

    from pipy_harness.native.durable.generation import PARTIAL_DOC, partial_blocks

    deadline = time.monotonic() + timeout
    while True:
        found = session.snapshot(PARTIAL_DOC, task_id=task_id)
        blocks = [] if found is None else found.value.thaw()["blocks"]
        if [text for _, text in partial_blocks(blocks)] == texts:
            return found
        assert time.monotonic() < deadline, blocks
        time.sleep(0.01)


def cut(session, *, clean=False, release=None):
    if clean:
        session.request_close()
    else:
        session.fail(OSError("lost host"))
    if release:
        release.set()
    assert session.wait_closed(timeout=5).kind == ("closed" if clean else "failed")


@pytest.mark.parametrize(
    "case", ["request-crash", "poll-crash", "clean-close", "exhausted", "poll-clock"]
)
def test_native_recovery_matches_pi(owners, tmp_path, case):
    poll = case in ("poll-crash", "poll-clock")
    clean = case == "clean-close"
    trace = (
        json.loads((FIXTURES / "de17-poll-clock.json").read_text())
        if case == "poll-clock"
        else json.loads((FIXTURES / "de17-retry.json").read_text())[case]
    )
    wire, remote, clock = Wire(), Deferred(), Timers()
    wire.release.clear()
    task = definition(
        tmp_path,
        wire,
        retry=GenerationRetry(not clean and case != "poll-clock", 1, 100),
        deferred=remote if poll else None,
    )
    session, scheduler = owners(task, clock)
    _, _, task_id = admit(session, task, seed(tmp_path))
    scheduler.resume()
    if poll:
        timer = clock.armed.get(timeout=5)
        assert timer.at == 1010
        clock.advance_to(timer.at)
        timer.late_fire()
    assert (remote.entered if poll else wire.entered).wait(5)
    cut(session, clean=clean, release=wire.release)
    clock.advance_to(1000)
    for index in range(2 if case == "exhausted" else 1):
        session, scheduler = owners(task, clock)
        row = session.commit(lambda tx: tx.task(task_id)).to_tree()
        assert row.get("restarts") == (None if clean else 1)
        done, _ = completion(session, task_id)
        scheduler.resume()
        if clean or case == "poll-clock" or index == 1:
            break
        expected = trace["opens"][index]["retry"]
        timer = clock.armed.get(timeout=5)
        state = session.commit(lambda tx: tx.task(task_id)).to_tree()["state"]
        assert state["status"] == "sleeping" and state["checkpoint"]["phase"] == "retry"
        assert (
            state["checkpoint"]["execution"]["number"] == expected["checkpointAttempt"]
        )
        assert (
            state["checkpoint"]["execution"]["until"]
            == state["until"]
            == timer.at
            == expected["at"]
        )
        assert len(wire.calls) + remote.requests == expected["requestsBeforeDue"]
        assert len(remote.polls) == expected["pollsBeforeDue"]
        session.close(timeout=5)
        clock.advance_to(900)
        session, scheduler = owners(task, clock)
        assert session.commit(lambda tx: tx.task(task_id)).to_tree()["state"] == state
        done, _ = completion(session, task_id)
        scheduler.resume()
        early = clock.armed.get(timeout=5)
        early.late_fire()
        alarm = clock.armed.get(timeout=5)
        assert alarm.at == state["until"]
        assert len(wire.calls) + remote.requests == 1
        if case == "exhausted":
            wire.entered.clear()
            wire.release.clear()
        clock.advance_to(alarm.at)
        alarm.late_fire()
        early.late_fire()
        if case == "exhausted":
            assert wire.entered.wait(5)
            cut(session, release=wire.release)
    assert done.wait(5)
    end = session.commit(lambda tx: tx.task(task_id)).to_tree()["state"]["outcome"]
    if trace["status"] == "done":
        assert end["status"] == "completed"
    else:
        assert (
            end["status"] == "failed"
            and end["error"]["detail"]["reason"] == trace["reason"]
        )
    assert len(wire.calls) + remote.requests == trace["requests"]
    assert remote.polls == ["job-47"] * trace["polls"]
    assert remote.cancelled == (["job-47"] if trace["cancelledOriginal"] else [])


@pytest.mark.parametrize("clean", [False, True])
def test_cut_converts_streamed_partial_once(owners, tmp_path, monkeypatch, clean):
    from pipy_harness.native.durable import generation

    class Stream:
        supports_tool_calls = True
        name, model_id = "openai", "gpt-test"
        entered = threading.Event()
        release = threading.Event()
        calls = 0

        def complete(self, request, **kwargs):
            self.calls += 1
            if self.calls == 1:
                kwargs["reasoning_sink"]("idea")
                kwargs["stream_sink"]("hel")
                kwargs["stream_sink"]("lo")
                self.entered.set()
                assert self.release.wait(5)
            return answer(self)

    stream, clock = Stream(), Timers()
    monkeypatch.setattr(generation, "reconstruct_provider", lambda *a, **kw: stream)
    task = definition(tmp_path, Wire(), retry=GenerationRetry(True, 1, 100))
    session, scheduler = owners(task, clock)
    cid, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    assert stream.entered.wait(5)
    # DE26: partials commit deferred and throttled. Wait until memory shows
    # them; a crash keeps only what was stored, so store them first.
    wait_held_partial(session, tid, ["idea", "hello"])
    if not clean:
        session.unload_documents()
    cut(session, clean=clean, release=stream.release)
    session, scheduler = owners(task, clock)
    done, _ = completion(session, tid)
    scheduler.resume()
    if clean:
        assert done.wait(5)
    else:
        timer = clock.armed.get(timeout=5)
        assert timer.at == 1100
    [entry] = [
        e.to_tree()
        for e in entries(session, cid)
        if e.to_tree().get("data", {}).get("intermediate")
    ]
    partial = decode_canonical(entry["model"][0])
    assert partial.stop_reason.value == "aborted"
    assert (
        partial.content.value == "hello"
        and partial.ordered_content()[0].thinking == "idea"
    )
    if not clean:
        session.close(timeout=5)
        clock.advance_to(1200)
        session, scheduler = owners(task, clock)
        done, _ = completion(session, tid)
        scheduler.resume()
        assert done.wait(5)
    assert len(entries(session, cid)) == 3 and stream.calls == 2


@pytest.mark.parametrize("when", ["sleeping", "polling", "backoff"])
def test_abort_cancels_original_deferred_response(owners, tmp_path, when):
    import asyncio

    clock, remote = Timers(), Deferred()
    task = definition(
        tmp_path, Wire(), retry=GenerationRetry(True, 1, 100), deferred=remote
    )
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    if when != "sleeping":
        clock.advance_to(alarm.at)
        alarm.late_fire()
        assert remote.entered.wait(5)
        if when == "backoff":
            cut(session)
            session, scheduler = owners(task, clock)
            done, _ = completion(session, tid)
            scheduler.resume()
            alarm = clock.armed.get(timeout=5)
            assert alarm.at == 1110
    assert asyncio.run(scheduler.aabort_leaf(tid)) == "marked"
    assert done.wait(5)
    assert session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"] == {
        "status": "aborted"
    }
    clock.advance_to(2000)
    alarm.late_fire()
    assert remote.requests == 1 and len(remote.polls) == (when != "sleeping")
    assert remote.cancelled == ["job-47"]


@pytest.mark.parametrize(
    ("status", "text", "retries"),
    [
        (503, "overloaded", 2),
        (400, "prompt too long: 50000 tokens", 0),
        (403, "billing", 0),
    ],
)
def test_retry_provider_error_until_budget(owners, tmp_path, status, text, retries):
    from pipy_harness.native.http import JsonResponse

    class Failed(Wire):
        def post_json(self, url, **kwargs):
            self.calls.append(url)
            return JsonResponse(status, {"error": {"message": text}})

    wire, clock = Failed(), Timers()
    task = definition(tmp_path, wire, retry=GenerationRetry(True, 2, 100, 150))
    session, scheduler = owners(task, clock)
    cid, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    for i, due in enumerate((1100, 1250)[:retries], 1):
        timer = clock.armed.get(timeout=5)
        assert len(wire.calls) == i and timer.at == due
        clock.advance_to(due)
        timer.late_fire()
    assert done.wait(5)
    assert (
        session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"]["status"]
        == "failed"
    )
    assert len(entries(session, cid)) == 2 + retries and len(wire.calls) == 1 + retries


def test_abort_adopts_no_late_job(owners, tmp_path):
    import asyncio

    from pipy_harness.native.durable.generation_transport import DeferredResponse

    class Late(Deferred):
        async def start(self, provider, request, context):
            self.entered.set()
            await context.signal.wait()
            return DeferredResponse("late-job", 10)

    remote = Late()
    task = definition(tmp_path, Wire(), deferred=remote)
    session, scheduler = owners(task, Timers())
    _, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    assert remote.entered.wait(5)
    assert asyncio.run(scheduler.aabort_leaf(tid)) == "marked"
    assert done.wait(5)
    assert remote.cancelled == ["late-job"] and not remote.polls


def test_clean_close_preserves_original_poll(owners, tmp_path):
    import asyncio

    class Stops(Deferred):
        async def poll(self, provider, request, handle, context):
            self.polls.append(handle)
            if len(self.polls) == 1:
                self.entered.set()
                await context.signal.wait()
                raise asyncio.CancelledError
            return answer(provider)

    clock, remote = Timers(), Stops()
    task = definition(
        tmp_path, Wire(), retry=GenerationRetry(False, 0, 0), deferred=remote
    )
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    clock.advance_to(alarm.at)
    alarm.late_fire()
    assert remote.entered.wait(5)
    cut(session, clean=True)
    clock.advance_to(1000)
    session, scheduler = owners(task, clock)
    done, _ = completion(session, tid)
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    assert alarm.at == 1010 and len(remote.polls) == 1
    clock.advance_to(alarm.at)
    alarm.late_fire()
    assert done.wait(5)
    assert (
        remote.requests == 1 and remote.polls == ["job-47"] * 2 and not remote.cancelled
    )


@pytest.mark.parametrize("host", ["changed", "missing"])
def test_changed_binding_refuses_saved_poll(owners, tmp_path, host):
    """A saved poll whose binding the new host lacks (an unknown deferred
    model, P18/DE17) faults without polling, cancelling or a paid resend."""
    clock, remote = Timers(), Deferred()
    task = definition(tmp_path, Wire(), deferred=remote)
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    session.close(timeout=5)
    other, wire = Deferred(), Wire()
    other.binding = "different.service"
    clock.advance_to(alarm.at)
    replacement = definition(
        tmp_path, wire, deferred=other if host == "changed" else None
    )
    session, scheduler = owners(replacement, clock)
    done, _ = completion(session, tid)
    scheduler.resume()
    assert done.wait(5)
    assert (
        session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"]["status"]
        == "faulted"
    )
    assert not other.requests and not other.polls and not other.cancelled
    assert not wire.calls and remote.requests == 1 and not remote.polls


def test_cut_poll_at_restart_limit_cancels_job(owners, tmp_path):
    clock, remote = Timers(), Deferred()
    task = definition(tmp_path, Wire(), deferred=remote)
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    clock.advance_to(alarm.at)
    alarm.late_fire()
    assert remote.entered.wait(5)
    cut(session)
    session, scheduler = owners(task, clock)
    scheduler.set_restart_limit(1)
    done, _ = completion(session, tid)
    scheduler.resume()
    assert done.wait(5)
    outcome = session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"]
    assert outcome["error"]["detail"]["reason"] == "restart_limit"
    assert remote.requests == 1 and remote.polls == remote.cancelled == ["job-47"]


def test_late_retry_poll_with_zero_delay_advances_deadline(owners, tmp_path):
    from pipy_harness.native.durable.generation_transport import DeferredResponse

    class Again(Deferred):
        async def poll(self, provider, request, handle, context):
            if self.polls == ["job-47"]:
                self.polls.append(handle)
                return DeferredResponse(handle, 0)
            return await super().poll(provider, request, handle, context)

    remote, clock = Again(), Timers()
    task = definition(
        tmp_path, Wire(), deferred=remote, retry=GenerationRetry(True, 1, 100)
    )
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    clock.advance_to(alarm.at)
    alarm.late_fire()
    assert remote.entered.wait(5)
    cut(session)
    session, scheduler = owners(task, clock)
    done, _ = completion(session, tid)
    scheduler.resume()
    retry = clock.armed.get(timeout=5)
    clock.advance_to(retry.at + 500)
    retry.late_fire()
    poll = clock.armed.get(timeout=5)
    assert poll.at == clock.now + 1 and remote.polls == ["job-47"] * 2
    clock.advance_to(poll.at)
    poll.late_fire()
    assert done.wait(5)
    assert remote.requests == 1 and remote.polls == ["job-47"] * 3


def test_abort_rechecks_route_after_task_replacement(owners, tmp_path, monkeypatch):
    import asyncio

    from pipy_harness.native.durable import ordinary_abort

    wire, clock = Wire(), Timers()
    wire.release.clear()
    task = definition(tmp_path, wire)
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    assert wire.entered.wait(5)
    cut(session, clean=True, release=wire.release)
    session, scheduler = owners(task, clock)
    row = session.commit(lambda tx: tx.task(tid)).to_tree()
    session.commit(lambda tx: tx.set_task({**row, "kind": "placeholder"}))
    original = ordinary_abort.request

    async def replaced(scheduler, target):
        await session.acommit(lambda tx: tx.set_task(row))
        return await original(scheduler, target)

    monkeypatch.setattr(ordinary_abort, "request", replaced)
    assert asyncio.run(scheduler.aabort_leaf(tid)) == "marked"
    saved = session.commit(lambda tx: tx.task(tid)).to_tree()
    assert saved["kind"] == task.name and saved["abortRequested"]


@pytest.mark.parametrize("path", ["request", "poll"])
def test_stored_answer_records_the_requested_thinking_level(owners, tmp_path, path):
    """Bridge U50 (Pi `answer-thinking`): the stored answer carries the
    thinking level its request asked for, also after polling a deferred
    response whose result reports none."""
    clock, remote = Timers(), Deferred()
    remote.entered.set()  # The first poll answers at once.

    async def poll(provider, request, handle, context):
        remote.polls.append(handle)
        return answer(provider)

    remote.poll = poll
    task = definition(
        tmp_path,
        Wire(),
        thinking="high",
        deferred=remote if path == "poll" else None,
    )
    session, scheduler = owners(task, clock)
    cid, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    if path == "poll":
        alarm = clock.armed.get(timeout=5)
        clock.advance_to(alarm.at)
        alarm.late_fire()
    assert done.wait(5)
    (stored,) = [
        decode_canonical(entry.to_tree()["model"][0])
        for entry in entries(session, cid)
        if entry.to_tree()["kind"] == "pi.assistant"
    ]
    assert stored.provider_thinking_level == "high"
    assert remote.polls == (["job-47"] if path == "poll" else [])


class _ChargeCut(Exception):
    pass


def _observed_owners(tmp_path, monkeypatch, backend, task, clock, limit=None):
    """Successive Session owners over one store, each storage observed."""
    from generation_support import agent_of
    from task_migration_support import ObservedStorage

    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    memory = MemoryStorage()
    monkeypatch.setattr(memory, "close", lambda: None)
    opened = []

    def owner():
        inner = (
            memory
            if backend == "memory"
            else open_sqlite_storage(
                str(tmp_path / "store.sqlite"), mode="open" if opened else "create"
            )
        )
        storage = ObservedStorage(inner)
        session = Session(storage)
        opened.append(session)
        scheduler = TaskScheduler(
            session,
            [task],
            now=lambda: clock.now,
            set_timer=clock.set_timer,
            agent=agent_of([task]),
        )
        scheduler.open()
        if limit is not None:
            scheduler.set_restart_limit(limit)
        return storage, session, scheduler

    return owner, opened


def _close_all(opened):
    for session in reversed(opened):
        if session.end is None:
            session.close(timeout=5)


def _charge_cut(tid, cuts):
    """Refuse only the charge: task ``tid`` going to sleep in its retry."""

    def charge(writes):
        for write in writes:
            tree = write.to_tree()
            if tree["type"] != "task" or tree["value"]["id"] != tid:
                continue
            state = tree["value"]["state"]
            if (
                state["status"] == "sleeping"
                and state["checkpoint"]["phase"] == "retry"
            ):
                cuts.append(state["checkpoint"]["execution"]["number"])
                raise _ChargeCut

    return charge


def _answers(session, cid):
    return [
        decode_canonical(entry.to_tree()["model"][0])
        for entry in entries(session, cid)
        if entry.to_tree()["kind"] == "pi.assistant"
    ]


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("phase", ["request", "poll"])
def test_restart_limit_bounds_a_charge_that_keeps_being_cut(
    tmp_path, monkeypatch, backend, phase
):
    """Bridge U04: an in-flight request or poll is cut, then every recovery
    dies inside its charge commit. Each reopen counts one restart; at the
    limit the task ends `restart_limit` with no second request or poll, and
    the deferred job is cancelled."""
    wire, remote, clock = Wire(), Deferred(), Timers()
    wire.release.clear()
    task = definition(
        tmp_path,
        wire,
        retry=GenerationRetry(True, 5, 100),
        deferred=remote if phase == "poll" else None,
    )
    owner, opened = _observed_owners(tmp_path, monkeypatch, backend, task, clock, 3)
    cuts = []
    try:
        _, session, scheduler = owner()
        _, _, tid = admit(session, task, seed(tmp_path))
        scheduler.resume()
        if phase == "poll":
            alarm = clock.armed.get(timeout=5)
            clock.advance_to(alarm.at)
            alarm.late_fire()
        assert (remote.entered if phase == "poll" else wire.entered).wait(5)
        cut(session, release=wire.release)
        for restarts in (1, 2):
            storage, session, scheduler = owner()
            row = session.commit(lambda tx: tx.task(tid)).to_tree()
            assert row["restarts"] == restarts and row["state"]["status"] == "pending"
            storage.before_commit = _charge_cut(tid, cuts)
            scheduler.resume()
            assert session.wait_closed(timeout=5).kind == "failed"
        assert cuts == [1, 1]  # Each recovery reached the same charge.
        _, session, scheduler = owner()
        assert session.commit(lambda tx: tx.task(tid)).to_tree()["restarts"] == 3
        done, _ = completion(session, tid)
        scheduler.resume()
        assert done.wait(5)
        outcome = session.commit(lambda tx: tx.task(tid)).to_tree()["state"]["outcome"]
        assert outcome["error"]["detail"]["reason"] == "restart_limit"
        assert len(wire.calls) + remote.requests == 1
        assert remote.polls == (["job-47"] if phase == "poll" else [])
        assert remote.cancelled == (["job-47"] if phase == "poll" else [])
    finally:
        wire.release.set()
        _close_all(opened)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_receipt_stored_without_the_requested_level_still_settles(
    tmp_path, monkeypatch, backend
):
    """A receipt committed before U50 (the request asked for `high`, the
    provider reported none, the answer has no level) settles after a reopen
    with that stored answer, without a second request."""
    from pipy_harness.native.durable import generation

    wire, clock = Wire(), Timers()
    task = definition(tmp_path, wire, thinking="high")
    owner, opened = _observed_owners(tmp_path, monkeypatch, backend, task, clock)

    def after(writes):
        if any("pi.generation.receipt" in repr(w.to_tree()) for w in writes):
            raise _ChargeCut  # Host death right after the receipt COMMIT.

    legacy = generation._assistant
    try:
        storage, session, scheduler = owner()
        cid, _, tid = admit(session, task, seed(tmp_path))
        storage.after_commit = after
        with monkeypatch.context() as patch:
            # The rule before U50: the requested level was not recorded.
            patch.setattr(generation, "_assistant", lambda *args: legacy(*args[:4]))
            scheduler.resume()
            assert session.wait_closed(timeout=5).kind == "failed"
        assert len(wire.calls) == 1
        _, session, scheduler = owner()
        done, _ = completion(session, tid)
        scheduler.resume()
        assert done.wait(5)
        row = session.commit(lambda tx: tx.task(tid)).to_tree()
        assert row["state"]["outcome"]["status"] == "completed"
        (stored,) = _answers(session, cid)
        assert stored.provider_thinking_level is None
        assert len(wire.calls) == 1
    finally:
        _close_all(opened)


def test_an_empty_requested_level_is_no_level(owners, tmp_path):
    """A frozen request whose thinking is "" (construction reads it as
    unset) settles its answer without a level instead of faulting."""
    clock = Timers()
    task = definition(tmp_path, Wire(), thinking="")
    session, scheduler = owners(task, clock)
    cid, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    assert done.wait(5)
    row = session.commit(lambda tx: tx.task(tid)).to_tree()
    assert row["state"]["outcome"]["status"] == "completed"
    (stored,) = [
        decode_canonical(entry.to_tree()["model"][0])
        for entry in entries(session, cid)
        if entry.to_tree()["kind"] == "pi.assistant"
    ]
    assert stored.provider_thinking_level is None
