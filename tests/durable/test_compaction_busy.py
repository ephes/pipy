"""DE29c: compaction while the conversation is busy (Pi ``harness-compaction.test.ts``).

Ports the Pi 1.5 "manual compaction" busy cases and "compaction and the
inbox" to native: a summary ready while a run is busy queues and is placed by
the run's next ``postTools`` or ``final`` boundary (also the one that ends a
run waiting for after-run tasks, U51); two summaries in one boundary land in
ID order, the one cutting before an earlier placed head settling ``stale``;
a reset queued before a summary makes it stale, one queued after it lands
last; an idle summary drains queued items a failed run kept and starts their
run; Conversation abort aborts a summarizing compaction and keeps a queued
summary; idle waits include a compaction.

The product drives the runs (its scheduler runs the rig's ``pi.compaction``
in place of the one product sessions register since DE29h); Memory and SQLite through the
``stores`` fixture, with dispatch-free reopens. The SIGKILL cuts of the new
commits are in ``test_compaction_busy_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from types import FrameType
from typing import Any, cast

import pytest
from compaction_task_support import (
    MANUAL,
    Summarizer,
    Tracker,
    abort_at_the_wire,
    conversation,
    definition,
    error,
    live,
    text,
)
from generation_support import SPEC
from test_inbox_boundaries import Script, queue, reopened_twice, state, user
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile, tools
from tool_support import Keyed

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import compact, define_compaction
from pipy_harness.native.durable.inspection_values import InspectionSupport
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.submissions import LIVE
from pipy_harness.sdk import DurableProductError

SUMMARY = f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"


class Policy:
    """A settings getter whose ``keepRecentTokens`` a test changes (Pi
    ``chat.setup.settings.compaction = …``); queued values are read by the
    selections in order, the last one stays. A generation's threshold check
    (DE29e) reads the same source and only peeks."""

    def __init__(self, *keeps: int) -> None:
        self.keeps = list(keeps) or [150]

    def __call__(self) -> HarnessSettings:
        frame: FrameType | None = sys._getframe(1)
        selecting = False
        while frame is not None and not selecting:
            code = frame.f_code
            selecting = code.co_name == "select" and code.co_filename.endswith(
                "compaction_task.py"
            )
            frame = frame.f_back
        if selecting and len(self.keeps) > 1:
            keep = self.keeps.pop(0)
        else:
            keep = self.keeps[0]
        return HarnessSettings(compaction={**MANUAL, "keepRecentTokens": keep})


class Product:
    """A product session whose scheduler runs this rig's ``pi.compaction``
    (its summarizer wire and policy) in place of the product's own.

    The native scheduler runs one phase at a time (DE05b): a compaction
    admitted while a run's request is in flight summarizes once that phase
    returns. It runs before the round's tool calls (created later) and
    before a held run's after-run tasks, while the run is still busy.
    """

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp_path = tmp_path
        self.path = tmp_path / "session.sqlite"
        self.summarizer = Summarizer()
        self.policy = Policy()
        self.task = define_compaction(
            SPEC,
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=self.summarizer,
            settings=lambda: self.policy(),
            queue_modes=("one-at-a-time", "one-at-a-time"),
        )
        real = TaskScheduler

        def own(definitions: Any) -> tuple[Any, ...]:
            # In place of the product's own definition (DE29h), so the rig
            # keeps its summarizer wire and policy getter.
            kept = (d for d in definitions if d.name != "pi.compaction")
            return (*kept, self.task)

        def scheduler(session: Any, definitions: Any, **kwargs: Any) -> Any:
            return real(session, own(definitions), **kwargs)

        monkeypatch.setattr(api, "TaskScheduler", scheduler)
        support = InspectionSupport

        def inspection(definitions: Any) -> Any:
            # Known to inspection, a compaction holds no product run.
            return support(own(definitions))

        monkeypatch.setattr(api, "InspectionSupport", inspection)
        self.p: Any = None
        self.tracker: Tracker | None = None

    async def open(self, wire: Any, registry: Any = None, agent: Any = None) -> Any:
        if registry is None:
            self.p = await create(self.path, wire)
        else:
            self.p = await api.create_durable_product_session(
                self.path,
                workspace=self.tmp_path,
                profile=profile(self.tmp_path, wire),
                tools=registry,
                **({} if agent is None else {"agent": agent}),
            )
        self.tracker = Tracker(self.p._session)
        return self.p

    async def turns(self, *labels: str) -> None:
        for label in labels:
            await self.p.submit(text(f"u{label}", 100))
            assert (await self.p.resume()).inspection.outcome == "completed"

    async def admit(self) -> int:
        cid = self.p._conversation_id
        return int(await asyncio.to_thread(compact, self.p._session, self.task, cid))

    async def outcome(self, task_id: int) -> dict[str, Any]:
        assert self.tracker is not None
        terminal = await asyncio.to_thread(self.tracker.wait, task_id)
        return cast(dict[str, Any], terminal["outcome"])


@pytest.fixture
def product(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores: Any,  # noqa: F811
) -> Product:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    return Product(tmp_path, monkeypatch)


def kinds(seen: dict[str, Any]) -> list[str]:
    return [kind for _, kind, _ in seen["trace"]]


def summary_id(result: dict[str, Any]) -> int:
    assert result["status"] == "completed", result
    return int(result["result"]["submissionId"])


class Barrier:
    """Holds the round's tool call at its invocation until released."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.gate = threading.Event()

    def __call__(self, _cut: str) -> None:
        self.reached.set()
        assert self.gate.wait(10)


def held_tools(root: Path, barrier: Barrier | None = None) -> Any:
    def port(root: Path, name: str, terminate: bool = False) -> Keyed:
        if barrier is None or name != "keyed":
            return Keyed(root, name, terminate=terminate)
        return Keyed(root, name, barrier, "invoke-before-effect", terminate=terminate)

    return tools(root, port_type=port)


async def busy_round(
    product: Product, wire: Script, compactions: int = 1
) -> tuple[asyncio.Task[Any], list[int]]:
    """A run whose request answers with a tool call; ``compactions`` are
    admitted while that request is in flight."""
    wire.gate.clear()
    await product.p.submit("use a tool")
    running = asyncio.create_task(product.p.resume())
    assert await asyncio.to_thread(wire.reached.wait, 10)
    try:
        ids = [await product.admit() for _ in range(compactions)]
    finally:
        wire.gate.set()
    return running, ids


def test_places_a_summary_queued_while_busy_at_post_tools_and_continues_compacted(
    product: Product,
) -> None:
    registry = held_tools(product.tmp_path)

    async def exercise() -> None:
        wire = Script(tool_at={3}, hold_at=3)
        async with await product.open(wire, registry) as p:
            await product.turns("1", "2", "3")
            running, (task_id,) = await busy_round(product, wire)
            assert (await running).inspection.outcome == "completed"
            sid = summary_id(await product.outcome(task_id))
            seen = await state(p)
            row = seen["submissions"][sid]
            assert row["status"] == "done"
            # Placed by the postTools boundary: after the tool result, before
            # the continuation's answer.
            assert kinds(seen)[-3:] == [
                "pi.tool-result",
                "pi.compaction",
                "pi.assistant",
            ]
            assert row["entry"] == seen["trace"][-2][0]
            assert seen["trace"][-2][2] == (SUMMARY,)
            assert seen["items"] == []
            # The continuation request opens with the summary, ahead of the
            # kept turn and its tool call (#10904).
            texts = wire.texts(4)
            assert texts[0] == ("user", SUMMARY)
            assert ("user", "use a tool") in texts
            assert all(text("u1", 100) != content for _, content in texts)
            assert len(product.summarizer.calls) == 1
        assert await reopened_twice(product.path, registry) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize(
    ("order", "keeps", "stale"),
    [
        ("before", (150, 350), True),
        ("at", (150, 150), False),
        ("after", (350, 150), False),
    ],
)
def test_places_two_queued_summaries_in_one_boundary(
    product: Product, order: str, keeps: tuple[int, int], stale: bool
) -> None:
    registry = held_tools(product.tmp_path)

    async def exercise() -> None:
        wire = Script(tool_at={5}, hold_at=5)
        async with await product.open(wire, registry) as p:
            await product.turns("1", "2", "3", "4", "5")
            product.policy.keeps = list(keeps)
            running, task_ids = await busy_round(product, wire, 2)
            await running
            ids = [summary_id(await product.outcome(t)) for t in task_ids]
            seen = await state(p)
            rows = [seen["submissions"][sid] for sid in ids]
            assert [r["status"] for r in rows] == [
                "done",
                "unanswered" if stale else "done",
            ]
            if stale:
                assert rows[1]["reason"] == "stale"
            # One postTools boundary placed them in ID order.
            placed = [r["entry"] for r in rows if r["status"] == "done"]
            trace = [eid for eid, _, _ in seen["trace"]]
            start = trace.index(placed[0])
            assert trace[start : start + len(placed)] == placed
            assert kinds(seen)[start - 1] == "pi.tool-result"
            # The context starts at the furthest head: the later summary.
            assert seen["items"] == []
            assert len(product.summarizer.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("order", ["summary first", "reset first"])
def test_a_reset_queued_after_the_summary_lands_last_and_one_before_it_makes_it_stale(
    product: Product, order: str
) -> None:
    reset = {"kind": "app.reset", "head": "self", "model": [user("ctx")]}
    barrier = Barrier()
    registry = held_tools(product.tmp_path, barrier)

    async def exercise() -> None:
        wire = Script(tool_at={3}, hold_at=3)
        async with await product.open(wire, registry) as p:
            await product.turns("1", "2", "3")
            # Two automatic attempts failed before.
            failure = {"taskId": 1, "trigger": "threshold", "error": "no"}
            failure["failures"] = 2

            async def failed(tx: Any) -> None:
                found = await tx.doc(LIVE, conversation_id=p._conversation_id)
                found["compactionFailure"] = failure

            await p._session.acommit(failed)
            barrier.gate.set()
            wire.gate.clear()
            await p.submit("use a tool")
            barrier.gate.clear()
            running = asyncio.create_task(p.resume())
            assert await asyncio.to_thread(wire.reached.wait, 10)
            try:
                if order == "reset first":
                    rid = await queue(p, "write", reset)
                task_id = await product.admit()
                wire.gate.set()
                # The compaction summarizes before the tool call runs.
                sid = summary_id(await product.outcome(task_id))
                assert await asyncio.to_thread(barrier.reached.wait, 10)
                seen = await state(p)
                assert seen["submissions"][sid]["status"] == "queued"
                # Only a summary that lands ends the count of failures.
                assert seen["live"]["compactionFailure"] == failure
                if order == "summary first":
                    rid = await queue(p, "write", reset)
            finally:
                wire.gate.set()
                barrier.gate.set()
            await running
            seen = await state(p)
            assert seen["submissions"][rid]["status"] == "done"
            row = seen["submissions"][sid]
            if order == "summary first":
                assert "compactionFailure" not in seen["live"]
                assert row["status"] == "done"
                assert kinds(seen)[-2:] == ["pi.compaction", "app.reset"]
            else:
                assert seen["live"]["compactionFailure"] == failure
                assert (row["status"], row["reason"]) == ("unanswered", "stale")
                assert "pi.compaction" not in kinds(seen)
                assert kinds(seen)[-1] == "app.reset"
            assert seen["items"] == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_places_a_summary_at_the_boundary_ending_a_run_held_for_after_run_tasks(
    product: Product,
) -> None:
    """U51: a summary that queued while the run waits for its after-run
    tasks is placed by the final boundary that ends the run."""
    from test_after_run import Probe
    from test_product_after_run import agent_source
    from tool_support import CountedWire

    registry = tools(product.tmp_path)
    probe = Probe()
    gate = probe.gate = threading.Event()
    agent = agent_source(registry, probe)
    product.policy.keeps = [1]

    async def exercise() -> None:
        wire = CountedWire(product.tmp_path, ())
        async with await product.open(wire, registry, agent) as p:
            wire.release.clear()
            await p.submit(text("input", 100))
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 10)
                task_id = await product.admit()
                wire.release.set()
                sid = summary_id(await product.outcome(task_id))
                assert await asyncio.to_thread(probe.entered.wait, 10)
                seen = await state(p)
                assert seen["submissions"][sid]["status"] == "queued"
                (run,) = seen["runs"].values()
                assert run["active"] is True and "afterRun" in run
            finally:
                wire.release.set()
                gate.set()
            await running
            seen = await state(p)
            row = seen["submissions"][sid]
            assert row["status"] == "done"
            # After the after-run task's entry, by the run-ending boundary.
            assert kinds(seen)[-2:] == ["test.tests", "pi.compaction"]
            assert seen["items"] == []
            (run,) = seen["runs"].values()
            assert run["active"] is False

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_idle_summary_places_items_a_failed_run_kept_and_starts_their_run(
    product: Product,
) -> None:
    """Pi "runs follow-ups left by a failed run after placing the summary"
    and "places an older queued summary and the current one together when
    idle admission drains the inbox"."""

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            # A continue with nothing to answer fails; what was queued while
            # it waited stays queued (keep).
            failed = await p.submit_continue()
            follow = await queue(p, "followUp", "follow-up")
            note = await queue(p, "write", {"kind": "note", "model": [user("w1")]})
            await p.resume()
            seen = await state(p)
            assert seen["live"]["runFailure"]["taskId"] == failed.generation_task_id
            assert [i["id"] for i in seen["items"]] == [follow, note]
            requests = len(wire.bodies)

            # Idle: the scheduler runs the compaction outside a product run.
            assert p._scheduler is not None
            p._scheduler.resume()
            task_id = await product.admit()
            sid = summary_id(await product.outcome(task_id))
            await p._scheduler.apause()
            seen = await state(p)
            assert seen["submissions"][sid]["status"] == "done"
            assert seen["submissions"][note]["status"] == "done"
            # Writes first in ID order, then the follow-up, which starts a run.
            placed = [seen["submissions"][s]["entry"] for s in (note, sid)]
            assert placed == sorted(placed)
            successor = seen["submissions"][follow]["runId"]
            assert successor != failed.generation_task_id
            assert seen["latest"] == successor
            assert seen["runs"][successor]["inputs"] == [follow]
            assert seen["runs"][successor]["first"] == placed[0]
            assert seen["submissions"][follow]["entry"] > placed[-1]
            assert "runFailure" not in (seen["live"] or {})
            assert seen["items"] == []

            result = await p.resume()
            assert result.task_id == successor
            assert result.inspection.outcome == "completed"
            assert (await state(p))["submissions"][follow]["status"] == "done"
            # The run's request opens with the summary and carries the follow-up.
            assert len(wire.bodies) == requests + 1
            texts = wire.texts(requests)
            assert texts[0] == ("user", SUMMARY)
            assert ("user", "follow-up") in texts

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_submit_queues_on_the_run_an_idle_compaction_drives(
    product: Product,
) -> None:
    """DE43c3: an idle ``compact()`` holds the product control while it drives
    the run of the items a failed run kept. A ``submit()`` meanwhile meets
    that active run on the Session line and queues (Pi ``admitSubmission``)."""

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            await p.submit_continue()
            follow = await queue(p, "followUp", "follow-up")
            await p.resume()
            requests = len(wire.bodies)
            wire.hold_at = requests
            wire.reached.clear()
            wire.gate.clear()
            compacting = asyncio.create_task(p.compact())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 10)
                busy, other = await asyncio.wait_for(
                    asyncio.gather(
                        p.submit("busy", request_id="busy", when_idle="reject"),
                        p.submit("other", request_id="other"),
                    ),
                    10,
                )
                assert (busy.entry_id, busy.generation_task_id) == (None, None)
                assert (other.entry_id, other.generation_task_id) == (None, None)
                # A continue meets the same active run: busy, nothing written.
                rows = len((await state(p))["submissions"])
                with pytest.raises(DurableProductError, match="busy"):
                    await asyncio.wait_for(p.submit_continue(request_id="c"), 10)
                assert len((await state(p))["submissions"]) == rows
            finally:
                wire.gate.set()
            await compacting
            seen = await state(p)
            assert seen["submissions"][follow]["status"] == "done"
            # The compaction drives the runs that run's ending starts.
            for receipt in (busy, other):
                row = seen["submissions"][receipt.submission_id]
                assert row["status"] == "done", row
            sent = [wire.texts(n)[-1] for n in range(requests, len(wire.bodies))]
            assert sent == [("user", "follow-up"), ("user", "busy"), ("user", "other")]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_host_commit_refuses_a_fresh_start_while_an_idle_compaction_executes(
    product: Product,
) -> None:
    """DE43c3: an idle ``compact()`` owns execution like a resume; a host
    commit holding the Session line cannot wait for it, so a fresh start
    refuses before any write instead of being run by that compaction."""

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            await product.turns("1", "2", "3")
            requests = len(wire.bodies)
            product.summarizer.release.clear()
            product.summarizer.entered.clear()
            compacting = asyncio.create_task(p.compact())
            try:
                assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
                rows = len((await state(p))["submissions"])
                with pytest.raises(DurableProductError, match="already_admitted"):
                    await p.commit(lambda tx: tx.submit("host", request_id="h"))
                with pytest.raises(DurableProductError, match="busy"):
                    await p.commit(lambda tx: tx.submit_continue())
                assert len((await state(p))["submissions"]) == rows
            finally:
                product.summarizer.release.set()
            await compacting
            # The compaction ran nothing of the host's.
            assert len(wire.bodies) == requests
            admitted = await p.commit(lambda tx: tx.submit("host", request_id="h"))
            assert admitted.generation_task_id is not None
            assert len(wire.bodies) == requests
            assert (await p.resume()).task_id == admitted.generation_task_id
            assert wire.texts(len(wire.bodies) - 1)[-1] == ("user", "host")

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_host_commit_refuses_a_fresh_start_before_a_pending_compaction_drives(
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3: a ``compact()`` admitted during a resume drives what is left
    once that resume returns. Until its result the host commit refuses a
    fresh start, also in the handoff before the drive holds the control. An
    ordinary fresh start is admitted; the drive then runs nothing and the
    compaction waits for the next explicit resume (round 17)."""

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            await product.turns("1", "2", "3")
            await p.submit("busy turn")
            ran, release = asyncio.Event(), asyncio.Event()
            run_once = p._run

            async def finishing(*args: Any, **kwargs: Any) -> Any:
                result = await run_once(*args, **kwargs)
                ran.set()
                await release.wait()
                return result

            handoff, drive = asyncio.Event(), asyncio.Event()
            result_of = p._compaction_result

            async def handed_off(task_id: int) -> Any:
                handoff.set()
                await drive.wait()
                return await result_of(task_id)

            monkeypatch.setattr(p, "_run", finishing)
            running = asyncio.create_task(p.resume())
            try:
                await asyncio.wait_for(ran.wait(), 20)
                monkeypatch.setattr(p, "_run", run_once)
                monkeypatch.setattr(p, "_compaction_result", handed_off)
                compacting = asyncio.create_task(p.compact())
                await asyncio.wait_for(handoff.wait(), 10)
                release.set()
                await asyncio.wait_for(running, 10)
                # The resume ended; the compaction has not driven yet.
                rows = len((await state(p))["submissions"])
                with pytest.raises(DurableProductError, match="already_admitted"):
                    await p.commit(lambda tx: tx.submit("host"))
                assert len((await state(p))["submissions"]) == rows
                # An ordinary fresh start is admitted; the handoff then
                # leaves the compaction to the next explicit resume.
                requests = len(wire.bodies)
                admitted = await asyncio.wait_for(p.submit("ordinary"), 10)
                assert admitted.generation_task_id is not None
            finally:
                release.set()
                drive.set()
            for _ in range(50):
                await asyncio.sleep(0.01)
            assert not compacting.done()
            # The compaction ran nothing of it; the explicit resume does.
            assert len(wire.bodies) == requests
            assert (await p.resume()).task_id == admitted.generation_task_id
            assert any(
                ("user", "ordinary") in wire.texts(n)
                for n in range(requests, len(wire.bodies))
            )
            outcome = await asyncio.wait_for(compacting, 20)
            assert outcome.status == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_refused_resume_leaves_its_compaction_to_the_next_resume(
    product: Product,
) -> None:
    """DE43c3 round 17: a ``compact()`` admitted during a ``resume()`` that
    refuses (an unknown retry selection) does not drive the fresh run that
    resume was asked for; only the next explicit resume executes it."""
    from pipy_harness.sdk import DurableRunSelection

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            await product.turns("1", "2", "3")
            admitted = await p.submit("fresh")
            requests = len(wire.bodies)
            refused = asyncio.create_task(
                p.resume(DurableRunSelection(999_999, "a" * 32))
            )
            await asyncio.sleep(0)
            compacting = asyncio.create_task(p.compact())
            with pytest.raises(DurableProductError):
                await asyncio.wait_for(refused, 10)
            for _ in range(50):
                await asyncio.sleep(0.01)
            assert not compacting.done()
            assert len(wire.bodies) == requests
            assert (await p.resume()).task_id == admitted.generation_task_id
            assert any(
                ("user", "fresh") in wire.texts(n)
                for n in range(requests, len(wire.bodies))
            )
            outcome = await asyncio.wait_for(compacting, 20)
            assert outcome.status == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_later_compact_does_not_move_a_submit_behind_its_resume(
    product: Product,
) -> None:
    """DE43c3: ``submit()``, ``resume()`` and ``compact()`` in that order. The
    submit keeps its place ahead of the resume, which runs it; the pending
    compaction does not hold it back."""

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            await product.turns("1", "2", "3")
            requests = len(wire.bodies)
            first = asyncio.create_task(p.submit("next"))
            running = asyncio.create_task(p.resume())
            compacting = asyncio.create_task(p.compact())
            admitted = await asyncio.wait_for(first, 20)
            result = await asyncio.wait_for(running, 20)
            await asyncio.wait_for(
                asyncio.gather(compacting, return_exceptions=True), 20
            )
            assert result.task_id == admitted.generation_task_id
            assert result.inspection.outcome == "completed"
            assert len(wire.bodies) == requests + 1
            assert wire.texts(requests)[-1] == ("user", "next")

    asyncio.run(asyncio.wait_for(exercise(), 60))


# ─── Without a product run: abort and idle waits ──────────────────────────


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Any:
    from test_compaction_task import Rig

    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.session.close(timeout=10)


def test_idle_waits_include_a_summarizing_compaction(rig: Any) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    assert wire.entered.wait(10)
    idle = threading.Event()

    def wait() -> None:
        asyncio.run(rig.scheduler.await_idle(cid))
        idle.set()

    waiter = threading.Thread(target=wait)
    waiter.start()
    try:
        assert not idle.wait(0.2)
    finally:
        wire.release.set()
    waiter.join(10)
    assert idle.is_set()
    assert rig.tracker.wait(task_id)["outcome"]["status"] == "completed"


def test_conversation_abort_aborts_a_summarizing_compaction_and_keeps_a_queued_summary(
    rig: Any,
) -> None:
    from pipy_harness.native.durable import inbox

    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    assert wire.entered.wait(10)
    try:
        assert len(live(rig.session, cid)["compactions"]) == 1
        abort_at_the_wire(
            rig.session,
            task_id,
            wire,
            lambda: rig.scheduler.aabort_conversation(cid),
        )
    finally:
        wire.release.set()
    assert rig.tracker.wait(task_id)["outcome"] == {"status": "aborted"}
    assert live(rig.session, cid) == {}
    assert "pi.compaction" not in [e["kind"] for e in rig.entries(cid)]

    # A summary queued behind an earlier write survives the abort; a
    # withdrawal settles it aborted.
    note = {"kind": "note", "model": [user("w1")]}

    def queued_write(tx: Any) -> int:
        row = tx.create_submission(
            {"conversationId": cid, "type": "write", "status": "queued"}
        )
        tx.doc(inbox.INBOX, conversation_id=cid)["items"].append(
            {"id": row.id, "mode": "write", "entry": note}
        )
        return int(row.id)

    rig.session.commit(queued_write)
    result = rig.tracker.wait(compact(rig.session, task, cid))["outcome"]
    sid = summary_id(result)
    assert rig.submission(sid)["status"] == "queued"
    asyncio.run(rig.scheduler.aabort_conversation(cid))
    assert rig.submission(sid)["status"] == "queued"
    assert rig.session.commit(lambda tx: inbox.withdraw(tx, cid, sid)) == "aborted"
    row = rig.submission(sid)
    assert (row["status"], row["reason"]) == ("unanswered", "aborted")
    page = rig.session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": cid}), 100)
    )
    assert "pi.compaction" not in [r.to_tree()["kind"] for r in page.items]


def test_a_handoff_executes_the_run_another_compactions_summary_starts(
    product: Product,
) -> None:
    """DE43c3 round 20: two ``compact()`` calls admitted during a resume whose
    run fails with a kept follow-up. The later one's handoff takes the
    control first and its drive executes both summaries; the run the earlier
    summary's drain starts is executed by that drive too (held at its request
    until the drive's summaries are terminal), so both calls return with the
    follow-up answered and no further ``resume()``."""

    async def exercise() -> None:
        wire = Script(tool_at={3}, hold_at=3)
        registry = held_tools(product.tmp_path)
        async with await product.open(wire, registry) as p:
            await product.turns("1", "2", "3")
            await p.submit_continue()
            follow = await p.follow_up("kept")
            ran, release = asyncio.Event(), asyncio.Event()
            run_once, result_of = p._run, p._compaction_result

            async def finishing(*args: Any, **kwargs: Any) -> Any:
                # The failing run returned; its resume is still registered.
                result = await run_once(*args, **kwargs)
                p._run = run_once
                ran.set()
                await release.wait()
                return result

            first_admitted, second_admitted = asyncio.Event(), asyncio.Event()
            let_first_go = asyncio.Event()

            async def held(task_id: int) -> Any:
                # The earlier compaction's handoff waits; the later one drives.
                if not first_admitted.is_set():
                    first_admitted.set()
                    await let_first_go.wait()
                else:
                    second_admitted.set()
                return await result_of(task_id)

            p._run = finishing
            p._compaction_result = held
            running = asyncio.create_task(p.resume())
            await asyncio.wait_for(ran.wait(), 10)
            first = asyncio.create_task(p.compact())
            await asyncio.wait_for(first_admitted.wait(), 10)
            second = asyncio.create_task(p.compact())
            await asyncio.wait_for(second_admitted.wait(), 10)
            wire.gate.clear()
            wire.reached.clear()
            product.summarizer.release.clear()
            release.set()
            try:
                await asyncio.wait_for(running, 10)
                assert await asyncio.to_thread(product.summarizer.entered.wait, 5)
                let_first_go.set()
                await asyncio.sleep(0.2)
                product.summarizer.release.set()
                if await asyncio.to_thread(wire.reached.wait, 2):
                    await asyncio.sleep(0.2)
            finally:
                wire.gate.set()
                product.summarizer.release.set()
                let_first_go.set()
            done, _ = await asyncio.wait({first, second}, timeout=10)
            try:
                assert done == {first, second}
            finally:
                if not first.done() or not second.done():
                    await p.resume()
            assert first.result().status == "completed"
            assert second.result().status == "completed"
            seen = await state(p)
            assert seen["submissions"][follow.submission_id]["status"] == "done"

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_idle_compact_follows_its_run_chain_in_order(
    product: Product,
) -> None:
    """DE43c3 round 21: an idle ``compact()`` whose summary drain starts the
    kept item's run also executes the runs that run's ending starts, one
    after another, even when its observer sees only the last of them: the
    chain is followed back to the summary, not just one link."""

    class Holds(Script):
        def __init__(self) -> None:
            super().__init__()
            self.holds = {i: (threading.Event(), threading.Event()) for i in (3, 4)}

        def post_json(self, url: str, **kwargs: Any) -> Any:
            hold = self.holds.get(len(self.bodies))
            if hold:
                hold[0].set()
                assert hold[1].wait(8)
            return super().post_json(url, **kwargs)

    async def exercise() -> None:
        wire = Holds()
        async with await product.open(wire) as p:
            await product.turns("1", "2", "3")
            failed = await p.submit_continue()
            await p.follow_up("kept")
            await p.resume()
            original = p._root_state
            ready, permit = asyncio.Event(), asyncio.Event()

            async def delay(root: Any, value: Any) -> Any:
                # The observer looks at the failed run only once the chain
                # moved past the kept item's run.
                if root["id"] == failed.generation_task_id:
                    ready.set()
                    await permit.wait()
                return await original(root, value)

            p._root_state = delay
            compacting = asyncio.create_task(p.compact())
            try:
                await asyncio.wait_for(ready.wait(), 5)
                assert await asyncio.to_thread(wire.holds[3][0].wait, 5)
                follow = await p.submit("first busy input")
                tail = await p.submit("second busy input")
                wire.holds[3][1].set()
                assert await asyncio.to_thread(wire.holds[4][0].wait, 5)
                permit.set()
                # Without the chain the observer pauses the scheduler here.
                await asyncio.sleep(0.3)
                wire.holds[4][1].set()
                await asyncio.wait_for(compacting, 5)
                for receipt in (follow, tail):
                    status = await p.submission_status(receipt.submission_id)
                    assert status.to_tree()["status"] == "done"
            finally:
                permit.set()
                for _reached, gate in wire.holds.values():
                    gate.set()

    asyncio.run(asyncio.wait_for(exercise(), 25))


def test_a_compaction_joining_a_drive_owns_the_runs_its_summary_starts(
    product: Product,
) -> None:
    """DE43c3 round 23: a second ``compact()`` admitted during the same resume
    commits after the drive read the live compactions. The scheduler runs its
    summary too; the run chain it starts belongs to the drive (any
    compaction's drain counts), so an input accepted on that chain runs
    before both calls return."""
    product.policy = Policy(100_000, 150)

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            await p.submit_continue()
            await p.follow_up("kept")
            run_once = p._run
            reached, release = asyncio.Event(), asyncio.Event()

            async def finish_resume(*args: Any, **kwargs: Any) -> Any:
                result = await run_once(*args, **kwargs)
                reached.set()
                await release.wait()
                return result

            p._run = finish_resume
            running = asyncio.create_task(p.resume())
            await asyncio.wait_for(reached.wait(), 10)
            p._run = run_once
            admit_once, result_once = p._admit_compaction, p._compaction_result
            root_once = p._root_state
            first_admitted, second_waiting = asyncio.Event(), asyncio.Event()
            sampled, observe = asyncio.Event(), asyncio.Event()
            seen: list[int] = []

            async def admit(instructions: Any, **kwargs: Any) -> Any:
                # The second admission commits after the drive's live read.
                if instructions == "second":
                    second_waiting.set()
                    await sampled.wait()
                return await admit_once(instructions, **kwargs)

            async def result(task_id: int) -> Any:
                if not seen:
                    seen.append(task_id)
                    first_admitted.set()
                return await result_once(task_id)

            async def root_state(*args: Any) -> Any:
                sampled.set()
                await observe.wait()
                return await root_once(*args)

            p._admit_compaction = admit
            p._compaction_result = result
            p._root_state = root_state
            wire.hold_at = len(wire.bodies)
            wire.reached.clear()
            wire.gate.clear()
            first = asyncio.create_task(p.compact("first"))
            await asyncio.wait_for(first_admitted.wait(), 10)
            second = asyncio.create_task(p.compact("second"))
            await asyncio.wait_for(second_waiting.wait(), 10)
            release.set()
            try:
                await asyncio.wait_for(running, 10)
                assert await asyncio.to_thread(wire.reached.wait, 6)
                tail = await p.submit("accepted on the compaction's run")
                assert tail.generation_task_id is None
                observe.set()
                await asyncio.sleep(0.3)
            finally:
                observe.set()
                wire.gate.set()
            await asyncio.wait_for(asyncio.gather(first, second), 10)
            row = (await state(p))["submissions"][tail.submission_id]
            assert row["status"] == "done"

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_a_drive_executes_a_run_a_late_summary_starts_before_its_pause(
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3 round 24: a compaction joining a handoff drive finishes its
    summary after the drive found nothing more to follow and before the
    scheduler pauses; the run that summary starts (and an input accepted
    on it) is executed by the drive after the pause, before both calls
    return."""
    from pipy_harness.native.durable.completed_projection import CompletedWatch

    product.policy = Policy(100_000, 150)

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            await p.submit_continue()
            await p.follow_up("kept")
            run_once = p._run
            reached, end_original = asyncio.Event(), asyncio.Event()

            async def finish_resume(*args: Any, **kwargs: Any) -> Any:
                result = await run_once(*args, **kwargs)
                reached.set()
                await end_original.wait()
                return result

            p._run = finish_resume
            running = asyncio.create_task(p.resume())
            await asyncio.wait_for(reached.wait(), 5)
            p._run = run_once
            admit_once, result_once = p._admit_compaction, p._compaction_result
            root_once = p._root_state
            first_admitted, second_waiting = asyncio.Event(), asyncio.Event()
            sampled, about_to_return = asyncio.Event(), asyncio.Event()
            return_result = asyncio.Event()

            async def admit(instructions: Any, **kwargs: Any) -> Any:
                if instructions == "second":
                    second_waiting.set()
                    await sampled.wait()
                return await admit_once(instructions, **kwargs)

            async def result(task_id: int) -> Any:
                first_admitted.set()
                return await result_once(task_id)

            async def root_state(*args: Any) -> Any:
                sampled.set()
                return await root_once(*args)

            drain_once = CompletedWatch.drain

            async def drain(watch: Any) -> Any:
                # The drive settled; hold it before its pause.
                if p._handoff_drives and not about_to_return.is_set():
                    about_to_return.set()
                    await return_result.wait()
                return await drain_once(watch)

            p._admit_compaction = admit
            p._compaction_result = result
            p._root_state = root_state
            monkeypatch.setattr(CompletedWatch, "drain", drain)
            wire.hold_at = len(wire.bodies)
            wire.reached.clear()
            wire.gate.clear()
            product.summarizer.release.clear()
            first = asyncio.create_task(p.compact("first"))
            await asyncio.wait_for(first_admitted.wait(), 5)
            second = asyncio.create_task(p.compact("second"))
            await asyncio.wait_for(second_waiting.wait(), 5)
            end_original.set()
            try:
                await asyncio.wait_for(running, 5)
                await asyncio.wait_for(about_to_return.wait(), 5)
                assert await asyncio.to_thread(product.summarizer.entered.wait, 5)
                product.summarizer.release.set()
                assert await asyncio.to_thread(wire.reached.wait, 5)
                tail = await p.submit("accepted on the compaction's run")
                assert tail.generation_task_id is None
                return_result.set()
            finally:
                end_original.set()
                return_result.set()
                product.summarizer.release.set()
                wire.gate.set()
            await asyncio.wait_for(asyncio.gather(first, second), 10)
            row = (await state(p))["submissions"][tail.submission_id]
            assert row["status"] == "done"

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_a_resume_executes_a_run_a_late_summary_starts_before_its_pause(
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3 round 25: during an ordinary ``resume()`` a ``compact()``
    summary drains the kept item and starts its run after the resume found
    no successor and before its scheduler pauses. The resume executes that
    run (and an input accepted on it) before it returns."""
    from pipy_harness.native.durable.completed_projection import CompletedWatch

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            await p.submit_continue()
            await p.follow_up("kept")
            at_drain, release_drain = asyncio.Event(), asyncio.Event()
            drain_once = CompletedWatch.drain

            async def delay(watch: Any) -> Any:
                # The resume settled; hold it before its pause.
                if not at_drain.is_set():
                    at_drain.set()
                    await release_drain.wait()
                return await drain_once(watch)

            monkeypatch.setattr(CompletedWatch, "drain", delay)
            wire.hold_at = len(wire.bodies)
            wire.reached.clear()
            wire.gate.clear()
            running = asyncio.create_task(p.resume())
            try:
                await asyncio.wait_for(at_drain.wait(), 5)
                compacting = asyncio.create_task(p.compact())
                assert await asyncio.to_thread(wire.reached.wait, 5)
                tail = await p.submit("accepted during resume")
                assert tail.generation_task_id is None
                release_drain.set()
                await asyncio.sleep(0.3)
            finally:
                release_drain.set()
                wire.gate.set()
            await asyncio.wait_for(asyncio.gather(running, compacting), 10)
            row = (await state(p))["submissions"][tail.submission_id]
            assert row["status"] == "done"

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_a_resume_returns_the_newest_run_a_late_summary_started(
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3 round 26: the run a late summary starts during an ordinary
    ``resume()`` finishes before that resume's pause. The resume returns the
    newest run's result, the one that answered the busy input, not the
    earlier run's."""
    from pipy_harness.native.durable.completed_projection import CompletedWatch

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            await p.submit_continue()
            await p.follow_up("kept")
            at_drain, release_drain = asyncio.Event(), asyncio.Event()
            drain_once = CompletedWatch.drain

            async def delay(watch: Any) -> Any:
                if not at_drain.is_set():
                    at_drain.set()
                    await release_drain.wait()
                return await drain_once(watch)

            monkeypatch.setattr(CompletedWatch, "drain", delay)
            wire.hold_at = len(wire.bodies)
            wire.reached.clear()
            wire.gate.clear()
            running = asyncio.create_task(p.resume())
            try:
                await asyncio.wait_for(at_drain.wait(), 5)
                compacting = asyncio.create_task(p.compact())
                assert await asyncio.to_thread(wire.reached.wait, 5)
                tail = await p.submit("accepted during resume")
                assert tail.generation_task_id is None
                wire.gate.set()
                async with asyncio.timeout(5):
                    while True:
                        row = (await state(p))["submissions"][tail.submission_id]
                        if row["status"] == "done":
                            break
                        await asyncio.sleep(0.01)
            finally:
                release_drain.set()
                wire.gate.set()
            result, _ = await asyncio.wait_for(asyncio.gather(running, compacting), 10)
            assert result.task_id == row["runId"]
            assert result.inspection.outcome == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 30))


class _LongBackoff(Policy):
    """``Policy`` with a 20 s retry backoff, so a failed summary sleeps."""

    def __call__(self) -> HarnessSettings:
        return HarnessSettings(
            compaction=super().__call__().compaction,
            retry={"baseDelayMs": 20000, "maxAgentDelayMs": 20000},
        )


async def _until_done(p: Any, submission_id: int) -> None:
    async with asyncio.timeout(5):
        while (await p.submission_status(submission_id)).to_tree()["status"] != "done":
            await asyncio.sleep(0.01)


def test_a_drive_following_a_late_run_leaves_a_later_compaction_to_its_call(
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3 round 34: after its pause a drive follows a run a late summary
    started, waiting for no compaction admitted since: a third compaction
    sleeping in its retry backoff stays pending for its own call, and the
    first ``compact()`` returns once the run it followed ended."""
    from pipy_harness.native.durable.completed_projection import CompletedWatch

    product.policy = _LongBackoff(100_000, 150)
    product.summarizer.answers = [error(503, "overloaded"), {"content": "SUMMARY"}]

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire) as p:
            p._config.after_failed_run = "keep"
            await product.turns("1", "2", "3")
            await p.submit_continue()
            await p.follow_up("kept")
            run_once = p._run
            reached, end_original = asyncio.Event(), asyncio.Event()

            async def finish_resume(*args: Any, **kwargs: Any) -> Any:
                result = await run_once(*args, **kwargs)
                reached.set()
                await end_original.wait()
                return result

            p._run = finish_resume
            running = asyncio.create_task(p.resume())
            await asyncio.wait_for(reached.wait(), 5)
            p._run = run_once
            admit_once, result_once = p._admit_compaction, p._compaction_result
            root_once = p._root_state
            first_admitted, second_waiting = asyncio.Event(), asyncio.Event()
            sampled, about_to_return = asyncio.Event(), asyncio.Event()
            return_result = asyncio.Event()
            third_sleeping = asyncio.Event()

            async def admit(instructions: Any, **kwargs: Any) -> Any:
                if instructions == "second":
                    second_waiting.set()
                    await sampled.wait()
                    await third_sleeping.wait()
                return await admit_once(instructions, **kwargs)

            async def result(task_id: int) -> Any:
                first_admitted.set()
                return await result_once(task_id)

            async def root_state(*args: Any) -> Any:
                sampled.set()
                return await root_once(*args)

            drain_once = CompletedWatch.drain

            async def drain(watch: Any) -> Any:
                # The drive settled; hold it before its pause.
                if p._handoff_drives and not about_to_return.is_set():
                    about_to_return.set()
                    await return_result.wait()
                return await drain_once(watch)

            p._admit_compaction = admit
            p._compaction_result = result
            p._root_state = root_state
            monkeypatch.setattr(CompletedWatch, "drain", drain)
            wire.hold_at = len(wire.bodies)
            wire.reached.clear()
            wire.gate.clear()
            product.summarizer.release.clear()
            first = asyncio.create_task(p.compact("first"))
            await asyncio.wait_for(first_admitted.wait(), 5)
            second = asyncio.create_task(p.compact("second"))
            await asyncio.wait_for(second_waiting.wait(), 5)
            end_original.set()
            try:
                await asyncio.wait_for(running, 5)
                await asyncio.wait_for(about_to_return.wait(), 5)
                third = await asyncio.to_thread(
                    compact, p._session, product.task, p._conversation_id, "third"
                )
                product.summarizer.release.set()
                # A third compaction sleeps in its retry backoff.
                tracker = product.tracker
                assert tracker is not None
                await asyncio.to_thread(tracker.wait, third, "sleeping")
                third_sleeping.set()
                assert await asyncio.to_thread(wire.reached.wait, 5)
                tail = await p.submit("accepted on the compaction's run")
                assert tail.generation_task_id is None
                return_result.set()
            finally:
                end_original.set()
                return_result.set()
                product.summarizer.release.set()
                wire.gate.set()
            await _until_done(p, tail.submission_id)
            # The first call returns; the sleeping compaction is not its.
            done, _ = await asyncio.wait({first}, timeout=1)
            assert first in done
            assert first.result().status == "completed"
        # The pending calls end with the session; collect them.
        await asyncio.gather(second, return_exceptions=True)

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_a_handoff_finished_by_another_drive_returns_without_driving(  # noqa: C901
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3 round 35: three ``compact()`` calls during a resume. The second
    one's handoff drives and finishes the first compaction too while the
    first call waits for the product control; once it has the control the
    first call returns its terminal result instead of starting a drive that
    waits on the third compaction's retry backoff."""
    from pipy_harness.native.durable.completed_projection import CompletedWatch

    product.policy = _LongBackoff(100_000, 100_000, 150)
    product.summarizer.answers = [error(503, "overloaded")]

    async def exercise() -> None:  # noqa: C901
        async with await product.open(Script()) as p:
            await product.turns("1", "2", "3")
            await p.submit("extra turn")
            run_once = p._run
            ran, return_run = asyncio.Event(), asyncio.Event()
            a_waiting, b_waiting, let_a_go = (asyncio.Event() for _ in range(3))
            b_controls, a_queued, let_b_drive = (asyncio.Event() for _ in range(3))
            late_waiting, let_late_admit = asyncio.Event(), asyncio.Event()
            late_admitted, late_sleeping = asyncio.Event(), asyncio.Event()
            ids: list[int] = []

            async def hold_resume(*args: Any, **kwargs: Any) -> Any:
                answer = await run_once(*args, **kwargs)
                p._run = run_once
                ran.set()
                await return_run.wait()
                return answer

            p._run = hold_resume
            resumer = asyncio.create_task(p.resume())
            await asyncio.wait_for(ran.wait(), 10)
            result_once, drive_once = p._compaction_result, p._drive_compaction
            start_once, admit_once = p._start_owned, p._admit_compaction

            async def admit(instructions: Any, **kwargs: Any) -> Any:
                if instructions == "late":
                    late_waiting.set()
                    await let_late_admit.wait()
                return await admit_once(instructions, **kwargs)

            async def disclose(task_id: int) -> Any:
                ids.append(task_id)
                if len(ids) == 1:
                    a_waiting.set()
                    await let_a_go.wait()
                elif len(ids) == 2:
                    b_waiting.set()
                else:
                    late_admitted.set()
                return await result_once(task_id)

            async def drive(task_id: int) -> Any:
                if task_id == ids[1]:
                    b_controls.set()
                    await let_b_drive.wait()
                return await drive_once(task_id)

            def start(body: Any) -> Any:
                if b_controls.is_set() and not let_b_drive.is_set():
                    a_queued.set()
                return start_once(body)

            drain_once = CompletedWatch.drain

            async def drain(watch: Any) -> Any:
                if p._handoff_drives and not late_sleeping.is_set():
                    let_late_admit.set()
                    await late_admitted.wait()
                    tracker = product.tracker
                    assert tracker is not None
                    await asyncio.to_thread(tracker.wait, ids[2], "sleeping")
                    late_sleeping.set()
                return await drain_once(watch)

            p._compaction_result = disclose
            p._drive_compaction = drive
            p._admit_compaction = admit
            a = asyncio.create_task(p.compact("a"))
            await asyncio.wait_for(a_waiting.wait(), 10)
            b = asyncio.create_task(p.compact("b"))
            await asyncio.wait_for(b_waiting.wait(), 10)
            c = asyncio.create_task(p.compact("late"))
            await asyncio.wait_for(late_waiting.wait(), 10)
            try:
                return_run.set()
                await asyncio.wait_for(resumer, 10)
                await asyncio.wait_for(b_controls.wait(), 10)
                p._start_owned = start
                let_a_go.set()
                await asyncio.wait_for(a_queued.wait(), 10)
                monkeypatch.setattr(CompletedWatch, "drain", drain)
                let_b_drive.set()
                await asyncio.wait_for(late_sleeping.wait(), 10)
                assert (await asyncio.wait_for(b, 10)).status == "completed"
                done, _ = await asyncio.wait([a], timeout=0.5)
                assert a in done
                assert a.result().status == "completed"
            finally:
                return_run.set()
                let_a_go.set()
                let_b_drive.set()
                let_late_admit.set()
                await p.close()
                await asyncio.gather(a, b, c, resumer, return_exceptions=True)

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_following_a_terminal_newer_run_leaves_the_scheduler_paused(
    product: Product,
) -> None:
    """DE43c3 round 35: when the run found after the pause has already ended,
    the follow-up pass only reads its result; it does not restart the
    scheduler (which would dispatch a compaction admitted since)."""
    product.policy = Policy(100_000, 150)

    async def exercise() -> None:
        async with await product.open(Script()) as p:
            await product.turns("1", "2", "3")
            older = await p.resume()
            await product.turns("4")
            newest = await p.resume()
            assert newest.task_id > older.task_id
            run_once = p._run
            product.summarizer.release.clear()
            product.summarizer.entered.clear()

            async def late_terminal(*args: Any, **kwargs: Any) -> Any:
                if not kwargs.get("live", True):
                    return await run_once(*args, **kwargs)
                result = await run_once(*args, **kwargs)
                assert result.task_id == newest.task_id
                await asyncio.to_thread(
                    compact, p._session, product.task, p._conversation_id, "late"
                )
                # As a first pass whose result preceded the newest run's end.
                return older

            p._run = late_terminal
            call = asyncio.create_task(p.compact("first"))
            try:
                done, _ = await asyncio.wait([call], timeout=2)
                assert call in done
                assert not product.summarizer.entered.is_set()
                assert call.result().status == "completed"
            finally:
                product.summarizer.release.set()
                await p.close()
                await asyncio.gather(call, return_exceptions=True)

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_a_newer_run_that_faulted_after_run_is_only_read_by_the_resume(
    product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE43c3 round 36: the run a late summary starts during a ``resume()``
    faults in its after-run task, keeping an input queued. The resume's
    follow-up pass reads that terminal run; it commits no deferred boundary
    and starts no further run, so the input stays queued and the result
    names that run."""
    from test_after_run import Probe
    from test_product_hold_cases import after_run_agent

    from pipy_harness.native.durable import product_hold
    from pipy_harness.native.durable.completed_projection import CompletedWatch

    async def exercise() -> None:
        wire = Script()
        async with await product.open(wire, {}, after_run_agent(Probe())) as p:
            await product.turns("1", "2", "3")
            await p.submit_continue()
            kept = await p.follow_up("kept")
            at_drain, release_drain = asyncio.Event(), asyncio.Event()
            drain_once = CompletedWatch.drain

            async def delay(watch: Any) -> Any:
                if not at_drain.is_set():
                    at_drain.set()
                    await release_drain.wait()
                return await drain_once(watch)

            monkeypatch.setattr(CompletedWatch, "drain", delay)
            wire.hold_at = len(wire.bodies)
            wire.reached.clear()
            wire.gate.clear()
            running = asyncio.create_task(p.resume())
            try:
                await asyncio.wait_for(at_drain.wait(), 5)
                compacting = asyncio.create_task(p.compact())
                assert await asyncio.to_thread(wire.reached.wait, 5)
                tail = await p.submit("must stay queued")
                assert tail.generation_task_id is None
                end_once = product_hold.end_held

                async def fail_once(*args: Any, **kwargs: Any) -> Any:
                    product_hold.end_held = end_once
                    raise RuntimeError("held ending failure")

                monkeypatch.setattr(product_hold, "end_held", fail_once)
                wire.gate.set()
                rid = await _until_terminal_run(p, kept.submission_id)
                current = await state(p)
                assert current["submissions"][tail.submission_id]["status"] == "queued"
            finally:
                wire.gate.set()
                release_drain.set()
            result, _ = await asyncio.wait_for(asyncio.gather(running, compacting), 10)
            current = await state(p)
            assert current["submissions"][tail.submission_id]["status"] == "queued"
            assert result.task_id == rid

    asyncio.run(asyncio.wait_for(exercise(), 30))


async def _until_terminal_run(p: Any, submission_id: int) -> int:
    async with asyncio.timeout(5):
        while True:
            current = await state(p)
            rid = current["submissions"][submission_id].get("runId")
            if rid and current["tasks"][rid] == "terminal":
                return int(rid)
            await asyncio.sleep(0.01)
