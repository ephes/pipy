"""DE29h: compaction in the product session (Pi ``Conversation.compact``).

The product registers its own ``pi.compaction`` definition, built from the
profile's generation inputs, with a ``settings`` policy source whose default
is Pi's values with ``enabled: false``. ``compact(instructions)`` admits a
manual compaction in one commit and drives the scheduler until it is
terminal; while a ``resume()`` executes, the running scheduler takes it and
its summary queues for the run's boundary. A reopened product admits a live
compaction (conversation-owned, or the one its generation waits for) and
its ``resume()`` drives it, also across a retry backoff.

Memory and SQLite through the ``stores`` fixture, with dispatch-free
reopens. The SIGKILL cuts are in ``test_compaction_product_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from compaction_task_support import MANUAL, Both, Summarizer, Tracker, error, text
from test_compaction_blocking import BLOCKING
from test_compaction_overflow import ENABLED, Scripted, overflow
from test_inbox_boundaries import Script, queue, reopened_twice, state
from test_initial_submission_identity import stores  # noqa: F401
from test_product_session import profile, tools

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import (
    HarnessSettings,
    resolve_settings,
)
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import compact as admit
from pipy_harness.native.durable.product_compaction import (
    DurableCompaction,
    product_settings,
)
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.sdk import (
    DurableAdmission,
    DurableProductError,
    UnsupportedDurableCapability,
)

SUMMARY = f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"
SETTINGS = HarnessSettings(compaction=MANUAL)


def both(run: Any = None, summarizer: Summarizer | None = None) -> Both:
    return Both(Script() if run is None else run, summarizer)


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))


async def create(path: Path, wire: Both, settings: Any = SETTINGS) -> Any:
    return await api.create_durable_product_session(
        path,
        workspace=path.parent,
        profile=profile(path.parent, wire),
        tools={},
        **({} if settings is None else {"settings": settings}),
    )


async def reopen(path: Path, wire: Both, settings: Any = SETTINGS) -> Any:
    return await api.open_durable_product_session(
        path,
        workspace=path.parent,
        profile=profile(path.parent, wire),
        tools={},
        settings=settings,
    )


async def turns(p: Any, *labels: str) -> None:
    for label in labels:
        await p.submit(text(f"u{label}", 100))
        assert (await p.resume()).inspection.outcome == "completed"


async def compactions(p: Any) -> list[dict[str, Any]]:
    def read() -> list[dict[str, Any]]:
        page = p._session._owner.storage.scan_tasks(TaskQuery({}), 100)
        rows = [row.to_tree() for row in page.items]
        return [row for row in rows if row["kind"] == "pi.compaction"]

    found: list[dict[str, Any]] = await p._read(read)
    return found


def kinds(seen: dict[str, Any]) -> list[str]:
    return [kind for _, kind, _ in seen["trace"]]


def run_texts(wire: Both, n: int) -> list[tuple[str, Any]]:
    texts: list[tuple[str, Any]] = wire.run.texts(n)
    return texts


def test_compacts_when_idle_and_the_next_request_starts_with_the_summary(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = both()
        async with await create(path, wire) as p:
            await turns(p, "1", "2", "3")
            result = await p.compact()
            assert type(result) is DurableCompaction
            assert result.status == "completed"
            assert result.entry_id is None and type(result.submission_id) is int
            assert result.to_tree() == {"submissionId": result.submission_id}
            seen = await state(p)
            # Placed at once (idle, empty inbox) through its write submission.
            assert seen["submissions"][result.submission_id]["status"] == "done"
            assert seen["trace"][-1][1:] == ("pi.compaction", (SUMMARY,))
            assert seen["live"] == {}
            assert seen["tasks"][result.task_id] == "terminal"
            assert len(wire.summarizer.calls) == 1
            assert len(wire.run.bodies) == 3
        assert await reopened_twice(path, {}) == seen
        async with await reopen(path, wire) as p:
            await turns(p, "4")
            assert run_texts(wire, 3)[0] == ("user", SUMMARY)

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_passes_the_instructions_to_the_summarizer(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    async def exercise() -> None:
        wire = both()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await turns(p, "1", "2", "3")
            result = await p.compact("keep the plan")
            assert result.status == "completed"
            [call] = wire.summarizer.calls
            assert "Additional focus: keep the plan" in json.dumps(call["body"])
            [row] = await compactions(p)
            assert row["input"] == {"reason": "manual", "instructions": "keep the plan"}

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_product_default_policy_is_pi_with_compaction_disabled(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    resolved = resolve_settings(product_settings(None))  # type: ignore[arg-type]
    assert dict(resolved.compaction) == {
        "enabled": False,
        "reserveTokens": 16384,
        "keepRecentTokens": 20000,
        "backgroundTokens": 32768,
    }

    async def exercise() -> None:
        wire = both()
        async with await create(tmp_path / "session.sqlite", wire, None) as p:
            await turns(p, "1", "2", "3")
            # A manual compaction ignores ``enabled``; under Pi's
            # keepRecentTokens this short history has nothing to compact.
            result = await p.compact()
            assert result.status == "completed" and result.to_tree() == {}
            assert wire.summarizer.calls == []
            assert kinds(await state(p)).count("pi.compaction") == 0

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("enabled", [False, True])
def test_settings_reach_the_generation_overflow_check(
    tmp_path: Path,
    stores: Any,  # noqa: F811
    enabled: bool,
) -> None:
    """A default product run takes the ordinary path on an overflow; with
    compaction enabled through ``settings`` the product's own definition
    compacts and retries the same attempt."""

    async def exercise() -> None:
        run = Scripted()
        wire = both(run)
        settings = HarnessSettings(compaction=ENABLED) if enabled else None
        async with await create(tmp_path / "session.sqlite", wire, settings) as p:
            await turns(p, "1", "2", "3")
            run.arm(overflow())
            await p.submit(text("u4", 100))
            result = await p.resume()
            found = await compactions(p)
            if enabled:
                assert result.inspection.outcome == "completed"
                [row] = found
                assert row["input"] == {"reason": "overflow"}
                assert row["owner"] == result.task_id
                assert len(wire.summarizer.calls) == 1
            else:
                assert result.inspection.outcome == "failed"
                assert found == [] and wire.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_compact_during_a_resume_queues_and_is_driven_to_its_outcome(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    async def exercise() -> None:
        run = Script(hold_at=3)
        wire = both(run)
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await turns(p, "1", "2", "3")
            run.gate.clear()
            await p.submit("busy")
            running = asyncio.create_task(p.resume())
            assert await asyncio.to_thread(run.reached.wait, 10)
            compacting = asyncio.create_task(p.compact())
            while not await compactions(p):
                await asyncio.sleep(0.01)
            run.gate.set()
            result = await compacting
            assert result.status == "completed"
            assert (await running).inspection.outcome == "completed"
            seen = await state(p)
            assert seen["submissions"][result.submission_id]["status"] == "done"
            assert kinds(seen).count("pi.compaction") == 1
            assert len(wire.summarizer.calls) == 1
            assert seen["live"] == {}

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_refusals_write_nothing(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = both()
        async with await create(path, wire) as p:
            with pytest.raises(DurableProductError) as caught:
                await p.compact()
            assert caught.value.code == "no_input"
            with pytest.raises(DurableProductError) as caught:
                await p.compact(instructions=3)
            assert caught.value.code == "invalid_request"
            with pytest.raises(UnsupportedDurableCapability):
                await p.compact(background=True)
            await turns(p, "1", "2", "3")
            # A run admitted but not executing: busy (resume() runs it).
            await p.submit("pending")
            with pytest.raises(DurableProductError) as caught:
                await p.compact()
            assert caught.value.code == "busy"
            assert await compactions(p) == []
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            with pytest.raises(DurableProductError) as caught:
                await p.compact()
            assert caught.value.code == "profile_required"
        with pytest.raises(UnsupportedDurableCapability):
            await reopen(path, wire, settings=object())
        assert wire.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_failed_compaction_returns_its_reason_and_records_the_failure(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    async def exercise() -> None:
        wire = both(summarizer=Summarizer(error(400, "bad request")))
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await turns(p, "1", "2", "3")
            result = await p.compact()
            assert result.status == "failed"
            assert result.reason == "model_error"
            assert result.error is not None
            assert result.error.startswith("Summarization failed:")
            assert result.to_tree() == {}
            seen = await state(p)
            assert seen["live"]["compactionFailure"] == {
                "taskId": result.task_id,
                "trigger": "manual",
                "error": result.error,
            }

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_reopen_drives_a_pending_compaction_beside_a_new_input(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = both()
        async with await create(path, wire) as p:
            await turns(p, "1", "2", "3")
            task = await asyncio.to_thread(
                admit,
                p._session,
                p._profile._compaction_definition(SETTINGS),
                p._conversation_id,
            )
        assert wire.summarizer.calls == []
        async with await reopen(path, wire) as p:
            # A live conversation compaction does not refuse an input.
            await p.submit("next")
            assert (await p.resume()).inspection.outcome == "completed"
            seen = await state(p)
            assert seen["tasks"][task] == "terminal"
            assert kinds(seen).count("pi.compaction") == 1
            assert len(wire.summarizer.calls) == 1
            assert seen["live"] == {}

    asyncio.run(asyncio.wait_for(exercise(), 60))


# A backoff long enough that the close always comes first.
BACKOFF = {"baseDelayMs": 1500, "maxAgentDelayMs": 1500}
RETRYING = HarnessSettings(compaction=MANUAL, retry=BACKOFF)


def test_reopen_drives_a_compaction_sleeping_in_its_retry_backoff(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        first = both(summarizer=Summarizer(error(503, "overloaded")))
        async with await create(path, first, RETRYING) as p:
            await turns(p, "1", "2", "3")
            tracker = Tracker(p._session)
            compacting = asyncio.create_task(p.compact())
            while not await compactions(p):
                await asyncio.sleep(0.01)
            [row] = await compactions(p)
            await asyncio.to_thread(tracker.wait, row["id"], "sleeping")
        with pytest.raises(DurableProductError) as caught:
            await compacting
        assert caught.value.code == "closed"
        assert len(first.summarizer.calls) == 1
        wire = both()
        async with await reopen(path, wire, RETRYING) as p:
            result = await p.resume()
            assert result.status == "terminal"
            seen = await state(p)
            assert seen["tasks"][row["id"]] == "terminal"
            assert seen["trace"][-1][1:] == ("pi.compaction", (SUMMARY,))
            assert len(wire.summarizer.calls) == 1
            assert seen["live"] == {}

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_reopen_drives_the_blocking_compaction_its_generation_waits_for(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"
    settings = HarnessSettings(compaction=BLOCKING, retry=BACKOFF)

    async def exercise() -> None:
        first = both(summarizer=Summarizer(error(503, "overloaded")))
        async with await create(path, first, settings) as p:
            await turns(p, "1", "2", "3")
            tracker = Tracker(p._session)
            await p.submit(text("u4", 600))
            running = asyncio.create_task(p.resume())
            while not await compactions(p):
                await asyncio.sleep(0.01)
            [row] = await compactions(p)
            assert row["input"] == {"reason": "threshold"}
            await asyncio.to_thread(tracker.wait, row["id"], "sleeping")
        with pytest.raises(DurableProductError):
            await running
        assert len(first.run.bodies) == 3
        wire = both()
        async with await reopen(path, wire, settings) as p:
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["tasks"][row["id"]] == "terminal"
            # The summary precedes the answer; the request is sent once.
            assert kinds(seen)[-2:] == ["pi.compaction", "pi.assistant"]
            assert len(wire.summarizer.calls) == 1
            assert len(wire.run.bodies) == 1
            assert run_texts(wire, 0)[0] == ("user", SUMMARY)

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_idle_compact_executes_the_runs_its_summary_drain_starts(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    async def exercise() -> None:
        run = Script()
        wire = both(run)
        async with await api.create_durable_product_session(
            tmp_path / "session.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
            settings=SETTINGS,
        ) as p:
            p._after_failed_run = "keep"
            await turns(p, "1", "2", "3")
            # A continue with nothing to answer fails; what was queued while
            # it waited stays queued (keep).
            await p.submit_continue()
            follow = await queue(p, "followUp", "follow-up")
            later = await queue(p, "followUp", "later")
            await p.resume()
            requests = len(wire.run.bodies)
            # The second run's first request asks for a tool and is held, so
            # that run needs phases after the one in flight.
            run.tool_at = {requests + 1}
            run.hold_at = requests + 1
            run.gate.clear()
            run.reached.clear()
            compacting = asyncio.create_task(p.compact())
            assert await asyncio.to_thread(run.reached.wait, 10)
            # A compact() that stopped following would pause the scheduler
            # now, before the tool round.
            scheduler = p._scheduler
            assert scheduler is not None
            deadline = time.monotonic() + 2
            while (
                scheduler._enabled
                and not compacting.done()
                and time.monotonic() < deadline
            ):
                await asyncio.sleep(0.01)
            run.gate.set()
            result = await compacting
            assert result.status == "completed"
            seen = await state(p)
            # The drain started the first follow-up's run (one at a time),
            # whose ending started the second's; compact() ran both.
            first = seen["submissions"][follow]["runId"]
            second = seen["submissions"][later]["runId"]
            assert first != second
            for sid, run_id in ((follow, first), (later, second)):
                assert seen["submissions"][sid]["status"] == "done"
                assert seen["tasks"][run_id] == "terminal"
            assert len(wire.run.bodies) == requests + 3
            assert run_texts(wire, requests)[0] == ("user", SUMMARY)

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_changed_tool_catalog_refuses_compact_before_any_write(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = both()
        async with await create(path, wire) as p:
            await turns(p, "1", "2", "3")
        async with await api.open_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
            settings=SETTINGS,
        ) as p:
            with pytest.raises(DurableProductError) as caught:
                await p.compact()
            assert caught.value.code == "incompatible"
            assert await compactions(p) == []
        assert wire.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_resume_without_a_profile_returns_the_terminal_run_beside_a_compaction(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = both()
        async with await create(path, wire) as p:
            await turns(p, "1", "2", "3")
            await asyncio.to_thread(
                admit,
                p._session,
                p._profile._compaction_definition(SETTINGS),
                p._conversation_id,
            )
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            result = await p.resume()
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
        assert wire.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_compact_does_not_execute_a_run_a_host_admits_meanwhile(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    """The host's run answers with a tool call, so it has phases after its
    request: once ``compact()`` paused the scheduler none of them runs."""

    async def exercise() -> None:
        run = Script(tool_at={3}, hold_at=3)
        summarizer = Summarizer()
        wire = both(run, summarizer)
        async with await api.create_durable_product_session(
            tmp_path / "session.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
            settings=SETTINGS,
        ) as p:
            await turns(p, "1", "2", "3")
            run.gate.clear()
            summarizer.release.clear()
            compacting = asyncio.create_task(p.compact())
            assert await asyncio.to_thread(summarizer.entered.wait, 10)

            # A host commit admits beside the summarizing compaction.
            submit: Any = lambda tx: tx.submit("next")  # noqa: E731
            admitted: DurableAdmission = await p.commit(submit)
            summarizer.release.set()
            # compact() pauses the scheduler once its compaction is terminal;
            # only then may the run's held request (if dispatched) answer.
            deadline = time.monotonic() + 5
            scheduler = p._scheduler
            assert scheduler is not None
            while (
                scheduler._enabled
                and not compacting.done()
                and time.monotonic() < deadline
            ):
                await asyncio.sleep(0.01)
            run.gate.set()
            result = await compacting
            assert result.status == "completed"
            seen = await state(p)
            run_id = admitted.generation_task_id
            assert seen["tasks"][run_id] != "terminal"
            assert seen["runs"][run_id]["active"] is True
            assert (await p.resume()).inspection.outcome == "completed"
            seen = await state(p)
            assert seen["submissions"][admitted.submission_id]["status"] == "done"
            assert len(run.bodies) == 5

    asyncio.run(asyncio.wait_for(exercise(), 60))
