"""DE43c4: the product's conversation abort on the async and sync SDK.

Pi durable v1.5.0 (f9a26365): ``Conversation.abort`` (harness/harness.ts),
``abortConversation`` (harness/scheduler.ts) and the generation's abort
handler (harness/generation.ts). The abort marks the product conversation's
live foreground work and withdraws its queued inputs in one commit; the
generation's abort handler ends the run ``aborted``. ``abort()`` executes
nothing: while a ``resume()`` executes, its scheduler runs the cleanup and
both calls return the aborted run; otherwise the next ``resume()`` does.
Before writing it makes the checks a resume makes. ``abort_retry`` keeps
refusing ``incompatible``, as ``configure`` does for an option it does not
know (its options are in ``test_product_configure.py``, DE43c5).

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
    open_durable_product_session,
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
            (withdrawn,) = (await aborting).withdrawn
            assert (withdrawn["id"], withdrawn["content"]) == (
                later.submission_id,
                "later",
            )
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
            assert (await aborting).withdrawn == ()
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
            # The call's task settled Pi's ``aborted`` result (DE45c-R4).
            assert "[error (aborted)] Tool" in result_message.content.value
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


def test_abort_after_the_call_saved_its_receipt_keeps_its_result(tmp_path, monkeypatch):
    """The mark lands after the call's receipt commit and before its settle:
    the call's abort keeps the receipt as its result, which the completed
    view reads while the round is open and after the generation's abort
    closed it (review round 1)."""
    from pipy_harness.native.durable import tool_execution

    entered, release = threading.Event(), threading.Event()
    settle = tool_execution._Tool.settle

    async def held(self, record, runtime, context):
        entered.set()
        await asyncio.to_thread(release.wait, 10)
        return await settle(self, record, runtime, context)

    monkeypatch.setattr(tool_execution._Tool, "settle", held)

    async def run():
        wire = Script(tool_at={0})
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
        ) as product:
            first = await product.submit("first")
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(entered.wait, 10)
                aborting = asyncio.create_task(product.abort())
                await marked(product)
            finally:
                release.set()
            assert (await aborting).withdrawn == ()
            resumed = await running
            assert resumed.task_id == first.generation_task_id
            assert resumed.inspection.outcome == "aborted"
            (result_message,) = [
                m.decode()
                for m in resumed.completed.messages
                if type(m.decode()).__name__ == "AgentToolResultMessage"
            ]
            assert result_message.content.value == "actual fixture output"
            assert not result_message.is_error
            rows = await product._read(lambda: tasks(product._session._owner.storage))
            (tool,) = [r for r in rows if r["kind"] == "pi.tool"]
            assert tool["state"]["outcome"]["status"] == "aborted"
            assert "result" in tool["state"]["outcome"]
            assert len(resumed.completed.messages) == 3
        assert counts(tmp_path)["applications"] == 1
        assert len(wire.bodies) == 1

    asyncio.run(asyncio.wait_for(run(), 30))


def test_idle_abort_marks_an_unresumed_run_for_the_next_resume(tmp_path):
    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            # Nothing live: the abort writes nothing.
            before = await state(product)
            assert (await product.abort()).withdrawn == ()
            assert await state(product) == before
            first = await product.submit("first")
            later = await product.submit("later")
            # Nobody executes: the abort marks and withdraws, nothing runs.
            (withdrawn,) = (await product.abort()).withdrawn
            assert withdrawn["id"] == later.submission_id
            seen = await state(product)
            assert unanswered(seen, later.submission_id) == ("unanswered", "aborted")
            assert seen["items"] == []
            assert set(seen["tasks"].values()) == {"pending"}
            assert wire.calls == []
            # The next resume runs the abort handler only: no request.
            again = await product.resume()
            assert again.task_id == first.generation_task_id
            assert again.inspection.outcome == "aborted"
            seen = await state(product)
            assert unanswered(seen, first.submission_id) == ("unanswered", "aborted")
            assert set(seen["tasks"].values()) == {"terminal"}
            assert wire.calls == []
            # A second abort finds nothing live and writes nothing.
            await product.abort()
            assert await state(product) == seen

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_kept_input_stays_queued_and_the_next_input_places_it(tmp_path):
    """Pi 1.12 ``onAbort: "keep"`` as the product's ``on_abort``, also in a
    host commit and after a reopen; ``withdraw()`` takes it back."""

    async def run():
        wire = Wire()
        path = tmp_path / "product.sqlite"
        async with await create(path, wire) as product:
            await product.submit("first")
            kept = await product.submit("kept", on_abort="keep")

            async def queue(tx):
                return await tx.submit("host", on_abort="keep")

            host = await product.commit(queue)
            gone = await product.submit("gone", on_abort="withdraw")
            result = await product.abort()
            assert [w["id"] for w in result.withdrawn] == [gone.submission_id]
            seen = await state(product)
            assert [item["id"] for item in seen["items"]] == [
                kept.submission_id,
                host.submission_id,
            ]
            assert await product.withdraw(host.submission_id) == "aborted"
            assert (await product.resume()).inspection.outcome == "aborted"
            with pytest.raises(DurableProductError, match="invalid_request"):
                await product.submit("x", on_abort="drop")
        async with await open_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
        ) as product:
            assert wire.calls == []
            again = await product.submit("next")
            while (await product.submission_status(again.submission_id)).to_tree()[
                "status"
            ] != "done":
                result = await product.resume()
                assert result.inspection.outcome == "completed"
            assert texts(result.completed) == ["first", "kept", "done", "next", "done"]

    asyncio.run(asyncio.wait_for(run(), 30))


def test_abort_while_the_first_resume_opens_its_scheduler(tmp_path, monkeypatch):
    """The mark is a commit, not a scheduler call: a resume opening the
    scheduler reads it and runs the cleanup; nothing is requested."""
    from pipy_harness.native.durable.scheduler import TaskScheduler

    entered, release = threading.Event(), threading.Event()
    opening = TaskScheduler.aopen

    async def held_open(self):
        entered.set()
        await asyncio.to_thread(release.wait, 10)
        return await opening(self)

    monkeypatch.setattr(TaskScheduler, "aopen", held_open)

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            first = await product.submit("first")
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(entered.wait, 10)
                aborting = asyncio.create_task(product.abort())
                await marked(product)
                assert not aborting.done()
            finally:
                release.set()
            assert (await aborting).withdrawn == ()
            result = await running
            assert result.task_id == first.generation_task_id
            assert result.inspection.outcome == "aborted"
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(run(), 30))


def test_abort_refuses_a_changed_catalog_before_writing(tmp_path):
    """Recovery with a changed tool catalog refuses a marked run, so the
    abort refuses ``incompatible`` before its mark (review round 1)."""
    from pipy_harness.sdk import open_durable_product_session

    async def run():
        path = tmp_path / "product.sqlite"
        async with await create(path, Wire()) as product:
            await product.submit("first")
        async with await open_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools=tools(tmp_path),
        ) as reopened:
            before = await state(reopened)
            with pytest.raises(DurableProductError, match="incompatible"):
                await reopened.abort()
            assert await state(reopened) == before

    asyncio.run(asyncio.wait_for(run(), 30))


def test_an_executing_resume_cleans_up_what_a_cold_preflight_refuses(
    tmp_path, monkeypatch
):
    """The open scheduler of an executing resume retires the marked work
    (live nested calls included), so the abort makes no cold-resume
    ownership check then (review round 2)."""
    from pipy_harness import durable_product_preflight

    async def run():
        wire = Wire()
        wire.release.clear()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            first = await product.submit("first")
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 10)

                def foreign(store, config, root):
                    raise DurableProductError("foreign_live_task")

                monkeypatch.setattr(
                    durable_product_preflight, "check_ownership", foreign
                )
                aborting = asyncio.create_task(product.abort())
                await marked(product)
            finally:
                wire.release.set()
            assert (await aborting).withdrawn == ()
            result = await running
            assert result.task_id == first.generation_task_id
            assert result.inspection.outcome == "aborted"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_resume_before_its_preflight_does_not_skip_the_checks(tmp_path, monkeypatch):
    """A resume registered after an earlier run (its scheduler is open) has
    not passed its preflight yet: the abort makes the checks itself and
    refuses before writing what that resume would refuse (review round 3)."""
    from pipy_harness import durable_product_api as api
    from pipy_harness import durable_product_preflight

    entered, release = threading.Event(), threading.Event()
    driving = api.DurableProductSession._run_to_rest

    async def held(self, *args, **kwargs):
        entered.set()
        await asyncio.to_thread(release.wait, 10)
        return await driving(self, *args, **kwargs)

    def foreign(store, config, root):
        raise DurableProductError("foreign_live_task")

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            await product.submit("first")
            assert (await product.resume()).inspection.outcome == "completed"
            assert product._scheduler is not None
            await product.submit("second")
            monkeypatch.setattr(api.DurableProductSession, "_run_to_rest", held)
            monkeypatch.setattr(durable_product_preflight, "check_ownership", foreign)
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(entered.wait, 10)
                before = await state(product)
                with pytest.raises(DurableProductError, match="foreign_live_task"):
                    await product.abort()
                assert await state(product) == before
            finally:
                release.set()
            with pytest.raises(DurableProductError, match="foreign_live_task"):
                await running
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_compaction_call_that_drives_nothing_does_not_hold_the_abort(tmp_path):
    """A ``compact()`` parked until the next ``resume()`` executes nothing;
    the abort does not wait for it (review round 2). A pending future
    stands for that call."""

    async def run():
        wire = Wire()
        async with await create(tmp_path / "product.sqlite", wire) as product:
            first = await product.submit("first")
            parked = asyncio.get_running_loop().create_future()
            product._compaction_work.add(parked)
            try:
                assert await asyncio.wait_for(product.abort(), 5) is not None
            finally:
                product._compaction_work.discard(parked)
                parked.cancel()
            result = await product.resume()
            assert result.task_id == first.generation_task_id
            assert result.inspection.outcome == "aborted"
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(run(), 30))


def test_abort_validates_the_retry_evidence_before_writing(tmp_path):
    """A store whose retry evidence a resume refuses takes no mark either
    (review round 2), as a busy admission refuses it."""
    from test_run_ownership import NONCE, fail_a_answer_b
    from test_submission_settlement import Failing

    from pipy_harness.native.durable.submissions import RETRY_RUN
    from pipy_harness.sdk import DurableRunSelection

    async def run():
        path = tmp_path / "product.sqlite"
        async with await create(path, Failing(fail_at=(0,))) as p:
            a, b = await fail_a_answer_b(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            selection = DurableRunSelection(retry.new_task_id, NONCE)
            assert (await p.resume(selection)).inspection.outcome == "completed"
            await p.submit("pending")

            def tamper(tx):
                # A link without an audit edge (as test_run_ownership).
                cid, key = p._conversation_id, str(retry.new_task_id)
                link = tx.doc(RETRY_RUN, conversation_id=cid, key=key, seed=None)
                gen_b = b.generation_task_id
                tx.doc(
                    RETRY_RUN, conversation_id=cid, key=str(gen_b), seed=None
                ).update({**link.snapshot().thaw(), "source": gen_b, "chain": [gen_b]})

            await asyncio.to_thread(p._session.commit, tamper)
            before = await state(p)
            with pytest.raises(DurableProductError, match="incompatible"):
                await p.abort()
            assert await state(p) == before

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_changed_task_version_refuses_incompatible(tmp_path, monkeypatch):
    """The mark's version refusal is the product's ``incompatible``, as a
    resume reports it (review round 2)."""
    from pipy_harness import durable_product_api as api
    from pipy_harness.native.durable.scheduler import UnsupportedTaskExecution

    async def versioned(*args, **kwargs):
        raise UnsupportedTaskExecution(
            "Conversation abort requires matching task versions"
        )

    monkeypatch.setattr(api, "mark_scope", versioned)

    async def run():
        async with await create(tmp_path / "product.sqlite", Wire()) as product:
            await product.submit("first")
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.abort()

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
        assert [w["content"] for w in results["abort"].withdrawn] == ["later"]
        assert results["resume"].task_id == first.generation_task_id
        assert results["resume"].inspection.outcome == "aborted"
        for call in (session.abort_retry, lambda: session.configure(model="x")):
            with pytest.raises(DurableProductError, match="incompatible"):
                call()
        assert session.abort().withdrawn == ()
        session.submit("again")
        assert session.resume().inspection.outcome == "completed"
    assert len(wire.bodies) == 2
