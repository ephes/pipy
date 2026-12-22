"""DE30d: reset races (Pi v1.5.0 ``Conversation.reset`` against runs and summaries).

Pi: ``submissions.ts#admitSubmission`` (an idle conversation with queued
items queues the write behind them and runs a final boundary at once);
harness-continue.test.ts ("places a reset a failed run kept, and finds
nothing to answer in the context it starts"); harness-run-failure.test.ts
("records a reset that cut the run before an answer, kept by the run its
queued input starts"); harness-after-run.test.ts ("places a reset queued
during the tasks after them"); harness-inbox.test.ts ("drops an onYield
continuation for a queued reset"); harness-compaction.test.ts ("settles
stale when a reset lands while it summarizes", "settles stale in a fork
reset while it summarizes", "compacts a fork whose cut falls on a parent
entry", "places a reset queued after the summary last, and makes a summary
queued after a reset stale").

Product cases over Memory and SQLite through the ``stores`` fixture with
dispatch-free reopens; compaction cases over a plain Session (Memory and
SQLite); the SIGKILL cut of the new idle-boundary reset commit in a child
process.
"""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from compaction_task_support import Summarizer, conversation, definition
from test_compaction_busy import (  # noqa: F401
    Barrier,
    Product,
    held_tools,
    product,
    summary_id,
)
from test_compaction_task import Rig, first_text, outcome
from test_conversation_reset import reset, texts, view
from test_inbox_boundaries import Script, queue, reopened_twice, run_held, state
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile, tools
from test_submission_settlement import Failing, settled

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import conversation_reset, inbox
from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.context import read_session_context


def kinds(seen: dict[str, Any]) -> list[str]:
    return [kind for _, kind, _ in seen["trace"]]


async def kept_follow_up(p: Any, wire: Failing) -> tuple[Any, int]:
    """A run that fails (``keep``) while a follow-up queues behind it."""
    p._config.after_failed_run = "keep"
    first = await p.submit("first")

    async def enqueue() -> int:
        return await queue(p, "followUp", "f1")

    follow, _ = await run_held(p, wire, enqueue)
    return first, follow


# ─── Idle admission with kept items ───────────────────────────────────────


@pytest.mark.usefixtures("stores")
@pytest.mark.parametrize("handoff", [None, "carry on"])
def test_an_idle_reset_behind_kept_items_runs_a_final_boundary_at_once(
    tmp_path: Path, handoff: str | None
) -> None:
    """Pi ``admitSubmission``: idle with queued items, the reset queues
    behind them and a final boundary runs in the same commit; the follow-up
    it selects starts a run in the reset's context."""
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Failing()
        async with await create(path, wire) as p:
            first, follow = await kept_follow_up(p, wire)
            seen = await state(p)
            assert seen["submissions"][follow]["status"] == "queued"
            assert seen["live"]["runFailure"]["reason"] == "model_error"

            row = (await reset(p, handoff)).to_tree()
            # Pi reports a write placed by the boundary as done.
            assert row["status"] == "done" and row["type"] == "write"
            seen = await state(p)
            assert seen["items"] == []
            placed = seen["submissions"][follow]
            assert placed["status"] == "placed"
            successor = placed["runId"]
            assert successor != first.generation_task_id
            assert seen["latest"] == successor
            run = seen["runs"][successor]
            assert run["inputs"] == [follow] and run["active"] is True
            # The run opens at the reset, the first entry the boundary placed.
            assert run["first"] == row["entry"] < placed["entry"]
            assert kinds(seen)[-2:] == ["pi.reset", "pi.user"]
            # The commit that starts a run removes the failure (Pi startRun).
            assert "runFailure" not in (seen["live"] or {})

            result = await p.resume()
            assert result.task_id == successor
            assert result.inspection.outcome == "completed"
            expected = [("user", "f1")]
            if handoff is not None:
                expected.insert(0, ("user", handoff))
            assert wire.texts(1) == expected
            assert len(wire.bodies) == 2
            seen = await state(p)
            assert seen["submissions"][follow]["status"] == "done"
            assert settled(
                seen["submissions"][first.submission_id],
                "model_error",
                seen["submissions"][first.submission_id].get("detail"),
            )
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_an_idle_reset_behind_a_kept_write_places_both_and_starts_no_run(
    tmp_path: Path,
) -> None:
    """Only writes queued: the boundary places them in ID order (the kept
    write, then the reset) and starts no run; a request ID replays."""
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Failing()
        async with await create(path, wire) as p:
            p._config.after_failed_run = "keep"
            await p.submit("first")

            async def enqueue() -> int:
                return await queue(
                    p, "write", {"kind": "note", "model": [inbox_user("w1")]}
                )

            note, _ = await run_held(p, wire, enqueue)
            before = await state(p)
            row = (await reset(p, key="r1")).to_tree()
            assert row["status"] == "done"
            seen = await state(p)
            assert seen["items"] == []
            assert seen["submissions"][note]["status"] == "done"
            assert seen["submissions"][note]["entry"] < row["entry"]
            assert kinds(seen)[-2:] == ["note", "pi.reset"]
            assert seen["runs"].keys() == before["runs"].keys()
            assert seen["live"] == before["live"]
            assert texts(await view(p)) == []
            again = (await reset(p, key="r1")).to_tree()
            assert again == row
            assert await state(p) == seen
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


def inbox_user(value: str) -> Any:
    from test_inbox_boundaries import user

    return user(value)


@pytest.mark.usefixtures("stores")
def test_continue_places_a_reset_a_failed_run_kept_and_finds_nothing_to_answer(
    tmp_path: Path,
) -> None:
    """Pi harness-continue: the kept reset lands at the continue's boundary,
    and the context it starts holds nothing to answer."""
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Failing()
        async with await create(path, wire) as p:
            p._config.after_failed_run = "keep"
            first = await p.submit("first")

            async def enqueue() -> Any:
                return await reset(p)

            kept, _ = await run_held(p, wire, enqueue)
            assert kept.to_tree()["status"] == "queued"
            seen = await state(p)
            assert settled(
                seen["submissions"][first.submission_id],
                "model_error",
                seen["submissions"][first.submission_id].get("detail"),
            )
            assert [i["id"] for i in seen["items"]] == [kept.id]

            cont = await p.submit_continue()
            await p.resume()
            seen = await state(p)
            assert settled(seen["submissions"][cont.submission_id], "nothing_to_answer")
            assert seen["items"] == []
            assert seen["submissions"][kept.id]["status"] == "done"
            assert texts(await view(p)) == []
            assert len(wire.bodies) == 1
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_a_reset_that_cut_the_run_is_kept_by_the_run_its_follow_up_starts(
    tmp_path: Path,
) -> None:
    """Pi harness-run-failure: the reset ends the run ``reset`` at the
    postTools boundary; the follow-up queued after it starts a run in the
    same commit, which keeps the failure until a later run starts."""
    registry = tools(tmp_path)
    path = tmp_path / "s.sqlite"

    async def exercise() -> None:
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools=registry
        ) as p:
            first = await p.submit("go")

            async def enqueue() -> tuple[int, int]:
                queued = await reset(p)
                return queued.id, await queue(p, "followUp", "next")

            (reset_id, follow), _ = await run_held(p, wire, enqueue)
            seen = await state(p)
            assert settled(seen["submissions"][first.submission_id], "reset")
            assert seen["submissions"][reset_id]["status"] == "done"
            successor = seen["submissions"][follow]["runId"]
            assert seen["runs"][successor]["inputs"] == [follow]
            assert seen["submissions"][follow]["status"] == "done"
            failure = seen["live"]["runFailure"]
            assert failure["inputs"] == [first.submission_id]
            assert failure["reason"] == "reset"
            assert failure["taskId"] == first.generation_task_id
            assert kinds(seen)[-3:] == ["pi.reset", "pi.user", "pi.assistant"]
            assert wire.texts(1) == [("user", "next")]

            # The next run clears it.
            await p.submit("later")
            assert "runFailure" not in ((await state(p))["live"] or {})
            await p.resume()
            seen = await state(p)
        assert await reopened_twice(path, registry) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


# ─── Busy without a live generation: after-run tasks and onYield ──────────


def test_a_reset_queued_while_after_run_tasks_run_lands_after_them(
    tmp_path: Path,
) -> None:
    """Pi harness-after-run: the run is busy until its tasks end; the reset
    queues and the final boundary that ends the run places it."""
    from test_after_run import Probe
    from test_product_after_run import agent_source, until
    from tool_support import CountedWire

    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    probe = Probe()
    gate = probe.gate = threading.Event()
    agent = agent_source(registry, probe)

    async def scenario() -> None:
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent,
        ) as p:
            await p.submit("go")
            running = asyncio.create_task(p.resume())
            try:
                await until(probe.entered.is_set)
                queued = await reset(p)
                assert queued.to_tree()["status"] == "queued"
                assert "pi.reset" not in kinds(await state(p))
            finally:
                gate.set()
            await running
            seen = await state(p)
            assert kinds(seen)[-2:] == ["test.tests", "pi.reset"]
            assert seen["submissions"][queued.id]["status"] == "done"
            assert seen["items"] == []
            assert texts(await view(p)) == []

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_queued_reset_drops_an_on_yield_continuation(tmp_path: Path) -> None:
    """Pi harness-inbox: the answer's commit declines the continuation for
    a queued reset; the run ends and the reset lands after the answer."""
    from test_yield_continuation import product_agent
    from tool_support import CountedWire, counts

    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    holder: dict[str, Any] = {}

    async def reset_then_continue(answer: Any, api_: Any, context: Any) -> Any:
        holder["reset"] = await reset(holder["p"])
        return {"continue": "more"}

    async def scenario() -> None:
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=product_agent(registry, None, reset_then_continue),
        ) as p:
            holder["p"] = p
            admission = await p.submit("a")
            result = await p.resume()
            assert result.status == "terminal"
            seen = await state(p)
            shown = [k for k in kinds(seen) if k != "pi.system"]
            assert shown == ["pi.user", "pi.assistant", "pi.reset"]
            assert seen["submissions"][admission.submission_id]["status"] == "done"
            assert holder["reset"].to_tree()["status"] == "queued"
            assert seen["submissions"][holder["reset"].id]["status"] == "done"
        assert counts(tmp_path)["providers"] == 1

    asyncio.run(asyncio.wait_for(scenario(), 30))


# ─── Summaries ────────────────────────────────────────────────────────────


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Any:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.session.close(timeout=10)


def fork_at_last(rig: Rig, cid: int) -> int:
    newest = rig.entries(cid)[-1]["id"]
    return int(
        rig.session.commit(
            lambda tx: tx.fork_conversation(cid, newest, {"kind": "ownerless"})
        ).id
    )


@pytest.mark.parametrize("where", ["root", "fork"])
def test_a_public_reset_while_it_summarizes_makes_the_summary_stale(
    rig: Rig, where: str
) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    root = conversation(rig.session, "1", "2", "3")
    cid = root if where == "root" else fork_at_last(rig, root)
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    try:
        assert wire.entered.wait(10)
        row = conversation_reset.reset(rig.session, cid).to_tree()
        assert row["status"] == "done"
    finally:
        wire.release.set()
    result = outcome(rig, task_id)
    stale = rig.submission(summary_id(result))
    assert (stale["status"], stale["reason"]) == ("unanswered", "stale")
    context = read_session_context(rig.session, cid)
    assert context.head is not None and context.head.to_tree()["kind"] == "pi.reset"
    if where == "fork":
        assert "pi.reset" not in [e["kind"] for e in rig.entries(root)]


def test_compacts_a_fork_whose_cut_falls_on_a_parent_entry(rig: Rig) -> None:
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    root = conversation(rig.session, "1", "2", "3")
    parent = rig.entries(root)
    fork = fork_at_last(rig, root)
    rig.run(task)
    result = outcome(rig, compact(rig.session, task, fork))
    placed = rig.submission(summary_id(result))
    assert placed["status"] == "done"
    context = read_session_context(rig.session, fork)
    head = context.head.to_tree() if context.head is not None else {}
    u3 = next(e for e in parent if e["kind"] == "pi.user" and "u3" in first_text(e))
    assert head["kind"] == "pi.compaction" and head["head"] == u3["id"]
    assert head["conversationId"] == fork
    assert "pi.compaction" not in [e["kind"] for e in rig.entries(root)]


def test_a_summary_queued_in_a_fork_may_cut_at_a_parent_entry(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary check of a queued summary's head follows the fork's
    visibility (DE30c's ``visible_entry``), as Pi places such a summary."""
    from pipy_harness.native.durable import compaction_placement, write_admission
    from pipy_harness.native.durable.compaction import summary_entry
    from pipy_harness.native.durable.inbox import prepare_boundary
    from pipy_harness.native.durable.session_core import AsyncTx

    root = conversation(rig.session, "1", "2", "3")
    parent = rig.entries(root)
    fork = fork_at_last(rig, root)
    u3 = next(e for e in parent if e["kind"] == "pi.user" and "u3" in first_text(e))
    entry = summary_entry(u3["id"], "S", "manual")

    async def generating(_tx: AsyncTx, _cid: int) -> bool:
        return True  # a live generation in the fork: the summary queues

    monkeypatch.setattr(write_admission, "_generating", generating)

    async def admit(tx: AsyncTx) -> int:
        modes = inbox.DEFAULT_QUEUE_MODES
        return await compaction_placement.admit_summary(tx, fork, 99, entry, modes)

    async def prepare(tx: AsyncTx) -> Any:
        return await prepare_boundary(tx, fork, inbox.DEFAULT_QUEUE_MODES)

    async def admit_then_prepare() -> tuple[int, Any]:
        sid: int = await rig.session.acommit(admit)
        return sid, await rig.session.acommit(prepare)

    sid, boundary = asyncio.run(admit_then_prepare())
    assert rig.submission(sid)["status"] == "queued"
    assert [item["id"] for item in boundary.queued] == [sid]
    assert sid not in boundary.unusable
    # A head past the fork point stays unusable.
    rig.session.commit(lambda tx: tx.append_entry(root, {"kind": "note"}))
    later = rig.entries(root)[-1]["id"]
    past = summary_entry(later, "S", "manual")

    async def admit_past(tx: AsyncTx) -> int:
        modes = inbox.DEFAULT_QUEUE_MODES
        return await compaction_placement.admit_summary(tx, fork, 100, past, modes)

    async def past_then_prepare() -> tuple[int, Any]:
        sid: int = await rig.session.acommit(admit_past)
        return sid, await rig.session.acommit(prepare)

    other, boundary = asyncio.run(past_then_prepare())
    assert other in boundary.unusable and sid not in boundary.unusable


@pytest.mark.parametrize("order", ["summary first", "reset first"])
def test_a_public_reset_queued_after_a_summary_lands_last_and_one_before_makes_it_stale(
    product: Product,  # noqa: F811
    order: str,
) -> None:
    barrier = Barrier()
    registry = held_tools(product.tmp_path, barrier)

    async def exercise() -> None:
        wire = Script(tool_at={3}, hold_at=3)
        async with await product.open(wire, registry) as p:
            await product.turns("1", "2", "3")
            barrier.gate.set()
            wire.gate.clear()
            await p.submit("use a tool")
            barrier.gate.clear()
            running = asyncio.create_task(p.resume())
            assert await asyncio.to_thread(wire.reached.wait, 10)
            try:
                if order == "reset first":
                    rid = (await reset(p, "ctx")).id
                task_id = await product.admit()
                wire.gate.set()
                sid = summary_id(await product.outcome(task_id))
                assert await asyncio.to_thread(barrier.reached.wait, 10)
                assert (await state(p))["submissions"][sid]["status"] == "queued"
                if order == "summary first":
                    rid = (await reset(p, "ctx")).id
            finally:
                wire.gate.set()
                barrier.gate.set()
            await running
            seen = await state(p)
            assert seen["submissions"][rid]["status"] == "done"
            row = seen["submissions"][sid]
            if order == "summary first":
                assert row["status"] == "done"
                assert kinds(seen)[-2:] == ["pi.compaction", "pi.reset"]
            else:
                assert (row["status"], row["reason"]) == ("unanswered", "stale")
                assert "pi.compaction" not in kinds(seen)
                assert kinds(seen)[-1] == "pi.reset"
            assert seen["items"] == []
            assert texts(await view(p)) == [("user", "ctx")]

    asyncio.run(asyncio.wait_for(exercise(), 60))


# ─── SIGKILL around the idle-boundary reset commit ────────────────────────

_CHILD = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_inbox_boundaries import queue, run_held
from test_initial_submission_identity import create
from test_submission_settlement import Failing
from pipy_harness.native.durable import conversation_reset, sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    wire = Failing()
    product = await create(Path(sys.argv[2]), wire)
    product._config.after_failed_run = "keep"
    await product.submit("first")
    async def enqueue():
        return await queue(product, "followUp", "f1")
    await run_held(product, wire, enqueue)
    def stop(db):
        row = db.execute(
            f"SELECT id FROM {TABLES['submissions']} WHERE request_id = ?", ('"r1"',)
        ).fetchone()
        if row is None:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
    await asyncio.to_thread(
        conversation_reset.reset, product._session, product._conversation_id,
        request_id="r1",
    )
asyncio.run(run())
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sigkill_around_an_idle_reset_that_starts_a_kept_follow_up(
    tmp_path: Path, cut: str
) -> None:
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", _CHILD, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    async def exercise() -> None:
        seen = await reopened_twice(path, {})
        resets = [k for k in kinds(seen) if k == "pi.reset"]
        if cut == "before":
            assert resets == []
            (item,) = seen["items"]
            assert item["mode"] == "followUp"
        else:
            assert resets == ["pi.reset"] and seen["items"] == []
        wire = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            row = (await reset(p, key="r1")).to_tree()
            assert row["status"] == "done"
            seen = await state(p)
            assert [k for k in kinds(seen) if k == "pi.reset"] == ["pi.reset"]
            assert seen["items"] == []
            follow = next(
                r
                for r in seen["submissions"].values()
                if r.get("requestId") is None
                and r["type"] == "input"
                and r["status"] == "placed"
            )
            result = await p.resume()
            assert result.task_id == follow["runId"]
            assert result.inspection.outcome == "completed"
            assert len(wire.bodies) == 1 and wire.texts(0) == [("user", "f1")]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_bad_queue_modes_and_request_ids_are_refused_before_the_line(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipy_harness.native.durable.product_values import DurableProductError

    cid = conversation(rig.session, "1")
    before = rig.entries(cid)

    async def no_commit(*_args: object) -> None:
        raise AssertionError("the Session line was taken")

    monkeypatch.setattr(conversation_reset, "_commit", no_commit)
    with pytest.raises(ValueError):
        conversation_reset.reset(rig.session, cid, queue_modes=("x", "y"))  # type: ignore[arg-type]
    with pytest.raises(DurableProductError):
        conversation_reset.reset(rig.session, cid, request_id=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        asyncio.run(conversation_reset.areset(rig.session, cid, queue_modes="all"))  # type: ignore[arg-type]
    assert rig.entries(cid) == before
