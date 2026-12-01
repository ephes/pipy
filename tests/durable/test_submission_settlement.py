"""DE19d: failed runs settle their inputs, record runFailure and apply afterFailedRun.

Pi durable v1.5.0 (f9a26365): live.ts#endRun, generation.ts#endFailedRun,
inbox.ts#withdrawQueuedInputs, harness-run-failure.test.ts ("records a model
error with its text, and a later run clears it", "records an abort", "keeps the
failure while a run continues the queue in the same commit"),
harness-failed-run-inbox.test.ts ("stay queued by default", "start the next
run with continue", "place queued writes, and keep them with withdraw",
"settle unanswered with run_failed with withdraw").
"""

import asyncio
import time

import pytest
from generation_support import SPEC, JsonResponse
from test_inbox_boundaries import (
    Script,
    queue,
    reopened_twice,
    run_held,
    state,
    user,
)
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile, tools
from test_submission_inbox import withdraw

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.inspection_read import tasks
from pipy_harness.sdk import DurableProviderProfile

ERROR = "OpenAI API request failed with HTTP status 400."


class Failing(Script):
    """A Script whose listed requests fail for good (HTTP 400)."""

    def __init__(self, fail_at=(0,), **kwargs):
        super().__init__(**kwargs)
        self.fail_at = set(fail_at)

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        if len(self.bodies) - 1 in self.fail_at:
            return JsonResponse(400, {"error": {"message": "Invalid request"}})
        return response


def failure(seen, first, reason, detail=None):
    expected = {
        "taskId": first.generation_task_id,
        "inputs": [first.submission_id],
        "reason": reason,
        "first": first.entry_id,
    }
    if detail is not None:
        expected["detail"] = detail
    return expected


def settled(row, reason, detail=None):
    expected = {"status": "unanswered", "reason": reason}
    if detail is not None:
        expected["detail"] = detail
    return {k: row.get(k) for k in ("status", "reason", "detail")} == {
        "detail": None,
        **expected,
    }


def test_model_error_ends_the_run_and_new_input_progresses(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first = await p.submit("first")
            result = await p.resume()
            assert (result.status, result.inspection.outcome) == ("terminal", "failed")
            assert await p._run_unanswered(result.task_id) == "model_error"
            seen = await state(p)
        gen = first.generation_task_id
        assert settled(seen["submissions"][first.submission_id], "model_error", ERROR)
        assert seen["runs"][gen]["active"] is False
        assert seen["live"]["runFailure"] == failure(seen, first, "model_error", ERROR)
        assert await reopened_twice(path, {}) == seen
        good = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, good), tools={}
        ) as p:
            second = await p.submit("second")
            # The commit that starts the next run removes the failure.
            assert "runFailure" not in (await state(p))["live"]
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            assert await p._run_unanswered(result.task_id) is None
            seen = await state(p)
        assert result.task_id == second.generation_task_id
        assert seen["submissions"][second.submission_id]["status"] == "done"
        assert len(good.bodies) == 1 and len(wire.bodies) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))


async def fail_with_queue(p, wire, policy):
    p._after_failed_run = policy
    first = await p.submit("first")

    async def enqueue():
        return [
            await queue(p, "followUp", "f1"),
            await queue(p, "write", {"kind": "note", "model": [user("w1")]}),
        ]

    queued, result = await run_held(p, wire, enqueue)
    return first, queued, result


@pytest.mark.parametrize("policy", ["keep", "continue", "withdraw"])
def test_after_failed_run_policy(tmp_path, stores, policy):  # noqa: F811
    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first, (f1, w1), result = await fail_with_queue(p, wire, policy)
            seen = await state(p)
            gen = first.generation_task_id
            old = seen["submissions"][first.submission_id]
            assert settled(old, "model_error", ERROR)
            assert seen["live"]["runFailure"] == failure(
                seen, first, "model_error", ERROR
            )
            if policy == "continue":
                # The failure commit applied the final boundary: the write and
                # the follow-up start the next run, which keeps the failure.
                (successor,) = (g for g in seen["runs"] if g != gen)
                assert result.task_id == successor
                assert result.inspection.outcome == "completed"
                run = seen["runs"][successor]
                assert run["inputs"] == [f1]
                assert run["first"] == seen["submissions"][w1]["entry"]
                assert seen["submissions"][f1]["status"] == "done"
                assert seen["submissions"][w1]["status"] == "done"
                assert seen["items"] == [] and len(wire.bodies) == 2
                assert await withdraw(p, f1) == "settled"
            elif policy == "withdraw":
                assert result.task_id == gen and len(wire.bodies) == 1
                assert settled(seen["submissions"][f1], "run_failed")
                assert seen["submissions"][w1]["status"] == "queued"
                assert [i["id"] for i in seen["items"]] == [w1]
            else:
                assert result.task_id == gen and len(wire.bodies) == 1
                assert seen["submissions"][f1]["status"] == "queued"
                assert [i["id"] for i in seen["items"]] == [f1, w1]
                # Resume without new input runs nothing: keep waits for input.
                again = await p.resume()
                assert again.task_id == gen and len(wire.bodies) == 1
                # The next input queues behind the kept items, as in Pi.
                nxt = await p.submit("next")
                assert (nxt.entry_id, nxt.generation_task_id) == (None, None)
                after = await state(p)
                assert after["submissions"][nxt.submission_id]["status"] == "queued"
                assert after["submissions"][f1]["status"] == "placed"
                assert "runFailure" not in after["live"]
                final = await p.resume()
                assert final.inspection.outcome == "completed"
                seen = await state(p)
                assert all(
                    seen["submissions"][sid]["status"] == "done"
                    for sid in (f1, w1, nxt.submission_id)
                )
                assert wire.texts(1)[-2:] == [("user", "w1"), ("user", "f1")]
                assert wire.texts(2)[-1] == ("user", "next")
                assert len(wire.bodies) == 3
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


def _failure_commit(target):
    def matches(writes):
        for write in writes:
            value = write.to_tree()
            if value["type"] == "submission" and value["value"]["id"] == target:
                return value["value"]["status"] == "unanswered"
        return False

    return matches


@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_either_side_of_the_failure_commit(tmp_path, stores, cut):  # noqa: F811
    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        p = await create(path, wire)
        p._after_failed_run = "continue"
        first = await p.submit("first")
        storage = stores[str(path)]
        fired = []
        matches = _failure_commit(first.submission_id)

        async def enqueue():
            found = await queue(p, "followUp", "f1")

            def stop(writes):
                if not fired and matches(writes):
                    fired.append(True)
                    raise RuntimeError("cut failure")

            storage.cut_writes(cut, stop)
            return found

        try:
            f1, _ = await run_held(p, wire, enqueue)
        except Exception:  # noqa: BLE001 - the cut fails the Session
            f1 = None
        finally:
            try:
                await p.close()
            except Exception:  # noqa: BLE001 - the failed Session reports on close
                pass
        assert fired
        seen = await reopened_twice(path, {})
        (f1,) = (i for i in seen["submissions"] if i != first.submission_id)
        gen = first.generation_task_id
        if cut == "before":
            assert seen["submissions"][first.submission_id]["status"] == "placed"
            assert seen["runs"][gen]["active"] is True
            assert seen["submissions"][f1]["status"] == "queued"
            assert seen["live"] is None
        else:
            assert settled(
                seen["submissions"][first.submission_id], "model_error", ERROR
            )
            assert seen["submissions"][f1]["status"] == "placed"
            assert seen["latest"] == seen["submissions"][f1]["runId"] != gen
            assert seen["live"]["runFailure"]["reason"] == "model_error"
        assert len(wire.bodies) == 1
        replay = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, replay), tools={}
        ) as reopened:
            reopened._after_failed_run = "continue"
            result = await reopened.resume()
            seen = await state(reopened)
        assert result.inspection.outcome == "completed"
        assert settled(seen["submissions"][first.submission_id], "model_error", ERROR)
        assert seen["submissions"][f1]["status"] == "done"
        assert seen["live"]["runFailure"] == failure(seen, first, "model_error", ERROR)
        # The failed request is settled from its receipt, never requested again.
        assert len(replay.bodies) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_the_failure_commit(tmp_path, cut):
    import signal
    import sqlite3
    import subprocess
    import sys
    from contextlib import closing
    from pathlib import Path

    path = tmp_path / "session.sqlite"
    program = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_submission_settlement import Failing
from test_initial_submission_identity import create
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    product = await create(Path(sys.argv[2]), Failing())
    first = await product.submit("first")
    def stop(db):
        row = db.execute(
            f"SELECT status FROM {TABLES['submissions']} WHERE id = ?",
            (first.submission_id,),
        ).fetchone()
        if row is None or row[0] != "unanswered":
            return
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
    await product.resume()
asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=30,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    async def exercise():
        seen = await reopened_twice(path, {})
        (first,) = seen["submissions"]
        (gen,) = seen["runs"]
        if cut == "before":
            assert seen["submissions"][first]["status"] == "placed"
            assert seen["runs"][gen]["active"] is True
        else:
            assert settled(seen["submissions"][first], "model_error", ERROR)
            assert seen["runs"][gen]["active"] is False
        wire = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            result = await p.resume()
            assert await p._run_unanswered(result.task_id) == "model_error"
            seen = await state(p)
            assert settled(seen["submissions"][first], "model_error", ERROR)
            assert seen["live"]["runFailure"]["inputs"] == [first]
            assert len(wire.bodies) == 0
            second = await p.submit("second")
            result = await p.resume()
            assert result.task_id == second.generation_task_id
            assert result.inspection.outcome == "completed"
        assert len(wire.bodies) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))


def _generation_row(path, change):
    """Rewrite the generation's committed record through a real Session."""
    from pipy_harness.native.durable.records import task
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:

        def commit(tx):
            (row,) = tasks(session._owner.storage)
            row = tx.task(row["id"]).to_tree()
            change(row)
            task(row)
            tx.set_task(row)

        session.commit(commit)
    finally:
        session.close()


def test_restart_limit_ends_the_run_and_withdraws_queued_inputs(tmp_path):
    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first = await p.submit("first")
            f1 = await queue(p, "followUp", "f1")
            w1 = await queue(p, "write", {"kind": "note", "model": [user("w1")]})
        await asyncio.to_thread(
            _generation_row, path, lambda row: row.update(restarts=5)
        )
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            p._after_failed_run = "withdraw"
            result = await p.resume()
            seen = await state(p)
            reason = await p._run_unanswered(result.task_id)
        text = "The generation was interrupted 5 times in a row in its prepare phase"
        assert result.inspection.outcome == "failed"
        assert reason == "restart_limit"
        assert settled(seen["submissions"][first.submission_id], "restart_limit", text)
        assert seen["live"]["runFailure"] == failure(seen, first, "restart_limit", text)
        assert settled(seen["submissions"][f1], "run_failed")
        assert seen["submissions"][w1]["status"] == "queued"
        assert len(wire.bodies) == 0
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_interrupted_ending_continues_with_queued_input(tmp_path, stores):  # noqa: F811
    def no_retry(wire):
        return DurableProviderProfile(
            SPEC,
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=wire,
            retry=GenerationRetry(False, 0, 0),
        )

    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        p = await api.create_durable_product_session(
            path, workspace=tmp_path, profile=no_retry(wire), tools={}
        )
        first = await p.submit("first")
        storage = stores[str(path)]

        async def enqueue():
            found = await queue(p, "followUp", "f1")

            def stop(_writes):
                raise RuntimeError("host died while the model was answering")

            storage.cut_writes("before", stop)
            return found

        try:
            await run_held(p, wire, enqueue)
        except Exception:  # noqa: BLE001 - the cut fails the Session
            pass
        finally:
            try:
                await p.close()
            except Exception:  # noqa: BLE001 - the failed Session reports on close
                pass
        replay = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=no_retry(replay), tools={}
        ) as p:
            p._after_failed_run = "continue"
            result = await p.resume()
            seen = await state(p)
        text = "The host stopped while the model was answering, on attempt 1"
        assert settled(seen["submissions"][first.submission_id], "interrupted", text)
        assert seen["live"]["runFailure"] == failure(seen, first, "interrupted", text)
        (f1,) = (i for i in seen["submissions"] if i != first.submission_id)
        assert seen["submissions"][f1]["status"] == "done"
        assert result.task_id == seen["submissions"][f1]["runId"]
        assert len(replay.bodies) == 1
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_generation_abort_ends_the_run_and_leaves_the_inbox(tmp_path, stores):  # noqa: F811
    """Pi's abort handler ends the run ``aborted``; aborting a generation alone
    leaves the inbox (conversation scope withdrawal: test_abort_queued_inbox)."""

    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first = await p.submit("first")
            wire.gate.clear()
            running = asyncio.create_task(p.resume())
            gen = first.generation_task_id
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                f1 = await queue(p, "followUp", "f1")
                w1 = await queue(p, "write", {"kind": "note", "model": [user("w1")]})
                aborting = asyncio.create_task(p._scheduler.aabort_leaf(gen))
                deadline = time.monotonic() + 5

                def marked():
                    rows = tasks(p._session._owner.storage)
                    return next(r for r in rows if r["id"] == gen)["abortRequested"]

                while not await p._read(marked):
                    assert time.monotonic() < deadline
                    await asyncio.sleep(0.01)
            finally:
                wire.gate.set()
            assert await aborting in ("marked", "terminal")
            # The resume that was running reports the abort mark as held and
            # pauses; dispatch runs the abort handler (the product has no
            # public abort yet).
            assert (await running).status == "held"
            p._scheduler.resume()
            deadline = time.monotonic() + 5
            while (await state(p))["tasks"][gen] != "terminal":
                assert time.monotonic() < deadline
                await asyncio.sleep(0.01)
            await p._scheduler.apause()
            # The next resume keeps the queue: an abort is no afterFailedRun ending.
            result = await p.resume()
            seen = await state(p)
            reason = await p._run_unanswered(result.task_id)
        assert result.task_id == gen
        assert result.inspection.outcome == "aborted"
        assert reason == "aborted"
        assert settled(seen["submissions"][first.submission_id], "aborted")
        assert seen["live"]["runFailure"] == failure(seen, first, "aborted")
        assert seen["submissions"][f1]["status"] == "queued"
        assert seen["submissions"][w1]["status"] == "queued"
        assert [i["id"] for i in seen["items"]] == [f1, w1]
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_faulted_generation_ends_its_run(tmp_path, monkeypatch):
    from pipy_harness.native.durable import generation

    async def broken(*_args):
        raise RuntimeError("phase bug")

    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first = await p.submit("first")
            monkeypatch.setattr(generation._Generation, "prepare", broken)
            result = await p.resume()
            seen = await state(p)
            (row,) = await p._read(lambda: tasks(p._session._owner.storage))
            reason = await p._run_unanswered(result.task_id)
        assert result.inspection.outcome == "faulted"
        message = row["state"]["outcome"]["error"]["message"]
        assert settled(seen["submissions"][first.submission_id], "faulted", message)
        assert seen["live"]["runFailure"] == failure(seen, first, "faulted", message)
        assert reason == "faulted"
        assert len(wire.bodies) == 0

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_cli_does_not_report_a_reset_ended_run_as_success(tmp_path):
    from pipy_harness.durable_cli import run_exit_code

    registry = tools(tmp_path)

    async def exercise():
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            await p.submit("first")

            async def enqueue():
                return await queue(p, "write", {"kind": "reset", "head": "self"})

            _, result = await run_held(p, wire, enqueue)
            reason = await p._run_unanswered(result.task_id)
        # The generation completed with the tool-calling assistant, as in Pi,
        # but the run's input was never answered.
        assert result.inspection.outcome == "completed"
        assert reason == "reset"
        assert run_exit_code(result, reason) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_answered_run_reports_success(tmp_path):
    from pipy_harness.durable_cli import run_exit_code

    async def exercise():
        async with await create(tmp_path / "s.sqlite", Script()) as p:
            await p.submit("first")
            result = await p.resume()
            reason = await p._run_unanswered(result.task_id)
        assert reason is None
        assert run_exit_code(result, reason) == 0

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_withheld_continue_boundary_keeps_the_failure(tmp_path, monkeypatch):
    """A failure under ``continue`` whose boundary was withheld (a narrowed
    recovery catalog) runs it at the next resume and keeps runFailure."""
    from pipy_harness.native.durable import generation

    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            with monkeypatch.context() as patch:
                patch.setattr(
                    generation._Generation, "_consumes_inbox", lambda _self: False
                )
                first, (f1, w1), result = await fail_with_queue(p, wire, "continue")
            seen = await state(p)
            assert result.task_id == first.generation_task_id
            assert seen["submissions"][f1]["status"] == "queued"
            result = await p.resume()
            seen = await state(p)
        assert result.task_id == seen["submissions"][f1]["runId"]
        assert seen["submissions"][f1]["status"] == "done"
        assert seen["submissions"][w1]["status"] == "done"
        assert seen["live"]["runFailure"] == failure(seen, first, "model_error", ERROR)
        assert len(wire.bodies) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_faulted_abort_handler_ends_the_run(tmp_path, monkeypatch):
    from pipy_harness.native.durable import generation

    async def broken(*_args):
        raise RuntimeError("abort bug")

    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            first = await p.submit("first")
            gen = first.generation_task_id
            monkeypatch.setattr(generation._Generation, "abort", broken)
            wire.gate.clear()
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                aborting = asyncio.create_task(p._scheduler.aabort_leaf(gen))
                deadline = time.monotonic() + 5
                while not (await state(p))["tasks"] or not await p._read(
                    lambda: next(
                        r for r in tasks(p._session._owner.storage) if r["id"] == gen
                    )["abortRequested"]
                ):
                    assert time.monotonic() < deadline
                    await asyncio.sleep(0.01)
            finally:
                wire.gate.set()
            await aborting
            assert (await running).status == "held"
            p._scheduler.resume()
            while (await state(p))["tasks"][gen] != "terminal":
                assert time.monotonic() < deadline + 5
                await asyncio.sleep(0.01)
            await p._scheduler.apause()
            seen = await state(p)
            (row,) = await p._read(lambda: tasks(p._session._owner.storage))
        assert row["state"]["outcome"]["status"] == "faulted"
        message = row["state"]["outcome"]["error"]["message"]
        assert settled(seen["submissions"][first.submission_id], "faulted", message)
        assert seen["live"]["runFailure"] == failure(seen, first, "faulted", message)

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_open_settles_a_run_failed_before_de19d(tmp_path, stores, monkeypatch):  # noqa: F811
    """A store whose generation failed before DE19d kept its run active and
    its input placed; opening it ends the run from the committed outcome."""
    from pipy_harness.native.durable import submissions

    async def legacy(*_args, **_kwargs):
        return None

    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first = await p.submit("first")
            f1 = await queue(p, "followUp", "f1")
            with monkeypatch.context() as patch:
                patch.setattr(submissions, "end_failed_run", legacy)
                await p.resume()
            seen = await state(p)
        gen = first.generation_task_id
        assert seen["runs"][gen]["active"] is True
        assert seen["submissions"][first.submission_id]["status"] == "placed"
        repaired = await reopened_twice(path, {})
        assert repaired["runs"][gen]["active"] is False
        row = repaired["submissions"][first.submission_id]
        assert settled(row, "model_error", ERROR)
        assert repaired["live"]["runFailure"] == failure(
            repaired, first, "model_error", ERROR
        )
        assert repaired["submissions"][f1]["status"] == "queued"
        good = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, good), tools={}
        ) as p:
            nxt = await p.submit("next")
            result = await p.resume()
            seen = await state(p)
        assert result.inspection.outcome == "completed"
        assert seen["submissions"][f1]["status"] == "done"
        assert seen["submissions"][nxt.submission_id]["status"] == "done"

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_later_deferred_boundary_drops_an_earlier_failure(tmp_path, monkeypatch):
    """Only the latest run's withheld continue boundary keeps its failure."""
    from pipy_harness.native.durable import generation

    async def exercise():
        wire = Failing()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            p._after_failed_run = "continue"
            first = await p.submit("first")
            with monkeypatch.context() as patch:
                patch.setattr(
                    generation._Generation, "_consumes_inbox", lambda _self: False
                )

                async def enqueue():
                    return [
                        await queue(p, "followUp", "f1"),
                        await queue(p, "followUp", "f2"),
                    ]

                (f1, f2), _ = await run_held(p, wire, enqueue)
                # The withheld continue boundary runs f1; its answer withholds
                # the next boundary too.
                await p.resume()
                seen = await state(p)
                assert seen["submissions"][f1]["status"] == "done"
                assert seen["submissions"][f2]["status"] == "queued"
                assert seen["live"]["runFailure"]["taskId"] == (
                    first.generation_task_id
                )
            result = await p.resume()
            seen = await state(p)
        assert result.task_id == seen["submissions"][f2]["runId"]
        assert seen["submissions"][f2]["status"] == "done"
        assert "runFailure" not in seen["live"]

    asyncio.run(asyncio.wait_for(exercise(), 30))
