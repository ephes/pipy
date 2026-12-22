"""DE18d on DE19d: nothing_to_answer and continue follow afterFailedRun.

Pi durable v1.5.0 (f9a26365): generation.ts#failNothingToAnswer ends the run
through endFailedRun, so afterFailedRun applies as for a model error
(types.ts AfterFailedRun lists ``nothing_to_answer``); harness-continue.test.ts
continues a failed model answer once the run ended, and a continue admission
places kept items first (harness-failed-run-inbox.test.ts).
"""

import asyncio

import pytest
from test_inbox_boundaries import Script, queue, reopened_twice, state, user
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile
from test_submission_settlement import (
    Failing,
    _failure_commit,
    fail_with_queue,
    settled,
)

from pipy_harness import durable_product_api as api


@pytest.mark.parametrize("policy", ["keep", "continue", "withdraw"])
def test_nothing_to_answer_applies_after_failed_run(tmp_path, stores, policy):  # noqa: F811
    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            p._config.after_failed_run = policy
            answered = await p.submit("first")
            await p.resume()
            cont = await p.submit_continue()
            # Queued while the continue's run waits for its first resume.
            f1 = await queue(p, "followUp", "f1")
            w1 = await queue(p, "write", {"kind": "note", "model": [user("w1")]})
            result = await p.resume()
            seen = await state(p)
            gen = cont.generation_task_id
            assert settled(seen["submissions"][cont.submission_id], "nothing_to_answer")
            assert seen["runs"][gen]["active"] is False
            assert seen["live"]["runFailure"] == {
                "taskId": gen,
                "inputs": [cont.submission_id],
                "reason": "nothing_to_answer",
            }
            if policy == "keep":
                assert result.task_id == gen and len(wire.bodies) == 1
                assert seen["submissions"][f1]["status"] == "queued"
                assert [i["id"] for i in seen["items"]] == [f1, w1]
            elif policy == "withdraw":
                assert result.task_id == gen and len(wire.bodies) == 1
                assert settled(seen["submissions"][f1], "run_failed")
                assert seen["submissions"][w1]["status"] == "queued"
                assert [i["id"] for i in seen["items"]] == [w1]
            else:
                # The failure commit placed both and started the successor,
                # which answered f1 and keeps the failure.
                older = (gen, answered.generation_task_id)
                (successor,) = (g for g in seen["runs"] if g not in older)
                assert result.task_id == successor
                assert result.inspection.outcome == "completed"
                assert seen["submissions"][f1]["status"] == "done"
                assert seen["submissions"][w1]["status"] == "done"
                assert (
                    seen["runs"][successor]["first"] == seen["submissions"][w1]["entry"]
                )
                assert seen["items"] == [] and len(wire.bodies) == 2
                assert wire.texts(1)[-2:] == [("user", "w1"), ("user", "f1")]
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("policy", ["keep", "continue", "withdraw"])
def test_continue_after_a_model_error_follows_after_failed_run(
    tmp_path,
    stores,  # noqa: F811
    policy,
):
    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first, (f1, w1), _ = await fail_with_queue(p, wire, policy)
            bodies = len(wire.bodies)
            cont = await p.submit_continue()
            seen = await state(p)
            run = seen["runs"][cont.generation_task_id]
            if policy == "keep":
                # The kept write and follow-up are placed ahead of the continue.
                assert run["inputs"] == [f1, cont.submission_id]
                assert run["first"] == first.entry_id
                assert seen["submissions"][w1]["status"] == "done"
                assert "runFailure" not in seen["live"]
            elif policy == "withdraw":
                # Only the kept write is left; the failed input is still owed.
                assert run["inputs"] == [cont.submission_id]
                assert run["first"] == first.entry_id
                assert seen["submissions"][w1]["status"] == "done"
                assert "runFailure" not in seen["live"]
            else:
                # The successor already answered; the failure it kept names an
                # older run, so the continue's run does not open there.
                assert run["inputs"] == [cont.submission_id]
                assert "first" not in run
            result = await p.resume()
            seen = await state(p)
            done = seen["submissions"][cont.submission_id]
            if policy == "continue":
                assert settled(done, "nothing_to_answer")
                assert len(wire.bodies) == bodies
            else:
                assert result.inspection.outcome == "completed"
                assert done["status"] == "done"
                assert len(wire.bodies) == bodies + 1
                texts = wire.texts(bodies)
                # The failed answer is not replayed: the context ends in users.
                assert texts[0] == ("user", "first")
                assert texts[-1] == ("user", "f1" if policy == "keep" else "w1")
                if policy == "keep":
                    assert seen["submissions"][f1]["answer"] == done["answer"]
                old = seen["submissions"][first.submission_id]
                assert settled(old, "model_error", old.get("detail"))
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_in_commit_input_queues_behind_kept_items(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Failing()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            first, (f1, w1), _ = await fail_with_queue(p, wire, "keep")

            def admit(tx):
                return p._submit_in_commit(tx, "next", request_id="n1")

            nxt = await p._session.acommit(admit)
            # DE19d's admission behind kept items, in the caller's commit.
            assert (nxt.entry_id, nxt.generation_task_id) == (None, None)
            seen = await state(p)
            assert seen["submissions"][nxt.submission_id]["status"] == "queued"
            assert seen["submissions"][f1]["status"] == "placed"
            assert "runFailure" not in seen["live"]
            assert await p._session.acommit(admit) == nxt
            assert await p.submit("other", request_id="n1") == nxt
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert all(
                seen["submissions"][sid]["status"] == "done"
                for sid in (f1, w1, nxt.submission_id)
            )
            assert wire.texts(2)[-1] == ("user", "next")
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_either_side_of_the_nothing_to_answer_commit(tmp_path, stores, cut):  # noqa: F811
    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        p = await create(path, wire)
        p._config.after_failed_run = "continue"
        await p.submit("first")
        await p.resume()
        cont = await p.submit_continue()
        f1 = await queue(p, "followUp", "f1")
        fired = []
        matches = _failure_commit(cont.submission_id)

        def stop(writes):
            if not fired and matches(writes):
                fired.append(True)
                raise RuntimeError("cut nothing_to_answer")

        stores[str(path)].cut_writes(cut, stop)
        try:
            with pytest.raises(Exception):  # noqa: B017 - the cut fails the Session
                await p.resume()
        finally:
            try:
                await p.close()
            except Exception:  # noqa: BLE001 - the failed Session reports on close
                pass
        assert fired
        seen = await reopened_twice(path, {})
        gen = cont.generation_task_id
        if cut == "before":
            assert seen["submissions"][cont.submission_id]["status"] == "placed"
            assert seen["submissions"][f1]["status"] == "queued"
            assert seen["latest"] == gen
        else:
            assert settled(seen["submissions"][cont.submission_id], "nothing_to_answer")
            assert seen["submissions"][f1]["status"] == "placed"
            assert seen["latest"] == seen["submissions"][f1]["runId"] != gen
        assert len(wire.bodies) == 1
        replay = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, replay), tools={}
        ) as reopened:
            reopened._config.after_failed_run = "continue"
            result = await reopened.resume()
            seen = await state(reopened)
        assert result.inspection.outcome == "completed"
        assert settled(seen["submissions"][cont.submission_id], "nothing_to_answer")
        assert seen["submissions"][f1]["status"] == "done"
        assert seen["live"]["runFailure"]["reason"] == "nothing_to_answer"
        # Only f1 is answered; nothing_to_answer never reached the provider.
        assert len(replay.bodies) == 1
        assert replay.texts(0)[-1] == ("user", "f1")
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("in_commit", [False, True])
def test_input_queues_behind_items_kept_before_any_input(tmp_path, stores, in_commit):  # noqa: F811
    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            cont = await p.submit_continue()
            f1 = await queue(p, "followUp", "f1")
            await p.resume()
            seen = await state(p)
            assert settled(seen["submissions"][cont.submission_id], "nothing_to_answer")
            assert seen["submissions"][f1]["status"] == "queued"
            assert p._header()["initial_generation"] is None
            if in_commit:
                nxt = await p._session.acommit(
                    lambda tx: p._submit_in_commit(tx, "next")
                )
            else:
                nxt = await p.submit("next")
            # The kept follow-up goes first; the input waits behind it.
            assert (nxt.entry_id, nxt.generation_task_id) == (None, None)
            seen = await state(p)
            assert seen["submissions"][f1]["status"] == "placed"
            assert seen["submissions"][nxt.submission_id]["status"] == "queued"
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["submissions"][f1]["status"] == "done"
            assert seen["submissions"][nxt.submission_id]["status"] == "done"
            assert wire.texts(0)[-1] == ("user", "f1")
            assert wire.texts(1)[-1] == ("user", "next")
            assert len(wire.bodies) == 2
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("in_commit", [False, True])
def test_tool_session_queues_an_input_behind_kept_items(tmp_path, in_commit):
    """Since DE19c a tool session admits behind kept items as DE19d does
    without tools: the kept follow-up goes first, each in its own run."""
    from test_product_session import tools
    from tool_support import CountedWire

    async def exercise():
        wire = CountedWire(tmp_path)
        path = tmp_path / "product.sqlite"
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
        ) as p:
            await p.submit_continue()
            f1 = await queue(p, "followUp", "f1")
            await p.resume()
            before = await state(p)
            # Idle: the continue ended and the follow-up stays kept.
            assert not any(run["active"] for run in before["runs"].values())
            assert before["submissions"][f1]["status"] == "queued"
            if in_commit:
                nxt = await p._session.acommit(
                    lambda tx: p._submit_in_commit(tx, "input")
                )
            else:
                nxt = await p.submit("input")
            assert (nxt.entry_id, nxt.generation_task_id) == (None, None)
            seen = await state(p)
            assert seen["submissions"][f1]["status"] == "placed"
            assert seen["submissions"][nxt.submission_id]["status"] == "queued"
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["submissions"][f1]["status"] == "done"
            assert seen["submissions"][nxt.submission_id]["status"] == "done"
            f1_run = seen["submissions"][f1]["runId"]
            assert seen["submissions"][nxt.submission_id]["runId"] != f1_run
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools=tools(tmp_path)
        ) as reopened:
            assert await state(reopened) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))
