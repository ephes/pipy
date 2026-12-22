"""DE43a: the synchronous durable SDK over the same SQLite store (opt-in).

The blocking facade runs the async product session on one private loop
thread. These tests pin that it serves the very store the async SDK and the
TUI open: a run started by one mode is finished and continued by the other,
also after a SIGKILL inside an unsafe tool call, with one uncertain result
and unchanged effect counts. Product stores are SQLite only (the factories
take a path), so there is no Memory variant at this level.
"""

from __future__ import annotations

import asyncio
import signal
import threading
import time

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_product_process import (
    PROGRAM,
    REOPEN,
    SUPPORT,
    assert_interrupted_recovery,
    interrupted_authority,
)
from test_product_session import tools
from tool_support import CountedWire, counts

from pipy_harness.native.durable.inspection_values import InspectionPage
from pipy_harness.native.durable.tx import DocumentCommitChange
from pipy_harness.sdk import (
    DurableProductError,
    DurableProviderProfile,
    DurableSyncSession,
    UnsupportedDurableCapability,
    create_durable_sync_session,
    open_durable_product_session,
    open_durable_sync_session,
)

LOOP_NAME = "pipy-durable-sync-loop"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))


def profile(root, wire):
    return DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def loop_threads():
    return [t for t in threading.enumerate() if t.name == LOOP_NAME]


def texts(snapshot):
    return [m.decode().content.value for m in snapshot.messages]


def test_sync_session_runs_and_reopens_without_dispatch(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        assert isinstance(session, DurableSyncSession)
        assert texts(session.completed()) == []
        admission = session.submit("first", request_id="one")
        # A repeated key returns the saved admission (lost acknowledgement).
        assert session.submit("first", request_id="one") == admission
        result = session.resume()
        assert result.status == "terminal"
        assert texts(result.completed) == ["first", "done"]
        assert (
            session.wait_submission(admission.submission_id).to_tree()["status"]
            == "done"
        )
        assert (
            session.submission_status(admission.submission_id).to_tree()["status"]
            == "done"
        )
        page = session.inspect()
        assert isinstance(page, InspectionPage) and page.tasks == ()
        assert texts(session.completed()) == ["first", "done"]
    assert loop_threads() == []
    assert len(wire.calls) == 1

    # Reopen without a profile: the committed view, no dispatch, no provider.
    with open_durable_sync_session(path, workspace=tmp_path) as session:
        assert texts(session.completed()) == ["first", "done"]
        assert session.resume().status == "terminal"
    assert len(wire.calls) == 1 and loop_threads() == []


def test_sync_session_close_is_final_and_releases_the_store(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    session = create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    )
    session.close()
    session.close()  # idempotent
    for call in (
        lambda: session.submit("late"),
        session.resume,
        session.completed,
        session.inspect,
    ):
        with pytest.raises(DurableProductError) as refused:
            call()
        assert refused.value.code == "closed"
    with pytest.raises(DurableProductError):
        with session:
            pass
    assert loop_threads() == []

    # The async SDK (the TUI's factory) owns the released store at once.
    async def reopen():
        product = await open_durable_product_session(path, workspace=tmp_path)
        await product.close()

    asyncio.run(asyncio.wait_for(reopen(), 15))


def test_sync_factories_refuse_before_store_and_leave_no_thread(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with pytest.raises(UnsupportedDurableCapability):
        create_durable_sync_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), compact=True
        )
    assert not path.exists()
    with pytest.raises(DurableProductError):
        open_durable_sync_session(path, workspace=tmp_path)
    assert not path.exists() and loop_threads() == []


def test_sync_session_refuses_a_second_writer_on_the_same_store(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ):
        with pytest.raises(DurableProductError):
            open_durable_sync_session(path, workspace=tmp_path)
        assert len(loop_threads()) == 1
    assert loop_threads() == []


def test_sync_calls_from_other_threads_share_one_owner(tmp_path):
    wire = Wire()
    wire.release.clear()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        session.submit("first")
        results = []
        runner = threading.Thread(target=lambda: results.append(session.resume()))
        runner.start()
        assert wire.entered.wait(10)
        queued = session.submit("second")
        assert (
            session.submission_status(queued.submission_id).to_tree()["status"]
            == "queued"
        )
        wire.release.set()
        runner.join(15)
        assert not runner.is_alive()
        assert results[0].status == "terminal"


@pytest.mark.parametrize("control", ["abort_retry"])
def test_busy_controls_refuse_while_a_run_executes_and_leave_it(tmp_path, control):
    """DE43c: a busy control while another thread's run executes refuses like
    the async session and does not touch the run (``abort`` works since
    DE43c4, ``test_product_abort.py``)."""
    wire = Wire()
    wire.release.clear()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        session.submit("first")
        results = []
        runner = threading.Thread(target=lambda: results.append(session.resume()))
        runner.start()
        assert wire.entered.wait(10)
        with pytest.raises(UnsupportedDurableCapability) as refused:
            getattr(session, control)("more")
        assert refused.value.code == "incompatible"
        wire.release.set()
        runner.join(15)
        assert not runner.is_alive()
        assert texts(results[0].completed) == ["first", "done"]
    assert len(wire.calls) == 1


SYNC_MAIN = r"""
def main():
    from pipy_harness.sdk import create_durable_sync_session
    global armed
    session=create_durable_sync_session(root/'product.sqlite',workspace=root,profile=profile,tools=registry)
    armed=True
    session.submit('input')
    session.resume()
    raise AssertionError('required kill barrier absent')
main()
"""
SYNC_PROGRAM = PROGRAM.split("async def main():", 1)[0] + SYNC_MAIN


def _kill(program, root, cut):
    with Child(
        program, str(root), SUPPORT, cut, home=root, sequential_rounds=True
    ) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    return before


def test_async_start_killed_in_tool_then_sync_continues_and_async_reopens(tmp_path):
    """Start with the async SDK (the TUI's factories), SIGKILL after the
    unsafe tool's effect, finish and continue in the sync SDK, reopen async."""
    before = _kill(PROGRAM, tmp_path, "effect")
    authority = interrupted_authority(tmp_path, "effect")
    path = tmp_path / "product.sqlite"
    wire = CountedWire(tmp_path)
    with open_durable_sync_session(
        path,
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools=tools(tmp_path),
    ) as session:
        assert counts(tmp_path) == before["counts"]
        result = session.resume()
        assert result.status == "terminal" and result.inspection.outcome == "completed"
        assert len(result.completed.rounds) == 1
        recovered = counts(tmp_path)
        assert recovered["calls"] == 2 and recovered["applications"] == 2
        assert_interrupted_recovery(tmp_path, authority)
        session.submit("second")
        second = session.resume()
        assert second.status == "terminal"
        assert texts(second.completed)[-2:] == ["second", "done"]
        assert len(second.completed.runs) == 2
    finished = counts(tmp_path)
    assert finished["calls"] == 2 and finished["applications"] == 2

    async def reopen():
        product = await open_durable_product_session(path, workspace=tmp_path)
        try:
            again = await product.resume()
            return again.completed
        finally:
            await product.close()

    completed = asyncio.run(asyncio.wait_for(reopen(), 15))
    assert texts(completed) == texts(second.completed)
    assert len(completed.runs) == 2
    assert counts(tmp_path) == finished


def test_a_reporting_tool_does_not_read_the_history_per_report(tmp_path, monkeypatch):
    """The run's own watch reads the conversation when it attaches and for
    the result, not for each commit: a tool reporting for minutes would
    otherwise read a long history several times a second."""
    from tool_support import Keyed

    from pipy_harness.native.durable import completed_projection

    class Reporting(Keyed):
        def invoke(self, request, context):
            for step in range(4):
                context.report_details({"step": step})
                time.sleep(0.25)
            return super().invoke(request, context)

    progress, reads = [], []
    relevant, capture = completed_projection._relevant, completed_projection.capture

    def counted(storage, cid):
        reads.append(cid)
        return capture(storage, cid)

    def seen(publication, cid):
        for change in publication.changes:
            if isinstance(change, DocumentCommitChange):
                progress.append(change.record.to_tree()["kind"] == "pi.tool.progress")
        return relevant(publication, cid)

    monkeypatch.setattr(completed_projection, "capture", counted)
    monkeypatch.setattr(completed_projection, "_relevant", seen)
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, CountedWire(tmp_path)),
        tools=tools(tmp_path, port_type=Reporting),
    ) as session:
        session.submit("first")
        result = session.resume()
    assert result.status == "terminal"
    assert texts(result.completed)[-1] == "done"
    assert sum(progress) >= 4
    assert len(reads) == 2


def test_sync_start_killed_in_tool_then_async_reopen_finishes(tmp_path):
    """The crash cut on the sync side: the async reopen finishes the run."""
    before = _kill(SYNC_PROGRAM, tmp_path, "effect")
    authority = interrupted_authority(tmp_path, "effect")
    with Child(REOPEN, str(tmp_path), SUPPORT, "effect", home=tmp_path) as child:
        result = child.expect("reopened")
        assert result["before"] == before["counts"]
        assert result["counts"]["calls"] == 2
        assert result["counts"]["applications"] == 2
        assert child.wait() == 0
        child.wait_stdout_eof()
    assert_interrupted_recovery(tmp_path, authority)
    assert loop_threads() == []


def test_close_while_another_thread_runs_joins_the_run(tmp_path):
    wire = Wire()
    wire.release.clear()
    path = tmp_path / "product.sqlite"
    session = create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    )
    session.submit("first")
    outcome = []

    def run():
        try:
            outcome.append(session.resume().status)
        except DurableProductError as error:
            outcome.append(error.code)

    runner = threading.Thread(target=run)
    runner.start()
    assert wire.entered.wait(10)
    closer = threading.Thread(target=session.close)
    closer.start()
    # Close joins the run's real provider call; it cannot finish before it.
    closer.join(0.2)
    assert closer.is_alive()
    wire.release.set()
    closer.join(15)
    runner.join(15)
    assert not closer.is_alive() and not runner.is_alive()
    assert outcome in (["terminal"], ["closed"])
    assert loop_threads() == []
    with pytest.raises(DurableProductError) as refused:
        session.submit("late")
    assert refused.value.code == "closed"


def _block_drain(session, entered):
    """Make the facade's watch drain wait until the watch ends."""
    from pipy_harness.native.durable.completed_projection import ProjectionClosed

    watch = session._watch
    assert watch is not None

    async def drain():
        entered.set()
        raise ProjectionClosed(await watch.wait_closed())

    watch.drain = drain
    return watch


def test_completed_refuses_closed_when_close_ends_its_watch(tmp_path):
    wire = Wire()
    session = create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
    )
    session.completed()
    entered = threading.Event()
    _block_drain(session, entered)
    outcome = []

    def read():
        try:
            session.completed()
        except Exception as error:  # noqa: BLE001 - the type is the assertion
            outcome.append(error)

    reader = threading.Thread(target=read)
    reader.start()
    assert entered.wait(10)
    session.close()
    reader.join(15)
    assert not reader.is_alive()
    assert [type(e) for e in outcome] == [DurableProductError]
    assert outcome[0].code == "closed"


def test_completed_reattaches_after_its_watch_ended(tmp_path):
    wire = Wire()
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
    ) as session:
        session.completed()
        watch = _block_drain(session, threading.Event())
        session._owner.loop.call_soon_threadsafe(watch.stop)
        with pytest.raises(DurableProductError) as ended:
            session.completed()
        assert ended.value.code == "unavailable"
        session.submit("first")
        session.resume()
        assert texts(session.completed()) == ["first", "done"]
        assert session._watch is not watch


def test_interrupted_close_still_joins_the_running_work(tmp_path):
    wire = Wire()
    wire.release.clear()
    session = create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
    )
    session.submit("first")
    outcome = []

    def run():
        try:
            outcome.append(session.resume().status)
        except DurableProductError as error:
            outcome.append(error.code)

    runner = threading.Thread(target=run)
    runner.start()
    assert wire.entered.wait(10)
    main = threading.main_thread().ident
    assert threading.current_thread().ident == main

    def interrupt_then_release():
        signal.pthread_kill(main, signal.SIGINT)
        threading.Event().wait(0.3)
        wire.release.set()

    helper = threading.Timer(0.2, interrupt_then_release)
    helper.start()
    with pytest.raises(KeyboardInterrupt):
        session.close()
    # The interrupt was raised only after close joined the provider call.
    assert wire.release.is_set()
    helper.join(15)
    runner.join(15)
    assert not runner.is_alive()
    assert outcome in (["terminal"], ["closed"])
    assert loop_threads() == []


def test_completed_reports_a_refused_attach_as_a_product_error(tmp_path):
    from pipy_harness.native.durable.completed_projection import ProjectionClosed

    wire = Wire()
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
    ) as session:
        attach = session._product.observe_completed

        async def ended():
            raise ProjectionClosed("ended")

        session._product.observe_completed = ended
        with pytest.raises(DurableProductError) as refused:
            session.completed()
        assert refused.value.code == "unavailable"
        session._product.observe_completed = attach
        assert texts(session.completed()) == []


@pytest.mark.parametrize(
    "control",
    [
        "inject",
        "abort_retry",
    ],
)
def test_unsupported_controls_refuse_like_the_async_session(tmp_path, control):
    wire = Wire()
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
    ) as session:
        with pytest.raises(UnsupportedDurableCapability):
            getattr(session, control)("x")
        assert texts(session.completed()) == []


def test_compact_waits_for_the_outcome_like_the_async_session(tmp_path):
    """DE29h: the facade's ``compact`` blocks until the compaction is
    terminal and returns the async session's ``DurableCompaction``."""
    from compaction_task_support import MANUAL, Both, text
    from test_inbox_boundaries import Script

    from pipy_harness.sdk import DurableCompaction, HarnessSettings

    wire = Both(Script())
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
        settings=HarnessSettings(compaction=MANUAL),
    ) as session:
        for label in ("1", "2", "3"):
            session.submit(text(f"u{label}", 100))
            session.resume()
        result = session.compact("keep it")
        assert type(result) is DurableCompaction
        assert result.status == "completed" and result.submission_id is not None
    assert len(wire.summarizer.calls) == 1
