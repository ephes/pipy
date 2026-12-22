"""Busy product admission on both sides of the run and SQLite commit boundaries."""

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from generation_support import Wire
from test_durable_rpc import Client, TextWire, profile
from test_initial_submission_identity import create, stores  # noqa: F401
from test_submission_inbox import snapshot
from test_sync_product_session import texts

from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import (
    DurableProductError,
    create_durable_sync_session,
    open_durable_product_session,
)


@pytest.mark.parametrize(
    ("command", "mode"), [("steer", "steer"), ("follow_up", "followUp")]
)
@pytest.mark.usefixtures("stores")
def test_control_replays_before_idle_and_places_once(tmp_path, command, mode):
    async def run():
        wire = Wire()
        path = tmp_path / "product.sqlite"
        async with await create(path, wire) as product:
            control = getattr(product, command)
            with pytest.raises(DurableProductError, match="idle"):
                await control("too early", request_id="q")
            await product.submit("first")
            wire.release.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 5)
                queued, duplicate = await asyncio.gather(
                    control("second", request_id="q"), control("second", request_id="q")
                )
                assert duplicate == queued and queued.entry_id is None
                items, rows = await snapshot(product)
                assert items == [
                    {"id": queued.submission_id, "mode": mode, "content": "second"}
                ]
                assert rows[queued.submission_id]["status"] == "queued"
            finally:
                wire.release.set()
                await running
            assert texts(running.result().completed) == [
                "first",
                "done",
                "second",
                "done",
            ]
        async with await open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            replay = await getattr(reopened, command)("replacement", request_id="q")
            assert replay.submission_id == queued.submission_id
            assert (await reopened.submission_status(replay.submission_id)).to_tree()[
                "status"
            ] == "done"
            with pytest.raises(DurableProductError, match="idle"):
                await getattr(reopened, command)("late")
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(run(), 25))


def arm_cut(wire, cut):
    assert wire.entered.wait(5)
    if cut:

        def stop(db):
            if db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] != 2:
                return
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")

        setattr(sqlite, "_" + cut + "_commit", stop)


def exercise_interface(root, surface, command, cut=None):
    """Use a blocked provider so only the admission can reach the armed cut."""
    wire = Wire()
    wire.release.clear()

    if surface == "rpc":
        rpc = Client(root, wire)

        def send(key):
            fields = {"streamingBehavior": "steer"} if command == "prompt" else {}
            rpc.send({"id": key, "type": command, "message": "second", **fields})
            return rpc.response(key)

        try:
            rpc.send({"id": "bad", "type": command, "message": ""})
            assert rpc.response("bad")["error"] == (
                "prompt requires a non-empty message"
                if command == "prompt"
                else "invalid_request"
            )
            if command != "prompt":
                assert send("idle")["error"] == "idle"
            rpc.send({"id": "p", "type": "prompt", "message": "first"})
            assert rpc.response("p")["success"]
            arm_cut(wire, cut)
            response = send("q")
            assert response["success"] and response["data"]["disposition"] == "queued"
            rpc.send({"id": "count", "type": "get_state"})
            assert rpc.response("count")["data"]["pendingMessageCount"] == 1
        finally:
            wire.release.set()
            assert rpc.close() == 0
        assert [r["type"] for r in rpc.seen].count("agent_end") == 2
        assert not rpc.errors.read_text()
    else:
        with create_durable_sync_session(
            root / "product.sqlite",
            workspace=root,
            profile=profile(root, wire),
            tools={},
        ) as session:
            control = getattr(session, "submit" if command == "prompt" else command)
            if command != "prompt":
                with pytest.raises(DurableProductError, match="invalid_request"):
                    control("")
                with pytest.raises(DurableProductError, match="idle"):
                    control("late")
            session.submit("first")
            runner = threading.Thread(target=session.resume)
            runner.start()
            try:
                arm_cut(wire, cut)
                if surface == "host":

                    async def host(tx):
                        receipt = await tx.submit("second", request_id="q")
                        (await tx.document("batch"))["input"] = receipt.submission_id
                        return receipt

                    receipt = session.commit(host)
                else:
                    receipt = control("second", request_id="q")
                assert (
                    session.submission_status(receipt.submission_id).to_tree()["status"]
                    == "queued"
                )
            finally:
                wire.release.set()
                runner.join(15)
                assert not runner.is_alive()
    assert len(wire.calls) == 2


@pytest.mark.parametrize("surface", ["rpc", "sync"])
@pytest.mark.parametrize("command", ["steer", "follow_up", "prompt"])
def test_busy_and_idle_at_public_interface(tmp_path, surface, command):
    exercise_interface(tmp_path, surface, command)


@pytest.mark.parametrize(
    ("surface", "command"),
    [
        *(
            (surface, command)
            for surface in ("rpc", "sync")
            for command in ("steer", "follow_up", "prompt")
        ),
        ("host", "prompt"),
    ],
)
@pytest.mark.parametrize("cut", ["before", "after"])
def test_sigkill_at_control_commit(tmp_path, surface, command, cut):
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_busy_inputs import exercise_interface
exercise_interface(Path(sys.argv[2]), *sys.argv[3:])
""",
            str(Path(__file__).parent),
            str(tmp_path),
            surface,
            command,
            cut,
        ],
        timeout=30,
        check=False,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert child.returncode == -signal.SIGKILL

    async def recover():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            items, rows = await snapshot(product)
            assert len(items) == int(cut == "after")
            assert len(rows) == 1 + len(items)
            if surface == "host":
                from test_host_commit import host_doc

                assert host_doc(product, "batch") == (
                    {"input": items[0]["id"]} if items else None
                )
            receipt = await getattr(
                product, "submit" if command == "prompt" else command
            )("retried", request_id="q")
            queued, _ = await snapshot(product)
            assert queued == [
                {
                    "id": receipt.submission_id,
                    "mode": "steer"
                    if command == "steer"
                    or (command == "prompt" and surface == "rpc" and cut == "after")
                    else "followUp",
                    "content": "second" if cut == "after" else "retried",
                }
            ]
            result = await product.resume()
            assert texts(result.completed) == [
                "first",
                "done",
                queued[0]["content"],
                "done",
            ]
            assert (await product.submission_status(receipt.submission_id)).to_tree()[
                "status"
            ] == "done"

    asyncio.run(asyncio.wait_for(recover(), 20))


def test_tool_boundary_and_successor_project_the_committed_inputs(tmp_path):
    from test_inbox_boundaries import Script, run_held
    from test_product_session import tools

    from pipy_harness.native.durable.event_projection import _facts
    from pipy_harness.sdk import create_durable_product_session

    async def run():
        wire = Script(tool_at={0})
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
        ) as product:
            await product.submit("first")

            async def queue_inputs():
                await product.steer("during")
                await product.follow_up("later")
                await product.steer("with later")

            _, result = await run_held(product, wire, queue_inputs)
            facts, _, _ = _facts(result.completed)
            events = [type(e).__name__ for _, _, batch in facts for e in batch]
            assert (
                events.count("AgentRunStarted")
                == events.count("AgentRunCompleted")
                == 2
            )
            assert events.count("TurnStarted") == events.count("TurnCompleted") == 3
            assert texts(result.completed).count("during") == 1
            assert wire.texts(1)[-1] == ("user", "during")
            assert wire.texts(2)[-2:] == [("user", "later"), ("user", "with later")]

    asyncio.run(asyncio.wait_for(run(), 25))


@pytest.mark.usefixtures("stores")
def test_host_busy_admission_rolls_back_with_callback_and_replays(tmp_path):
    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")

            async def rolled_back(tx):
                await tx.submit("rolled back", request_id="q")
                raise LookupError("roll back")

            with pytest.raises(LookupError):
                await product.commit(rolled_back)
            assert (await snapshot(product))[0] == []
            queued = await product.commit(
                lambda tx: tx.submit("second", request_id="q", when_busy="steer")
            )
            duplicate = await product.submit(
                "duplicate", request_id="q", when_busy="reject"
            )
            assert duplicate == queued
            assert (await snapshot(product))[0] == [
                {"id": queued.submission_id, "mode": "steer", "content": "second"}
            ]
            assert texts((await product.resume()).completed) == [
                "first",
                "done",
                "second",
                "done",
            ]

    asyncio.run(asyncio.wait_for(run(), 20))


@pytest.mark.usefixtures("stores")
def test_idle_submit_waits_for_finishing_resume_then_needs_its_own(
    tmp_path, monkeypatch
):
    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")
            settled, attempted, release = (
                asyncio.Event(),
                asyncio.Event(),
                asyncio.Event(),
            )
            run_once = product._run
            admit = product._admit

            async def finishing(*args, **kwargs):
                result = await run_once(*args, **kwargs)
                settled.set()
                await release.wait()
                return result

            async def observe(draft, **kwargs):
                try:
                    return await admit(draft, **kwargs)
                finally:
                    attempted.set()

            monkeypatch.setattr(product, "_run", finishing)
            previous = asyncio.create_task(product.resume())
            try:
                await settled.wait()
                monkeypatch.setattr(product, "_admit", observe)
                next_input = asyncio.create_task(product.submit("second"))
                await attempted.wait()
                assert not next_input.done()
                assert len((await snapshot(product))[1]) == 1
            finally:
                release.set()
            assert texts((await previous).completed) == ["first", "done"]
            receipt = await next_input
            assert (await product.submission_status(receipt.submission_id)).to_tree()[
                "status"
            ] == "placed"
            assert len(wire.calls) == 1
            assert texts((await product.resume()).completed) == [
                "first",
                "done",
                "second",
                "done",
            ]

    asyncio.run(asyncio.wait_for(run(), 20))


@pytest.mark.usefixtures("stores")
def test_concurrent_busy_submissions_each_queue_on_the_session_line(tmp_path):
    """Pi ``admitSubmission`` serializes on the Session line: two inputs with
    distinct keys beside a running resume both queue, none refuses ``busy``."""

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")
            wire.release.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 5)
                a, b, c = await asyncio.wait_for(
                    asyncio.gather(
                        product.submit("a", request_id="a"),
                        product.submit("b", request_id="b", when_idle="reject"),
                        product.submit("c"),
                    ),
                    10,
                )
                assert {a.generation_task_id, b.generation_task_id} == {None}
                assert c.generation_task_id is None
                items, _rows = await snapshot(product)
                assert [i["content"] for i in items] == ["a", "b", "c"]
            finally:
                wire.release.set()
                await running
            assert texts(running.result().completed)[:2] == ["first", "done"]
            for receipt in (a, b, c):
                status = await product.submission_status(receipt.submission_id)
                assert status.to_tree()["status"] == "done"

    asyncio.run(asyncio.wait_for(run(), 25))


@pytest.mark.usefixtures("stores")
def test_idle_steer_policy_does_not_jump_kept_follow_ups(tmp_path):
    """Idle behind items a failed run kept, ``when_busy`` does not apply: the
    new input follows them (Pi idle admission queues a follow-up)."""
    from test_inbox_boundaries import run_held
    from test_submission_settlement import Failing

    async def run():
        wire = Failing()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            product._config.after_failed_run = "keep"
            await product.submit("first")

            async def enqueue():
                return [
                    await product.submit("f1", request_id="f1"),
                    await product.submit("f2", request_id="f2"),
                ]

            (f1, f2), _ = await run_held(product, wire, enqueue)
            items, _rows = await snapshot(product)
            assert [i["content"] for i in items] == ["f1", "f2"]
            new = await product.submit("new", when_busy="steer")
            assert (new.entry_id, new.generation_task_id) == (None, None)
            items, _rows = await snapshot(product)
            assert [(i["content"], i["mode"]) for i in items] == [
                ("f2", "followUp"),
                ("new", "followUp"),
            ]
            assert (await product.resume()).inspection.outcome == "completed"
            users = [
                text
                for n in range(1, len(wire.bodies))
                for role, text in wire.texts(n)[-1:]
                if role == "user"
            ]
            assert users == ["f1", "f2", "new"]
            for receipt in (f1, f2, new):
                status = await product.submission_status(receipt.submission_id)
                assert status.to_tree()["status"] == "done"

    asyncio.run(asyncio.wait_for(run(), 25))


@pytest.mark.usefixtures("stores")
def test_concurrent_inputs_before_the_first_resume_start_one_run_and_queue(tmp_path):
    """Only the idle start is reserved: concurrent inputs beside it, and on its
    run before the first ``resume()``, queue on the Session line."""

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            first, second = await asyncio.wait_for(
                asyncio.gather(
                    product.submit("first", request_id="first"),
                    product.submit("second", request_id="second"),
                ),
                10,
            )
            assert first.generation_task_id is not None
            assert second.generation_task_id is None
            a, b = await asyncio.wait_for(
                asyncio.gather(
                    product.submit("a", request_id="a"),
                    product.submit("b", request_id="b"),
                ),
                10,
            )
            assert (a.generation_task_id, b.generation_task_id) == (None, None)
            items, _rows = await snapshot(product)
            assert [i["content"] for i in items] == ["second", "a", "b"]
            await product.resume()
            for receipt in (first, second, a, b):
                status = await product.submission_status(receipt.submission_id)
                assert status.to_tree()["status"] == "done"
            assert len(wire.calls) == 4

    asyncio.run(asyncio.wait_for(run(), 25))


@pytest.mark.usefixtures("stores")
def test_admissions_commit_in_call_order_and_keep_the_first_payload(tmp_path):
    """The first submit on a run before its first resume waits for the
    scheduler pause; a later one must not overtake it (order, same key)."""

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("earlier")
            await product.resume()
            await product.submit("first")
            scheduler = product._scheduler
            assert scheduler is not None
            pause, gate = scheduler.apause, asyncio.Event()

            async def held():
                await gate.wait()
                return await pause()

            async def racing(*calls):
                scheduler.apause = held
                try:
                    tasks = [asyncio.create_task(c) for c in calls]
                    for _ in range(20):
                        await asyncio.sleep(0)
                    gate.set()
                    return await asyncio.wait_for(asyncio.gather(*tasks), 10)
                finally:
                    gate.clear()
                    del scheduler.apause

            one, same = await racing(
                product.submit("one", request_id="k"),
                product.submit("later", request_id="k", when_busy="followUp"),
            )
            assert same == one
            two, three = await racing(
                product.submit("two", request_id="two"),
                product.submit("three", request_id="three", when_busy="steer"),
            )
            items, _rows = await snapshot(product)
            assert [i["content"] for i in items] == ["one", "two", "three"]
            assert [i["id"] for i in items] == sorted(
                r.submission_id for r in (one, two, three)
            )

    asyncio.run(asyncio.wait_for(run(), 25))


@pytest.mark.usefixtures("stores")
def test_a_submit_beside_a_reset_keeps_its_place_ahead_of_a_later_resume(
    tmp_path,
):
    """DE43c3 round 22: a ``reset()`` holding the product control mutates
    state but executes nothing. A ``submit()`` called meanwhile queues on the
    control at once, so a ``resume()`` called after it runs what it admits
    (as at 409464a1)."""

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("earlier")
            await product.resume()
            commit, entered, gate = (
                product._paused_commit,
                asyncio.Event(),
                asyncio.Event(),
            )

            async def held(admit):
                entered.set()
                await gate.wait()
                return await commit(admit)

            product._paused_commit = held
            resetting = asyncio.create_task(product.reset())
            await asyncio.wait_for(entered.wait(), 10)
            submitting = asyncio.create_task(product.submit("next"))
            await asyncio.sleep(0)
            running = asyncio.create_task(product.resume())
            await asyncio.sleep(0)
            gate.set()
            await asyncio.wait_for(resetting, 10)
            admitted = await asyncio.wait_for(submitting, 10)
            result = await asyncio.wait_for(running, 10)
            assert result.task_id == admitted.generation_task_id
            assert result.inspection.outcome == "completed"
            assert "next" in texts(result.completed)

    asyncio.run(asyncio.wait_for(run(), 25))


class _FailsThirdHoldsFifth(TextWire):
    """Answers the fourth request (index 3) with a 400 and holds requests 3
    and 5 at their gates."""

    def __init__(self):
        super().__init__()
        self.holds = {i: (threading.Event(), threading.Event()) for i in (3, 5)}

    def post_json(self, url, **kwargs):
        from generation_support import JsonResponse

        index = len(self.calls)
        if index in self.holds:
            reached, gate = self.holds[index]
            reached.set()
            assert gate.wait(10)
        response = super().post_json(url, **kwargs)
        if index == 3:
            return JsonResponse(400, {"error": {"message": "Invalid request"}})
        return response


def test_rpc_prompt_beside_a_draining_resume_on_a_handoff_run_is_resumed(
    tmp_path, monkeypatch
):
    """DE43c3 round 31: the RPC resume's product resume returned and its task
    still drains while a compaction handoff drives the kept items' run. A
    prompt queued on that run is resumed once the compaction ends, also when
    the run faults applying its final boundary and leaves the prompt queued."""
    import test_durable_rpc as harness
    from compaction_task_support import MANUAL
    from test_after_run import Probe
    from test_product_hold_cases import after_run_agent

    from pipy_harness.native.durable import product_hold
    from pipy_harness.sdk import HarnessSettings

    create = harness.create_durable_product_session

    async def open_with_agent(*args, **kwargs):
        return await create(*args, **kwargs, agent=after_run_agent(Probe()))

    monkeypatch.setattr(harness, "create_durable_product_session", open_with_agent)
    wire = _FailsThirdHoldsFifth()
    rpc = harness.Client(tmp_path, wire, settings=HarnessSettings(compaction=MANUAL))
    ran, release, handed = threading.Event(), threading.Event(), threading.Event()
    returned, hold = threading.Event(), threading.Event()
    end_once = product_hold.end_held
    try:
        for index in range(3):
            message = f"W{index} " + "x" * 400
            rpc.send({"id": f"p{index}", "type": "prompt", "message": message})
            assert rpc.response(f"p{index}")["success"]
            rpc.until(lambda r: r.get("type") == "agent_end")
        product = rpc.server._product
        run_once, result_of = product._run, product._compaction_result

        async def finishing(*args, **kwargs):
            result = await run_once(*args, **kwargs)
            product._run = run_once
            ran.set()
            await asyncio.to_thread(release.wait, 10)
            return result

        async def observed(task_id):
            handed.set()
            return await result_of(task_id)

        product._run = finishing
        product._compaction_result = observed
        _hold_rpc_resume_after_return(rpc.server, returned, hold)
        rpc.send({"id": "f", "type": "prompt", "message": "FAILS"})
        assert rpc.response("f")["success"]
        assert wire.holds[3][0].wait(10)
        rpc.send({"id": "k", "type": "follow_up", "message": "KEPT"})
        assert rpc.response("k")["success"]
        wire.holds[3][1].set()
        assert ran.wait(10)
        rpc.send({"id": "c", "type": "compact"})
        assert handed.wait(10)
        release.set()
        assert returned.wait(10)
        assert wire.holds[5][0].wait(10)
        active = rpc.server._active
        assert active is not None and not active.done()
        rpc.send({"id": "late", "type": "prompt", "message": "LATE"})
        assert rpc.response("late")["data"] == {"disposition": "queued"}

        async def fail_once(*args, **kwargs):
            product_hold.end_held = end_once
            raise RuntimeError("held ending failure")

        monkeypatch.setattr(product_hold, "end_held", fail_once)
        wire.holds[5][1].set()
        assert rpc.response("c")["success"]
        hold.set()
    finally:
        release.set()
        hold.set()
        for _reached, gate in wire.holds.values():
            gate.set()
        assert rpc.close() == 0
    users = [call["body"]["messages"][-1]["content"] for _url, call in wire.calls[5:]]
    assert "LATE" in users


def _hold_handoff_idle_check(product, window, release):
    """With ``window == "idle check"``, hold the handoff's idle read (under
    the product control, before it counts as driving) until ``release``;
    returns the event set when it is held."""
    held = threading.Event()
    if window != "idle check":
        return held
    read_once = product._read

    async def hold_idle_check(job):
        if "_drive_when_idle.<locals>" in job.__qualname__:
            held.set()
            assert await asyncio.to_thread(release.wait, 10)
        return await read_once(job)

    product._read = hold_idle_check
    return held


@pytest.mark.parametrize("window", ["driving", "idle check"])
def test_rpc_follow_up_resume_waits_for_a_handoff_that_starts_during_its_drain(
    tmp_path, window
):
    """DE43c3 rounds 32 and 33: a prompt replay schedules a resume behind the
    RPC resume still draining; a compaction handoff starts driving before
    that drain ends, or holds the control in its idle check while it ends.
    The scheduled resume does not execute beside the compaction (it waits
    for it), so ``isStreaming`` stays false meanwhile."""
    from compaction_task_support import MANUAL

    from pipy_harness.sdk import HarnessSettings

    wire = _FailsThirdHoldsFifth()
    rpc = Client(tmp_path, wire, settings=HarnessSettings(compaction=MANUAL))
    run_done, let_run_return = threading.Event(), threading.Event()
    handoff_pending, let_handoff_drive = threading.Event(), threading.Event()
    in_rpc_drain, let_rpc_drain = threading.Event(), threading.Event()
    let_check_finish = threading.Event()
    try:
        for i in range(3):
            message = f"W{i} " + "x" * 400
            rpc.send({"id": f"p{i}", "type": "prompt", "message": message})
            assert rpc.response(f"p{i}")["success"]
            rpc.until(lambda r: r.get("type") == "agent_end")
        server = rpc.server
        server._owner.schedule(lambda: asyncio.sleep(0)).result(5)
        product, watch = server._product, server._watch
        run_once, result_of = product._run, product._compaction_result
        drain_once = watch.drain

        async def hold_run(*args, **kwargs):
            result = await run_once(*args, **kwargs)
            product._run = run_once
            run_done.set()
            await asyncio.to_thread(let_run_return.wait, 10)
            return result

        async def hold_handoff(task_id):
            handoff_pending.set()
            await asyncio.to_thread(let_handoff_drive.wait, 10)
            return await result_of(task_id)

        async def hold_drain(*args, **kwargs):
            if handoff_pending.is_set() and asyncio.current_task() is server._active:
                in_rpc_drain.set()
                await asyncio.to_thread(let_rpc_drain.wait, 10)
            return await drain_once(*args, **kwargs)

        product._run = hold_run
        product._compaction_result = hold_handoff
        watch.drain = hold_drain
        checking_idle = _hold_handoff_idle_check(product, window, let_check_finish)
        rpc.send({"id": "fails", "type": "prompt", "message": "FAILS"})
        assert rpc.response("fails")["success"]
        assert wire.holds[3][0].wait(5)
        rpc.send({"id": "kept", "type": "follow_up", "message": "KEPT"})
        assert rpc.response("kept")["success"]
        wire.holds[3][1].set()
        assert run_done.wait(5)
        rpc.send({"id": "compact", "type": "compact"})
        assert handoff_pending.wait(5)
        let_run_return.set()
        assert in_rpc_drain.wait(5)
        rpc.send({"id": "kept", "type": "prompt", "message": "replay"})
        assert rpc.response("kept")["data"] == {"disposition": "queued"}
        let_handoff_drive.set()
        if window == "idle check":
            # The handoff holds the control before it counts as driving.
            assert checking_idle.wait(5)
            let_rpc_drain.set()
            server._owner.schedule(lambda: asyncio.sleep(0.1)).result(5)
            let_check_finish.set()
        assert wire.holds[5][0].wait(5)
        let_rpc_drain.set()
        # The old RPC resume finishes draining; its scheduled follow-up must
        # not execute beside the compaction's drive.
        server._owner.schedule(lambda: asyncio.sleep(0.1)).result(5)
        rpc.send({"id": "state", "type": "get_state"})
        assert rpc.response("state")["data"]["isStreaming"] is False
        wire.holds[5][1].set()
        assert rpc.response("compact")["success"]
    finally:
        let_check_finish.set()
        let_run_return.set()
        let_handoff_drive.set()
        let_rpc_drain.set()
        for _reached, gate in wire.holds.values():
            gate.set()
        assert rpc.close() == 0


@pytest.mark.usefixtures("stores")
def test_finished_admissions_release_their_tasks(tmp_path):
    """The call-order chain keeps neither a finished tail nor, through a
    failure's traceback, the admissions ahead of it."""
    import gc
    import weakref

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")
            spawned: list[weakref.ref] = []
            spawn = product._spawn

            def tracked(*args, **kwargs):
                work = spawn(*args, **kwargs)
                spawned.append(weakref.ref(work))
                return work

            product._spawn = tracked
            try:
                outcomes = await asyncio.gather(
                    *(product.submit(f"no {n}", when_busy="reject") for n in range(10)),
                    return_exceptions=True,
                )
            finally:
                del product._spawn
            assert {getattr(o, "code", None) for o in outcomes} == {"busy"}
            assert product._admission_tail is None
            del outcomes
            # The loop's last wakeup handle still holds the gather's future.
            for _ in range(3):
                await asyncio.sleep(0)
            gc.collect()
            assert spawned and all(ref() is None for ref in spawned)

    asyncio.run(asyncio.wait_for(run(), 25))


def test_rpc_prompt_on_a_compaction_driven_run_starts_no_second_owner(tmp_path):
    """DE43c3: a prompt queued on the run an idle RPC ``compact`` drives must
    not register a resume beside it; the compaction drives the prompt too."""
    import time

    from compaction_task_support import MANUAL
    from generation_support import JsonResponse
    from test_durable_rpc import Client, TextWire

    from pipy_harness.sdk import HarnessSettings

    class Script(TextWire):
        def __init__(self):
            super().__init__()
            self.holds = {3: (threading.Event(), threading.Event())}
            self.holds[5] = (threading.Event(), threading.Event())
            self.holds[7] = (threading.Event(), threading.Event())

        def post_json(self, url, **kwargs):
            index = len(self.calls)
            if index in self.holds:
                reached, gate = self.holds[index]
                reached.set()
                assert gate.wait(10)
            response = super().post_json(url, **kwargs)
            if index == 3:
                return JsonResponse(400, {"error": {"message": "Invalid request"}})
            return response

    wire = Script()
    rpc = Client(tmp_path, wire, settings=HarnessSettings(compaction=MANUAL))
    try:
        for index in range(3):
            rpc.send(
                {
                    "id": f"p{index}",
                    "type": "prompt",
                    "message": f"W{index} " + "x" * 400,
                }
            )
            assert rpc.response(f"p{index}")["success"] is True
            rpc.until(lambda r: r.get("type") == "agent_end")
        rpc.send({"id": "f", "type": "prompt", "message": "FAILS"})
        assert rpc.response("f")["data"] == {"disposition": "started"}
        assert wire.holds[3][0].wait(10)
        rpc.send({"id": "k", "type": "follow_up", "message": "KEPT"})
        assert rpc.response("k")["data"]["disposition"] == "queued"
        wire.holds[3][1].set()
        rpc.until(lambda r: r.get("type") == "agent_end")
        # The failed run's resume returns before the compaction is idle.
        deadline = time.monotonic() + 10
        while not (rpc.server._active is not None and rpc.server._active.done()):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        rpc.send({"id": "c", "type": "compact"})
        assert wire.holds[5][0].wait(10)
        rpc.send({"id": "sb", "type": "get_state"})
        streaming = rpc.response("sb")["data"]["isStreaming"]
        rpc.send({"id": "late", "type": "prompt", "message": "LATE " + "y" * 400})
        assert rpc.response("late")["data"] == {"disposition": "queued"}
        # A second compact sent now owns execution after the first one.
        rpc.send({"id": "c2", "type": "compact"})
        # A round trip on the loop: any resume the prompt started has run.
        rpc.send({"id": "s0", "type": "get_state"})
        # Queueing on the driven run does not change what it reports.
        assert rpc.response("s0")["data"]["isStreaming"] is streaming
        product = rpc.server._product
        assert product is not None
        assert product._current is None or product._current.task.done()
        wire.holds[5][1].set()
        assert rpc.response("c")["success"] is True
        # The second compaction summarizes (call 7): still no resume beside it.
        assert wire.holds[7][0].wait(10)
        rpc.send({"id": "s1", "type": "get_state"})
        assert rpc.response("s1")["data"]["isCompacting"] is True
        assert product._current is None or product._current.task.done()
        wire.holds[7][1].set()
        assert rpc.response("c2")["success"] is True
        rpc.send({"id": "s", "type": "get_state"})
        assert rpc.response("s")["data"]["pendingMessageCount"] == 0
    finally:
        for _reached, gate in wire.holds.values():
            gate.set()
        assert rpc.close() == 0
    users = [
        m["content"]
        for _url, call in wire.calls[5:]
        for m in call["body"]["messages"][-1:]
        if m["role"] == "user"
    ]
    assert users[:2] == ["KEPT", "LATE " + "y" * 400]
    assert "run refused" not in rpc.errors.read_text()


def test_rpc_prompt_beside_a_compaction_awaiting_a_resume_resumes(tmp_path):
    """DE43c3 round 17: a ``compact`` sent during an RPC run waits for a
    resume once a prompt started a fresh run before its drive; RPC starts
    that resume instead of deferring it behind the compaction."""
    from compaction_task_support import MANUAL
    from test_durable_rpc import Client, TextWire

    from pipy_harness.sdk import HarnessSettings

    wire = TextWire()
    rpc = Client(tmp_path, wire, settings=HarnessSettings(compaction=MANUAL))
    ran, release = threading.Event(), threading.Event()
    handed, drive = threading.Event(), threading.Event()
    try:
        for index in range(3):
            rpc.send({"id": f"p{index}", "type": "prompt", "message": f"W{index}"})
            assert rpc.response(f"p{index}")["success"] is True
            rpc.until(lambda r: r.get("type") == "agent_end")
        product = rpc.server._product
        assert product is not None
        run_once, result_of = product._run, product._compaction_result

        async def finishing(*args, **kwargs):
            # The run returned; its resume is still registered.
            result = await run_once(*args, **kwargs)
            product._run = run_once
            ran.set()
            await asyncio.to_thread(release.wait, 10)
            return result

        async def held(task_id):
            handed.set()
            await asyncio.to_thread(drive.wait, 10)
            return await result_of(task_id)

        product._run = finishing
        product._compaction_result = held
        rpc.send({"id": "b", "type": "prompt", "message": "BUSY"})
        assert rpc.response("b")["success"] is True
        assert ran.wait(10)
        rpc.send({"id": "c", "type": "compact"})
        assert handed.wait(10)
        release.set()
        rpc.until(lambda r: r.get("type") == "agent_end")
        deadline = time.monotonic() + 10
        while not (rpc.server._active is not None and rpc.server._active.done()):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        calls = len(wire.calls)
        rpc.send({"id": "n", "type": "prompt", "message": "NEXT"})
        assert rpc.response("n")["data"] == {"disposition": "started"}
        drive.set()
        assert rpc.response("c")["success"] is True
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        release.set()
        drive.set()
        assert rpc.close() == 0
    users = [
        m["content"]
        for _url, call in wire.calls[calls:]
        for m in call["body"]["messages"][-1:]
        if m["role"] == "user"
    ]
    assert "NEXT" in users


@pytest.mark.parametrize("second", ["prompt", "compact"])
def test_rpc_serves_commands_while_a_handoff_looks_whether_it_drives(tmp_path, second):
    """A ``compact`` sent during a run holds the product control once that
    run ended, before it is known to drive: an input sent then waits off the
    reader, and ``abort`` takes it back."""
    from compaction_task_support import MANUAL
    from test_durable_rpc import Client, TextWire

    from pipy_harness.sdk import HarnessSettings

    wire = TextWire()
    rpc = Client(tmp_path, wire, settings=HarnessSettings(compaction=MANUAL))
    ran, release = threading.Event(), threading.Event()
    asked, looking, drive = threading.Event(), threading.Event(), threading.Event()
    try:
        for index in range(3):
            text = f"W{index} " + "x" * 400
            rpc.send({"id": f"p{index}", "type": "prompt", "message": text})
            assert rpc.response(f"p{index}")["success"] is True
            rpc.until(lambda r: r.get("type") == "agent_end")
        product = rpc.server._product
        assert product is not None
        run_once, result_of = product._run, product._compaction_result
        drive_once = product._drive_when_idle

        async def finishing(*args, **kwargs):
            result = await run_once(*args, **kwargs)
            product._run = run_once
            ran.set()
            await asyncio.to_thread(release.wait, 10)
            return result

        async def observed(task_id):
            asked.set()
            return await result_of(task_id)

        async def held(task_id):
            looking.set()
            await asyncio.to_thread(drive.wait, 10)
            return await drive_once(task_id)

        product._run = finishing
        product._compaction_result = observed
        product._drive_when_idle = held
        rpc.send({"id": "b", "type": "prompt", "message": "BUSY"})
        assert rpc.response("b")["success"] is True
        assert ran.wait(10)
        rpc.send({"id": "c", "type": "compact"})
        assert asked.wait(10)
        release.set()
        assert looking.wait(10)
        rpc.send({"id": "n", "type": second, "message": "WAITING"})
        rpc.send({"id": "s", "type": "get_state"})
        served = rpc.until(lambda r: r.get("id") == "s")
        assert not {"n", "c"} & {r.get("id") for r in served}
        rpc.send({"id": "x", "type": "abort"})
        assert rpc.response("n")["error"] == "aborted"
        drive.set()
        assert rpc.response("x")["success"] is True
    finally:
        release.set()
        drive.set()
        assert rpc.close() == 0
    assert "WAITING" not in str([call["body"] for _url, call in wire.calls])


def _hold_rpc_resume_after_return(server, returned, hold) -> None:
    """Set ``returned`` once the server's product resume returns, then keep
    the RPC resume task alive in its drain until ``hold`` (as while it waits
    for a drain a ``get_state`` holds)."""
    product, watch = server._product, server._watch
    assert product is not None and watch is not None
    resume_once, drain_once = product.resume, watch.drain

    async def held_resume(*args, **kwargs):
        try:
            return await resume_once(*args, **kwargs)
        finally:
            returned.set()

    async def held_drain(*args, **kwargs):
        if returned.is_set() and asyncio.current_task() is server._active:
            await asyncio.to_thread(hold.wait, 10)
        return await drain_once(*args, **kwargs)

    product.resume = held_resume
    watch.drain = held_drain


def test_rpc_prompt_on_a_run_a_compaction_handoff_drives_starts_no_owner(
    tmp_path,
):
    """DE43c3 round 18: a ``compact`` sent during a run drives the items a
    failed run kept once that resume ends; a prompt queued on the run it
    drives registers no resume beside it."""
    from compaction_task_support import MANUAL
    from generation_support import JsonResponse
    from test_durable_rpc import Client, TextWire

    from pipy_harness.sdk import HarnessSettings

    class Script(TextWire):
        def __init__(self):
            super().__init__()
            self.holds = {n: (threading.Event(), threading.Event()) for n in (3, 5)}

        def post_json(self, url, **kwargs):
            index = len(self.calls)
            if index in self.holds:
                reached, gate = self.holds[index]
                reached.set()
                assert gate.wait(10)
            response = super().post_json(url, **kwargs)
            if index == 3:
                return JsonResponse(400, {"error": {"message": "Invalid request"}})
            return response

    wire = Script()
    rpc = Client(tmp_path, wire, settings=HarnessSettings(compaction=MANUAL))
    ran, release, handed = threading.Event(), threading.Event(), threading.Event()
    returned, hold = threading.Event(), threading.Event()
    try:
        for index in range(3):
            rpc.send(
                {
                    "id": f"p{index}",
                    "type": "prompt",
                    "message": f"W{index} " + "x" * 400,
                }
            )
            assert rpc.response(f"p{index}")["success"] is True
            rpc.until(lambda r: r.get("type") == "agent_end")
        product = rpc.server._product
        assert product is not None
        run_once, result_of = product._run, product._compaction_result

        async def finishing(*args, **kwargs):
            # The run returned; its resume is still registered.
            result = await run_once(*args, **kwargs)
            product._run = run_once
            ran.set()
            await asyncio.to_thread(release.wait, 10)
            return result

        async def observed(task_id):
            handed.set()
            return await result_of(task_id)

        product._run = finishing
        product._compaction_result = observed
        _hold_rpc_resume_after_return(rpc.server, returned, hold)
        rpc.send({"id": "f", "type": "prompt", "message": "FAILS"})
        assert rpc.response("f")["data"] == {"disposition": "started"}
        assert wire.holds[3][0].wait(10)
        rpc.send({"id": "k", "type": "follow_up", "message": "KEPT"})
        assert rpc.response("k")["data"]["disposition"] == "queued"
        wire.holds[3][1].set()
        assert ran.wait(10)
        rpc.send({"id": "c", "type": "compact"})
        assert handed.wait(10)
        release.set()
        assert returned.wait(10)
        # The handoff drives the compaction (and the kept items' run) while
        # the RPC resume task is still alive: only the compaction drives it.
        assert wire.holds[5][0].wait(10)
        active = rpc.server._active
        assert active is not None and not active.done()
        rpc.send({"id": "sb", "type": "get_state"})
        assert rpc.response("sb")["data"]["isStreaming"] is False
        rpc.send({"id": "late", "type": "prompt", "message": "LATE " + "y" * 400})
        assert rpc.response("late")["data"] == {"disposition": "queued"}
        rpc.send({"id": "s0", "type": "get_state"})
        assert rpc.response("s0")["data"]["isStreaming"] is False
        hold.set()
        assert product._current is None or product._current.task.done()
        wire.holds[5][1].set()
        assert rpc.response("c")["success"] is True
        rpc.send({"id": "s", "type": "get_state"})
        assert rpc.response("s")["data"]["pendingMessageCount"] == 0
    finally:
        release.set()
        hold.set()
        for _reached, gate in wire.holds.values():
            gate.set()
        assert rpc.close() == 0
    users = [
        m["content"]
        for _url, call in wire.calls[5:]
        for m in call["body"]["messages"][-1:]
        if m["role"] == "user"
    ]
    assert users[:2] == ["KEPT", "LATE " + "y" * 400]
    assert "run refused" not in rpc.errors.read_text()


def test_busy_admission_validates_retry_evidence_before_writing(tmp_path, stores):  # noqa: F811
    """A store whose retry evidence refuses its runs takes no busy input
    either: the refusal comes before the queued submission is written."""
    from test_product_session import profile
    from test_run_ownership import NONCE, fail_a_answer_b
    from test_submission_settlement import Failing

    from pipy_harness import durable_product_api as api
    from pipy_harness.native.durable.submissions import RETRY_RUN
    from pipy_harness.sdk import DurableRunSelection

    async def run():
        wire = Failing(fail_at=(0,))
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a, b = await fail_a_answer_b(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            selection = DurableRunSelection(retry.new_task_id, NONCE)
            assert (await p.resume(selection)).inspection.outcome == "completed"
            pending = await p.submit("pending")
            assert pending.generation_task_id is not None

            def tamper(tx):
                # A link without an audit edge (as test_run_ownership).
                cid, key = p._conversation_id, str(retry.new_task_id)
                link = tx.doc(RETRY_RUN, conversation_id=cid, key=key, seed=None)
                gen_b = b.generation_task_id
                tx.doc(
                    RETRY_RUN, conversation_id=cid, key=str(gen_b), seed=None
                ).update({**link.snapshot().thaw(), "source": gen_b, "chain": [gen_b]})

            await asyncio.to_thread(p._session.commit, tamper)
            for admit in (
                lambda: p.submit("third"),
                lambda: p.follow_up("third"),
                lambda: p.commit(lambda tx: tx.submit("third")),
            ):
                with pytest.raises(DurableProductError, match="incompatible"):
                    await admit()
            assert (await snapshot(p))[0] == []

    asyncio.run(asyncio.wait_for(run(), 30))


def test_rpc_resume_requested_while_one_finishes_still_runs(tmp_path):
    """A resume still draining its events (its product run returned) must
    not swallow the next request: the input admitted meanwhile runs."""
    from test_durable_rpc import Client, TextWire

    wire = TextWire()
    rpc = Client(tmp_path, wire)
    try:
        rpc.send({"id": "p1", "type": "prompt", "message": "FIRST"})
        rpc.until(lambda r: r.get("type") == "agent_end")
        server = rpc.server
        release = threading.Event()

        async def finishing() -> None:
            # Stands for a resume whose product run returned and whose
            # event drain is still running.
            await asyncio.to_thread(release.wait, 10)

        async def admit_beside_it() -> object:
            server._active = asyncio.get_running_loop().create_task(finishing())
            product = server._product
            receipt = await product.submit("SECOND")
            server._start_resume(startup=False)
            return receipt

        receipt = server._owner.schedule(admit_beside_it).result(10)
        assert receipt.generation_task_id is not None
        release.set()
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        release.set()
        assert rpc.close() == 0
    assert len(wire.calls) == 2


@pytest.mark.usefixtures("stores")
def test_continue_called_during_a_resume_stays_busy_behind_an_admission(tmp_path):
    """The busy decision for a continue is taken at call time: a resume that
    ends while the continue waits behind an earlier admission still owned
    execution when it was called (DE18a/DE43c3)."""

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")
            wire.release.clear()
            running = asyncio.create_task(product.resume())
            ahead = asyncio.Event()

            async def admission_ahead():
                # Stands for an earlier admission still in the chain.
                await ahead.wait()

            try:
                assert await asyncio.to_thread(wire.entered.wait, 5)
                product._admission_tail = asyncio.create_task(admission_ahead())
                follow = asyncio.create_task(product.submit_continue(request_id="c"))
                for _ in range(5):
                    await asyncio.sleep(0)
                wire.release.set()
                assert (await running).inspection.outcome == "completed"
                ahead.set()
                with pytest.raises(DurableProductError, match="busy"):
                    await asyncio.wait_for(follow, 10)
            finally:
                wire.release.set()
                ahead.set()
            assert len(wire.calls) == 1
            assert len((await snapshot(product))[1]) == 1

    asyncio.run(asyncio.wait_for(run(), 25))
