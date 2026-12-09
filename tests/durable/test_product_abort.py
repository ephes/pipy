"""DE43c4: the product's conversation abort on the async and sync SDK.

Pi durable v1.5.0 (f9a26365): ``Conversation.abort`` (harness/harness.ts),
``abortConversation`` (harness/scheduler.ts) and the generation's abort
handler (harness/generation.ts). The abort marks the product conversation's
live foreground work and withdraws its queued inputs in one commit; the
generation's abort handler ends the run ``aborted``. While a ``resume()``
executes, its scheduler runs the cleanup and both calls return the aborted
run; otherwise ``abort()`` drives the cleanup itself under the product
control. ``abort_retry`` and the configuration controls keep refusing
``incompatible``.

Memory and SQLite through the ``stores`` fixture; the RPC and the SIGKILL
cuts are in ``test_product_abort_modes.py``.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from generation_support import Wire
from test_inbox_boundaries import Script, state
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile, tools
from test_sync_product_session import texts
from tool_support import Keyed, counts

from pipy_harness.native.durable.inspection_read import tasks
from pipy_harness.sdk import (
    DurableProductError,
    create_durable_product_session,
    create_durable_sync_session,
)

pytestmark = pytest.mark.usefixtures("stores")


async def marked(product, deadline=5.0):
    """Wait until the abort's mark committed (every live task marked)."""
    limit = time.monotonic() + deadline
    while True:
        rows = await product._read(lambda: tasks(product._session._owner.storage))
        live = [r for r in rows if r["state"]["status"] != "terminal"]
        if live and all(r["abortRequested"] for r in live):
            return rows
        assert time.monotonic() < limit
        await asyncio.sleep(0.01)


def unanswered(seen, submission_id):
    row = seen["submissions"][submission_id]
    return row["status"], row.get("reason")


def test_abort_while_the_provider_request_runs(tmp_path):
    async def run():
        wire = Script()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            first = await product.submit("first")
            wire.gate.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                later = await product.follow_up("later")
                aborting = asyncio.create_task(product.abort())
                await marked(product)
                seen = await state(product)
                # The mark's commit withdrew the queued input.
                assert seen["items"] == []
                assert unanswered(seen, later.submission_id) == (
                    "unanswered",
                    "aborted",
                )
            finally:
                wire.gate.set()
            assert await aborting is None
            resumed = await running
            assert (resumed.task_id, resumed.status) == (
                first.generation_task_id,
                "terminal",
            )
            assert resumed.inspection.outcome == "aborted"
            seen = await state(product)
            assert unanswered(seen, first.submission_id) == ("unanswered", "aborted")
            assert set(seen["tasks"].values()) == {"terminal"}
            # The next input starts a new run that answers.
            again = await product.submit("again")
            result = await product.resume()
            assert result.task_id == again.generation_task_id != resumed.task_id
            assert result.inspection.outcome == "completed"
            assert texts(result.completed)[-2:] == ["again", "done"]
        assert len(wire.bodies) == 2

    asyncio.run(asyncio.wait_for(run(), 30))


def test_abort_during_the_tool_round_aborts_the_round(tmp_path):
    entered, release = threading.Event(), threading.Event()

    def hold(_cut):
        entered.set()
        assert release.wait(10)

    registry = tools(tmp_path)
    registry["keyed"] = type(registry["keyed"])(
        Keyed(tmp_path, "keyed", hold, "effect"),
        "fixture.keyed",
        "1",
    )

    async def run():
        wire = Script(tool_at={0})
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as product:
            first = await product.submit("first")
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(entered.wait, 10)
                aborting = asyncio.create_task(product.abort())
                await marked(product)
                # The call's effect blocks: the abort joins it physically.
                await asyncio.sleep(0.2)
                assert not aborting.done()
            finally:
                release.set()
            assert await aborting is None
            resumed = await running
            assert resumed.task_id == first.generation_task_id
            assert resumed.inspection.outcome == "aborted"
            seen = await state(product)
            assert set(seen["tasks"].values()) == {"terminal"}
            kinds = [kind for _, kind, _ in seen["trace"]]
            # The round keeps its call with one result; nothing was reissued.
            assert kinds == ["pi.user", "pi.assistant", "pi.tool-result"]
            # The completed view reads the round the abort closed.
            (result_message,) = [
                m.decode()
                for m in resumed.completed.messages
                if type(m.decode()).__name__ == "AgentToolResultMessage"
            ]
            assert result_message.is_error
            assert result_message.details["code"] in ("aborted", "interrupted")
            assert counts(tmp_path)["applications"] == 1
            again = await product.submit("again")
            result = await product.resume()
            assert result.task_id == again.generation_task_id
            assert result.inspection.outcome == "completed"
        assert len(wire.bodies) == 2
        # The next request carries the aborted round with its result.
        roles = [role for role, _ in wire.texts(1)]
        assert roles == ["user", "assistant", "tool", "user"]
        assert counts(tmp_path)["applications"] == 1

    asyncio.run(asyncio.wait_for(run(), 30))


def test_idle_abort_ends_an_unresumed_run_and_withdraws_inputs(tmp_path):
    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            # Nothing live: the abort writes nothing.
            before = await state(product)
            assert await product.abort() is None
            assert await state(product) == before
            first = await product.submit("first")
            later = await product.submit("later")
            # Nobody resumed: the abort drives the cleanup itself.
            assert await product.abort() is None
            seen = await state(product)
            assert unanswered(seen, later.submission_id) == ("unanswered", "aborted")
            assert unanswered(seen, first.submission_id) == ("unanswered", "aborted")
            assert seen["items"] == []
            assert set(seen["tasks"].values()) == {"terminal"}
            # No request was sent; a later resume reads the aborted run.
            assert wire.calls == []
            again = await product.resume()
            assert again.task_id == first.generation_task_id
            assert again.inspection.outcome == "aborted"
            assert wire.calls == []
            # A second abort finds nothing live and writes nothing.
            settled = await state(product)
            await product.abort()
            assert await state(product) == settled

    asyncio.run(asyncio.wait_for(run(), 30))


def test_abort_without_a_profile_refuses_a_live_run(tmp_path):
    from pipy_harness.sdk import open_durable_product_session

    async def run():
        path = tmp_path / "product.sqlite"
        async with await create(path, Wire()) as product:
            await product.submit("first")
        async with await open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            with pytest.raises(DurableProductError, match="profile_required"):
                await reopened.abort()
            with pytest.raises(DurableProductError, match="incompatible"):
                await reopened.abort(background=True)
            assert set((await state(reopened))["tasks"].values()) == {"pending"}

    asyncio.run(asyncio.wait_for(run(), 30))


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.abort_retry(),
        lambda s: s.configure(model="other"),
    ],
)
def test_retry_abort_and_configuration_refuse_while_running_and_idle(tmp_path, call):
    async def run():
        wire = Script()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")
            wire.gate.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                with pytest.raises(DurableProductError, match="incompatible"):
                    await call(product)
            finally:
                wire.gate.set()
            assert (await running).inspection.outcome == "completed"
            with pytest.raises(DurableProductError, match="incompatible"):
                await call(product)

    asyncio.run(asyncio.wait_for(run(), 30))


def test_sync_abort_from_another_thread_ends_the_running_run(tmp_path):
    wire = Script()
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools={},
    ) as session:
        first = session.submit("first")
        wire.gate.clear()
        results = {}
        runner = threading.Thread(
            target=lambda: results.setdefault("resume", session.resume())
        )
        runner.start()
        try:
            assert wire.reached.wait(5)
            later = session.follow_up("later")
            aborter = threading.Thread(
                target=lambda: results.setdefault("abort", session.abort())
            )
            aborter.start()
            deadline = time.monotonic() + 5
            while (
                session.submission_status(later.submission_id).to_tree()["status"]
                != "unanswered"
            ):
                assert time.monotonic() < deadline
                time.sleep(0.01)
        finally:
            wire.gate.set()
        aborter.join(15)
        runner.join(15)
        assert not aborter.is_alive() and not runner.is_alive()
        assert results["abort"] is None
        assert results["resume"].task_id == first.generation_task_id
        assert results["resume"].inspection.outcome == "aborted"
        for call in (session.abort_retry, lambda: session.configure(model="x")):
            with pytest.raises(DurableProductError, match="incompatible"):
                call()
        assert session.abort() is None
        session.submit("again")
        assert session.resume().inspection.outcome == "completed"
    assert len(wire.bodies) == 2
