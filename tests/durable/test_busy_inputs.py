"""DE43c2: explicit controls admit one keyed input on the active run's line."""

import asyncio
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from generation_support import Wire
from test_durable_rpc import Client, profile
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


def exercise_interface(root, surface, command, cut=None):
    """Use a blocked provider so only the admission can reach the armed cut."""
    wire = Wire()
    wire.release.clear()

    def arm():
        assert wire.entered.wait(5)
        if cut:

            def stop(_db):
                os.kill(os.getpid(), signal.SIGKILL)
                threading.Event().wait(10)
                raise AssertionError("SIGKILL was not delivered")

            setattr(sqlite, "_" + cut + "_commit", stop)

    if surface == "rpc":
        rpc = Client(root, wire)

        def send(key):
            rpc.send({"id": key, "type": command, "message": "second"})
            return rpc.response(key)

        try:
            rpc.send({"id": "bad", "type": command, "message": ""})
            assert rpc.response("bad")["error"] == "invalid_request"
            assert send("idle")["error"] == "idle"
            rpc.send({"id": "p", "type": "prompt", "message": "first"})
            assert rpc.response("p")["success"]
            arm()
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
            control = getattr(session, command)
            with pytest.raises(DurableProductError, match="invalid_request"):
                control("")
            with pytest.raises(DurableProductError, match="idle"):
                control("late")
            session.submit("first")
            runner = threading.Thread(target=session.resume)
            runner.start()
            try:
                arm()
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
@pytest.mark.parametrize("command", ["steer", "follow_up"])
def test_busy_and_idle_at_public_interface(tmp_path, surface, command):
    exercise_interface(tmp_path, surface, command)


@pytest.mark.parametrize("surface", ["rpc", "sync"])
@pytest.mark.parametrize("command", ["steer", "follow_up"])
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
            receipt = await getattr(product, command)("retried", request_id="q")
            queued, _ = await snapshot(product)
            assert queued == [
                {
                    "id": receipt.submission_id,
                    "mode": "steer" if command == "steer" else "followUp",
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
