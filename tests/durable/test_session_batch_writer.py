"""R15-3: the Session writer over the release 1.5 batch ``Storage.commit``.

The Session sends one batch per call (bridge deviation D1) and judges the
call's outcome as Pi 1.5's writer does (bridge U07, U08): a batch stored before
its call raised is published and then fails the Session; a refusal or a result
without the batch's receipt fails it; a backend's optional ``publishing`` scope
runs the publication.
"""

from __future__ import annotations

from typing import Any

import pytest

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session import SessionFailed
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.storage import (
    CommitResult,
    StorageWrite,
    commit_writes,
)

WAIT = 10


class Scripted:
    """A MemoryStorage whose commit calls follow one scripted behavior each."""

    def __init__(self) -> None:
        self.inner = MemoryStorage()
        commit_writes(
            self.inner, (StorageWrite({"type": "conversation", "value": {"id": 1}}),)
        )
        self.script: list[str] = []
        self.batches: list[int] = []
        self.events: list[str] = []
        self.during: Any = None  # runs after the inner commit, inside the call

    def commit(self, batches: Any, receive: Any) -> CommitResult:
        self.batches.append(len(batches))
        action = self.script.pop(0) if self.script else "pass"
        if action == "raise-before":
            raise RuntimeError("connection lost")
        if action == "no-receipt":
            return self.inner.commit(batches, lambda index, seq: None)
        if action == "refuse":
            return CommitResult(0, RuntimeError("refused by Durable's checks"))
        result = self.inner.commit(batches, receive)
        if self.during is not None:
            self.during()
        if action == "raise-after":
            raise RuntimeError("acknowledgement lost")
        if action == "interrupt-after":
            raise KeyboardInterrupt
        return result

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


class Scoped(Scripted):
    """A backend with a publication scope (Pi 1.5 ``Storage.publishing``)."""

    def __init__(self, mode: str = "run") -> None:
        super().__init__()
        self.mode = mode

    def publishing(self, publish: Any) -> None:
        self.events.append("scope-enter")
        if self.mode == "skip":
            return
        if self.mode == "raise":
            raise RuntimeError("scope broke")
        publish()
        self.events.append("scope-exit")


def session(backend: Any) -> tuple[Session, list[Any], list[Any]]:
    reports: list[Any] = []
    published: list[Any] = []
    owned = Session(
        backend,
        on_report=reports.append,
        now=lambda: 1000.0,
    )
    owned.observe_commits(
        CommitCallback(lambda publication: published.append(publication.seq))
    )
    return owned, reports, published


def note(tx: Any) -> Any:
    return tx.append_entry(1, {"kind": "note"})


def test_one_batch_per_call_and_the_receipt_seq_is_published():
    backend = Scripted()
    owned, reports, published = session(backend)
    owned.commit(note)
    owned.commit(note)
    assert backend.batches == [1, 1]
    assert published == [2, 3]
    owned.close(timeout=WAIT)
    assert owned.end.kind == "closed" and not hasattr(owned.end, "error")
    assert reports == []


def test_a_batch_stored_before_its_call_raised_is_published_then_fails():
    backend = Scripted()
    backend.script = ["raise-after"]
    owned, reports, published = session(backend)
    with pytest.raises(RuntimeError, match="acknowledgement lost") as raised:
        owned.commit(note)
    assert published == [2]  # durable, so published before the failure
    end = owned.wait_closed(timeout=WAIT)
    assert end.kind == "failed" and end.error is raised.value
    assert [report.error for report in reports] == [raised.value]
    with pytest.raises(SessionFailed):
        owned.commit(note)


@pytest.mark.parametrize(
    ("action", "message"),
    [
        ("raise-before", "connection lost"),
        ("refuse", "refused by Durable's checks"),
        ("no-receipt", "Storage committed without adopting the batch"),
    ],
)
def test_an_unreceived_batch_fails_the_session_and_publishes_nothing(action, message):
    backend = Scripted()
    backend.script = [action]
    owned, reports, published = session(backend)
    with pytest.raises(RuntimeError, match=message) as raised:
        owned.commit(note)
    assert published == []
    end = owned.wait_closed(timeout=WAIT)
    assert end.kind == "failed" and end.error is raised.value
    assert [report.error for report in reports] == [raised.value]


def test_the_async_writer_judges_a_raise_after_the_receipt_the_same_way():
    import asyncio

    backend = Scripted()
    backend.script = ["raise-after"]
    owned, reports, published = session(backend)

    async def body() -> BaseException:
        with pytest.raises(RuntimeError) as raised:
            await owned.acommit(note)
        return raised.value

    error = asyncio.run(body())
    assert published == [2]
    assert owned.wait_closed(timeout=WAIT).error is error
    assert [report.error for report in reports] == [error]


def test_a_publishing_scope_runs_the_publication_inside_it():
    backend = Scoped()
    owned, reports, published = session(backend)
    owned.observe_commits(
        CommitCallback(lambda publication: backend.events.append("observer"))
    )
    owned.commit(note)
    assert backend.events == ["scope-enter", "observer", "scope-exit"]
    assert published == [2]
    owned.close(timeout=WAIT)
    assert reports == []


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("skip", "Storage.publishing returned without the publication"),
        ("raise", "scope broke"),
    ],
)
def test_a_publishing_scope_that_skips_or_raises_fails_the_session(mode, message):
    backend = Scoped(mode)
    owned, reports, published = session(backend)
    with pytest.raises(RuntimeError, match=message) as raised:
        owned.commit(note)
    assert owned.wait_closed(timeout=WAIT).error is raised.value
    assert [report.error for report in reports] == [raised.value]
    assert published == []


@pytest.mark.parametrize("action", ["pass", "raise-after", "interrupt-after"])
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_a_session_failed_while_the_call_ran_publishes_nothing(action, asynchronous):
    """Pi's writer: whatever the call returned, the first failure wins."""
    import asyncio

    backend = Scripted()
    backend.script = [action]
    owned, reports, published = session(backend)
    first = RuntimeError("failed meanwhile")
    backend.during = lambda: owned._owner.fail(first)

    async def acommit() -> None:
        await owned.acommit(note)

    def run() -> None:
        if asynchronous:
            asyncio.run(acommit())
        else:
            owned.commit(note)

    expected = KeyboardInterrupt if action == "interrupt-after" else SessionFailed
    with pytest.raises(expected) as raised:
        run()
    if expected is SessionFailed:
        assert raised.value.cause is first
    assert published == []  # stored, but never published
    assert owned.wait_closed(timeout=WAIT).error is first
    assert [report.error for report in reports] == [first]


def test_a_process_control_raise_after_the_receipt_publishes_then_fails():
    backend = Scripted()
    backend.script = ["interrupt-after"]
    owned, reports, published = session(backend)
    with pytest.raises(KeyboardInterrupt) as raised:
        owned.commit(note)
    assert published == [2]
    assert owned.wait_closed(timeout=WAIT).error is raised.value


def test_an_adoption_failure_after_a_raised_call_fails_with_the_call_error(
    monkeypatch,
):
    """Pi's writer fails the Session with the storage error and rejects the
    commit with its own adoption error."""
    from pipy_harness.native.durable import tx

    backend = Scripted()
    backend.script = ["raise-after"]
    owned, reports, published = session(backend)
    bug = RuntimeError("adopt bug")

    def failing(self: Any, seq: int) -> Any:
        raise bug

    monkeypatch.setattr(tx._TxCore, "adopt", failing)
    with pytest.raises(RuntimeError) as raised:
        owned.commit(note)
    assert raised.value is bug
    end = owned.wait_closed(timeout=WAIT)
    assert str(end.error) == "acknowledgement lost"
    assert [str(report.error) for report in reports] == ["acknowledgement lost"]
    assert published == []


def test_storage_failure_after_receipt_wins_over_own_observer_error():
    backend = Scoped()
    backend.script = ["raise-after"]
    owned, reports, published = session(backend)
    bug = RuntimeError("observer broke")

    def broken(publication):
        raise bug

    owned._follow_commits(broken)
    owned.subscribe_close(lambda: backend.events.append("close"))
    with pytest.raises(RuntimeError, match="acknowledgement lost") as raised:
        owned.commit(note)
    assert published == [2]
    assert backend.events == ["scope-enter", "scope-exit", "close"]
    assert owned.wait_closed(timeout=WAIT).error is raised.value
    assert [(r.kind, r.error) for r in reports] == [
        ("listener_error", bug),
        ("storage_failed", raised.value),
    ]


def test_listener_report_interrupt_cannot_skip_the_storage_failure():
    backend = Scoped()
    backend.script = ["raise-after"]

    def report(event):
        if event.kind == "listener_error":
            raise KeyboardInterrupt

    owned = Session(backend, on_report=report)

    def broken(publication):
        raise RuntimeError("observer broke")

    owned._follow_commits(broken)
    with pytest.raises(KeyboardInterrupt):
        owned.commit(note)
    assert str(owned.wait_closed(timeout=WAIT).error) == "acknowledgement lost"


@pytest.mark.parametrize("finish", ["close", "failure", "throw", "detach"])
def test_commit_observation_dispatch_and_single_end(finish):
    from types import SimpleNamespace

    from pipy_harness.native.durable.session import CancelLatch

    backend = Scripted()
    reports = []
    owned = Session(backend, on_report=reports.append)
    events = []
    ends = []
    bug = RuntimeError("observer fault")
    context = CancelLatch().view()

    def advance(publication, received):
        events.append(("host", publication.seq))
        assert received is context
        if finish == "throw":
            raise bug

    observer = SimpleNamespace(advance=advance, end=ends.append)
    observation = owned.observe_commits(observer)

    def following(publication):
        events.append(("own", publication.seq))
        return lambda: events.append(("wait", publication.seq))

    owned._follow_commits(following)
    owned.commit(note, cancel=context)
    if finish == "detach":
        observation.detach()
        observation.detach()
    if finish == "failure":
        owned.fail(bug)
    else:
        owned.commit(note, cancel=context)
    owned.close(timeout=WAIT)
    observation.detach()
    assert events[:3] == [("own", 2), ("host", 2), ("wait", 2)]
    if finish in {"throw", "detach"}:
        assert events[3:] == [("own", 3), ("wait", 3)]
    if finish == "detach":
        assert ends == []
    else:
        assert len(ends) == 1
        (end,) = ends
        if finish == "throw":
            assert end.kind == "listener_error" and end.error is bug
            assert [(r.kind, r.error) for r in reports] == [("listener_error", bug)]
        else:
            assert end.kind == "failed"
            if finish == "failure":
                assert end.error is bug
            else:
                assert str(end.error) == "session closed"


def test_commit_observers_are_read_at_dispatch_and_checked_after_detach():
    from types import SimpleNamespace

    owned = Session(Scripted())
    seen = []

    def observer(name, action=None):
        def advance(publication, context):
            seen.append((name, publication.seq))
            if action:
                action()

        return SimpleNamespace(advance=advance, end=lambda end: None)

    removed = owned.observe_commits(observer("removed"))

    def own(publication):
        removed.detach()
        owned.observe_commits(observer("late"))

    owned._follow_commits(own)
    first = observer("first", lambda: second.detach())
    owned.observe_commits(first)
    second = owned.observe_commits(observer("second"))
    owned.commit(note)
    assert seen == [("first", 2), ("late", 2)]
    owned.close(timeout=WAIT)


@pytest.mark.parametrize("detach", [True, False])
def test_observer_rejection_after_advance_reports_original_error(detach):
    import asyncio
    from types import SimpleNamespace

    async def run():
        reports, ends = [], []
        gate = asyncio.Event()
        reported = asyncio.Event()
        bug = RuntimeError("late rejection")

        async def reject():
            await gate.wait()
            raise bug

        def report(value):
            reports.append(value)
            reported.set()

        owned = Session(Scripted(), on_report=report)
        observation = owned.observe_commits(
            SimpleNamespace(advance=lambda pub, ctx: reject(), end=ends.append)
        )
        await owned.acommit(note)
        if detach:
            observation.detach()
        gate.set()
        await asyncio.wait_for(reported.wait(), WAIT)
        await owned.aclose()
        assert [(r.kind, r.error) for r in reports] == [("listener_error", bug)]
        assert [(e.kind, e.error) for e in ends] == (
            [] if detach else [("listener_error", bug)]
        )

    asyncio.run(run())


@pytest.mark.parametrize("as_task", [True, False])
def test_phase_observer_waiting_for_close_cannot_block_scheduler_join(as_task):
    import asyncio
    from types import SimpleNamespace

    from pipy_harness.native.durable.scheduler import TaskScheduler

    async def run():
        reports, ends = [], []
        owned = Session(Scripted(), on_report=reports.append)
        scheduler = TaskScheduler(owned, [])
        done = asyncio.Event()
        loop = asyncio.get_running_loop()

        async def follow_close():
            try:
                await owned.await_closed()
            finally:
                loop.call_soon_threadsafe(done.set)

        def observe(publication, context):
            return asyncio.create_task(follow_close()) if as_task else follow_close()

        owned.observe_commits(SimpleNamespace(advance=observe, end=ends.append))
        job = asyncio.run_coroutine_threadsafe(owned.acommit(note), scheduler._loop)
        await asyncio.wait_for(asyncio.wrap_future(job), WAIT)
        await asyncio.wait_for(owned.aclose(), WAIT)
        await asyncio.wait_for(done.wait(), WAIT)
        assert reports == []
        assert [(e.kind, str(e.error)) for e in ends] == [("failed", "session closed")]

    asyncio.run(run())


def test_coroutine_end_after_sync_registration_reports_original_exception():
    import threading
    from types import SimpleNamespace

    seen = []
    reported = threading.Event()
    bug = ValueError("end failed")

    def report(value):
        seen.append(value)
        reported.set()

    async def end(reason):
        raise bug

    owned = Session(Scripted(), on_report=report)
    owned.observe_commits(SimpleNamespace(advance=lambda *_: None, end=end))
    owned.close(timeout=WAIT)
    assert reported.wait(WAIT)
    assert [(r.kind, r.error) for r in seen] == [("listener_error", bug)]


def test_reporter_interrupt_during_observer_end_still_finishes_join(monkeypatch):
    import threading
    from types import SimpleNamespace

    from pipy_harness.native.durable.scheduler import TaskScheduler

    interrupt = KeyboardInterrupt("interrupted reporter")
    escaped = threading.Event()

    def hook(args):
        if args.exc_value is interrupt:
            escaped.set()

    monkeypatch.setattr(threading, "excepthook", hook)

    def report(value):
        raise interrupt

    def broken(end):
        raise ValueError("end failed")

    owned = Session(Scripted(), on_report=report)
    TaskScheduler(owned, [])
    owned.observe_commits(SimpleNamespace(advance=lambda *_: None, end=broken))
    owned.request_close()
    assert owned.wait_closed(timeout=WAIT).error is interrupt
    assert escaped.wait(WAIT)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_close_drains_admitted_commit_and_joins_running_callback(tmp_path, backend):
    import asyncio
    import json
    import threading

    from ordinary_abort_active_core_support import Gate
    from owned_completing_support import DONE, definition
    from restart_policy_live_support import owner
    from task_migration_support import Rig, unexpected_abort

    from pipy_harness.native.durable.completed_projection import observe_completed
    from pipy_harness.native.durable.ownership import StorageOwnershipError
    from pipy_harness.native.durable.session import SessionClosedError
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    rig = Rig(backend, tmp_path)
    session = rig.session
    cleanup = Gate()
    active, exited = threading.Event(), threading.Event()
    entered, release = threading.Event(), threading.Event()
    trace = []

    async def run(_row, _runtime, context):
        active.set()
        try:
            await context.signal.wait()
            trace.append("signalled")
        finally:
            await cleanup.wait()
            trace.append("callback-exited")
            exited.set()

    source = definition("close.active", run)
    running = rig.create(source)
    target = rig.create(definition("close.target", unexpected_abort))
    scheduler = owner(rig, [source])

    close_storage = rig.storage.close

    def close_after_join():
        trace.append(["storage-close", exited.is_set(), scheduler._thread.is_alive()])
        close_storage()

    rig.storage.close = close_after_join

    def hold(writes):
        if any(w.to_tree().get("value", {}).get("id") == target for w in writes):
            trace.append("storage-entered")
            entered.set()
            assert release.wait(WAIT)

    async def exercise():
        first_wait = asyncio.create_task(scheduler.await_task(target))
        assert await asyncio.to_thread(active.wait, WAIT)
        await session.aread_on_line(lambda: None)
        watch = await observe_completed(session, rig.conversation)
        baseline = watch.snapshot
        frames = []

        async def frame(snapshot):
            frames.append(snapshot)

        watch.start(frame)
        published = []

        def observe(publication):
            writes = [w.to_tree() for w in publication.changes]
            published.append((publication.seq, writes))
            trace.append(["published", publication.seq, writes])

        session.observe_commits(CommitCallback(observe))
        # A preceding publication witnesses the next sequential receipt.
        await session.acommit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
        await watch.drain()
        before = published[-1][0]
        snapshot, frame_count = watch.snapshot, len(frames)
        assert snapshot is not baseline
        rig.storage.before_commit = hold

        async def finish(tx):
            row = await tx.task(target)
            tx.set_task({**row.to_tree(), "state": DONE})

        write = asyncio.create_task(session.acommit(finish))
        assert await asyncio.to_thread(entered.wait, WAIT)
        later = asyncio.create_task(scheduler.await_task(target))
        await asyncio.sleep(0)
        with session._owner._cond:
            assert any(later in t.tasks for t in session._owner._queue)
        first_close = asyncio.create_task(session.aclose())
        await asyncio.sleep(0)
        first_close.cancel("stop waiting")
        with pytest.raises(asyncio.CancelledError, match="stop waiting"):
            await first_close
        with session._owner._cond:
            assert not session._owner._closed_wakes
        second = asyncio.create_task(session.aclose())
        with pytest.raises(SessionClosedError):
            await session.acommit(lambda _tx: pytest.fail("write after seal"))
        with pytest.raises(SessionClosedError):
            await asyncio.wait_for(first_wait, WAIT)
        trace.append("first-wait-closed")
        assert await watch.wait_closed() == "ended"
        assert await asyncio.to_thread(cleanup.entered.wait, WAIT)
        assert "signalled" in trace
        assert not second.done() and len(published) == 1
        release.set()
        await asyncio.wait_for(write, WAIT)
        with pytest.raises(SessionClosedError):
            await asyncio.wait_for(later, WAIT)
        trace.append("queued-wait-closed")
        assert [seq for seq, _writes in published] == [before, before + 1]
        (write_row,) = published[1][1]
        assert (
            write_row["value"]["id"] == target and write_row["value"]["state"] == DONE
        )
        assert watch.snapshot is snapshot and len(frames) == frame_count
        assert not second.done() and not rig.storage.closed.is_set()
        if backend == "sqlite":
            with pytest.raises(StorageOwnershipError):
                open_sqlite_storage(str(rig.path), mode="open")
        cleanup.release.set()
        await asyncio.wait_for(second, WAIT)
        assert exited.is_set() and rig.storage.closed.is_set()
        assert not scheduler._thread.is_alive()
        assert trace[-2:] == ["callback-exited", ["storage-close", True, False]]
        trace.append("second-close-returned")

    try:
        asyncio.run(exercise())
    finally:
        release.set()
        cleanup.release.set()
        rig.close()
    rows = _verify_shutdown_records(rig, target, running)
    trace.append(["final", rows])
    (tmp_path / "native-close.json").write_text(json.dumps(trace, indent=2))


def _verify_shutdown_records(rig, target, running):
    from owned_completing_support import DONE

    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    rows = {r.id: r.to_tree() for r in rig.storage.final_tasks}
    writes = [w.to_tree() for batch in rig.storage.commits for w in batch]
    tasks = [w["value"] for w in writes if w["type"] == "task"]
    assert not any(row["abortRequested"] for row in tasks)
    assert rows[target]["state"] == DONE
    assert rows[running]["state"]["status"] == "pending"
    assert tasks.count(rows[target]) == 1
    if rig.backend == "sqlite":
        reopened = open_sqlite_storage(str(rig.path), mode="open")
        try:
            assert {id: reopened.task(id).to_tree() for id in rows} == rows
        finally:
            reopened.close()
    return rows


def test_wait_selected_by_publication_survives_a_host_observer_closing():
    import asyncio

    async def exercise():
        session = Session(Scripted())
        selected = False
        events = []

        def adopting(_publication):
            nonlocal selected
            selected = True

        def host(_publication):
            events.append("host")
            session.request_close()

        session._follow_commits(adopting)
        session.observe_commits(CommitCallback(host))
        waiter = asyncio.create_task(
            session._wait_for_commit(lambda: "receipt" if selected else None)
        )
        await asyncio.sleep(0)
        await session.acommit(note)
        events.append(await asyncio.wait_for(waiter, WAIT))
        assert events == ["host", "receipt"]
        await session.aclose()

    asyncio.run(exercise())


def test_seal_wins_while_an_earlier_close_listener_is_still_running():
    import asyncio
    import threading

    from pipy_harness.native.durable.session import SessionClosedError

    async def exercise():
        backend = Scripted()
        session = Session(backend)
        stored, sealed = threading.Event(), threading.Event()
        release_storage, release_hook = threading.Event(), threading.Event()
        publications = []

        def hold_storage():
            stored.set()
            assert release_storage.wait(WAIT)

        def hold_hook():
            sealed.set()
            assert release_hook.wait(WAIT)

        backend.during = hold_storage
        session.subscribe_close(hold_hook)
        session._follow_commits(lambda p: publications.append(p.seq))
        waiter = asyncio.create_task(
            session._wait_for_commit(lambda: next(iter(publications), None))
        )
        await asyncio.sleep(0)
        write = asyncio.create_task(session.acommit(note))
        assert await asyncio.to_thread(stored.wait, WAIT)
        closer = asyncio.create_task(asyncio.to_thread(session.close, timeout=WAIT))
        try:
            assert await asyncio.to_thread(sealed.wait, WAIT)
            release_storage.set()
            await asyncio.wait_for(write, WAIT)
            assert publications == [2] and not closer.done()
            with pytest.raises(SessionClosedError):
                await asyncio.wait_for(waiter, WAIT)
        finally:
            release_storage.set()
            release_hook.set()
            await asyncio.wait_for(closer, WAIT)

    asyncio.run(exercise())


@pytest.mark.parametrize("source", ["own", "host", "continuation"])
def test_observer_interrupt_cannot_strand_a_selected_receipt(source):
    import asyncio

    class ObserverInterrupt(BaseException):
        pass

    async def exercise():
        session = Session(Scripted())
        receipts = []
        session._follow_commits(lambda p: receipts.append(p.seq))

        def interrupt(*_args):
            raise ObserverInterrupt()

        if source == "continuation":
            session._follow_commits(lambda _p: interrupt)

        wait = asyncio.create_task(
            session._wait_for_commit(lambda: next(iter(receipts), None))
        )
        await asyncio.sleep(0)
        if source == "own":
            session._follow_commits(interrupt)
        elif source == "host":
            session.observe_commits(CommitCallback(interrupt))
        with pytest.raises(ObserverInterrupt) as error:
            await session.acommit(note)
        assert (await session.await_closed()).error is error.value
        assert await asyncio.wait_for(wait, 1) == 2

    asyncio.run(exercise())
