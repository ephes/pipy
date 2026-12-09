"""DE27f: kept scheduler contexts and ``context_retention_ms``.

Ported from Pi durable 1.5.0 ``test/harness-context.test.ts`` (pin
``f9a26365``): "extends a task's context read with only newer entries",
"keeps a conversation's context read across its tasks and for the retention
period once idle", "drops an idle conversation's context read on a timer
when nothing else runs", "drops a conversation's context read once idle with
zero retention" and "derives the same view from extended reads as from whole
reads". Runs over Memory and SQLite with a test clock, host timers and a
counting ``scan_entries``. Native reads bounds and the new entries on the
Session line, so a read after new commits scans exactly those entries where
Pi's kept range took them from the publications (rows 0).
"""

from __future__ import annotations

import asyncio
import math
import random
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from owned_completing_support import DONE, definition

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.context import read_session_context
from pipy_harness.native.durable.context_retention import (
    DEFAULT_CONTEXT_RETENTION_MS,
    context_retention,
    retention_getter,
)
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

KINDS = pytest.mark.parametrize("kind", ["memory", "sqlite"])


def user(text: str) -> dict[str, Any]:
    return {
        "kind": "pi.user",
        "model": [encode_canonical(AgentUserMessage(ProductContent(text)))],
    }


def assistant(text: str) -> dict[str, Any]:
    return {
        "kind": "pi.assistant",
        "model": [encode_canonical(AgentAssistantMessage(ProductContent(text)))],
    }


def reset(text: str) -> dict[str, Any]:
    return {**user(text), "kind": "reset", "head": "self"}


class Timers:
    """Host timers that fire only when the test says so."""

    def __init__(self) -> None:
        self.armed: list[list[Any]] = []

    def set_timer(
        self, callback: Callable[[], None], delay: float
    ) -> Callable[[], None]:
        timer = [callback, delay, True]
        self.armed.append(timer)

        def disarm() -> None:
            timer[2] = False

        return disarm

    def live(self) -> list[float]:
        return [timer[1] for timer in self.armed if timer[2]]

    def fire(self) -> None:
        for timer in list(self.armed):
            if timer[2]:
                timer[2] = False
                timer[0]()


def store(kind: str, path: Path) -> Any:
    if kind == "memory":
        return MemoryStorage()
    return open_sqlite_storage(str(path / "contexts.sqlite"), mode="create")


class Rig:
    """One Session and scheduler over a conversation of 21 entries (Pi
    ``countingSetup``); ``rows`` counts range-scan rows (page size above 1),
    not the one-row bounds probe."""

    def __init__(
        self,
        backing: Any,
        *,
        retention: object = None,
        agent: AgentSource | None = None,
        entries: int = 20,
        tasks: tuple[Any, ...] = (),
        conversation: int | None = None,
        host_timers: bool = True,
    ) -> None:
        self.rows = 0
        self.clock = 1_000.0
        self.timers = Timers()
        self.reports: list[Any] = []
        scan = backing.scan_entries

        def counting(query: Any, limit: int, cursor: Any = None) -> Any:
            page = scan(query, limit, cursor)
            if limit > 1:
                self.rows += len(page.items)
            return page

        backing.scan_entries = counting
        self.session = Session(backing, on_report=self.reports.append)
        if conversation is None:
            self.cid = self.session.commit(
                lambda tx: tx.create_conversation({"kind": "ownerless"})
            ).id
            self.first = self.append(user("first"))
            for index in range(entries):
                self.append(assistant(f"old {index}"))
        else:
            self.cid = conversation
        self.views: dict[str, Any] = {}
        self.read_rows: dict[str, int] = {}
        self.probe = definition("test.context-probe", self._probe)
        kwargs: dict[str, Any] = {}
        if retention is not None:
            kwargs["context_retention_ms"] = retention
        self.scheduler = TaskScheduler(
            self.session,
            [] if agent is not None else [self.probe, *tasks],
            now=lambda: self.clock,
            set_timer=self.timers.set_timer if host_timers else None,
            agent=agent,
            **kwargs,
        )
        self.scheduler.open()
        self.scheduler.resume()

    def append(self, draft: dict[str, Any]) -> int:
        return self.session.commit(lambda tx: tx.append_entry(self.cid, draft)).id

    async def read(self, runtime: Any, name: str, at: int | None = None) -> Any:
        before = self.rows
        view = await runtime.context(self.cid, at=at)
        self.read_rows[name] = self.rows - before
        # A read of the newest entry is checked at the tail it read.
        tail = at if at is not None or not view.entries else view.entries[-1].id
        self.views[name] = (view, tail)
        return view

    async def _probe(self, task: Any, runtime: Any, _context: Any) -> None:
        await self.read(runtime, task["input"])
        await runtime.commit(lambda tx, row: DONE)

    def run(self, task: Any, input: Any) -> Any:
        task_id = self.session.commit(
            lambda tx: tx.create_task(
                task,
                input,
                ownership={"kind": "conversation"},
                conversation_id=self.cid,
            )
        )

        async def wait() -> Any:
            async with asyncio.timeout(20):
                record = await self.scheduler.await_task(task_id)
                await self.scheduler.await_idle(self.cid)
                return record

        record = asyncio.run(wait()).to_tree()
        assert record["state"]["outcome"]["status"] == "completed", record["state"]
        return record

    def kept(self) -> tuple[int, ...]:
        """Conversations with a kept range, once queued phase-loop work ran."""
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0), self.scheduler._loop).result(
            5
        )
        return self.scheduler._kept.conversations()

    def check_views(self) -> None:
        for name, (view, at) in self.views.items():
            assert view == read_session_context(self.session, self.cid, at), name


@KINDS
def test_a_read_extends_the_kept_range_with_only_newer_entries(
    kind: str, tmp_path: Path
) -> None:
    holder: list[Rig] = []

    async def reads(task: Any, runtime: Any, _context: Any) -> None:
        rig = holder[0]

        async def write(draft: dict[str, Any]) -> None:
            async def change(tx: Any, _row: Any) -> None:
                await tx.append_entry(draft)

            await runtime.commit(change)

        await rig.read(runtime, "initial")
        await rig.read(runtime, "again")
        await write(user("new"))
        await write(assistant("answer"))
        extended = await rig.read(runtime, "extended")
        await write(
            {"kind": "edit", "edits": [{"target": rig.first, "action": "omit"}]}
        )
        await rig.read(runtime, "edited")
        await rig.read(runtime, "cutoff", at=extended.entries[-1].id)
        await rig.read(runtime, "earlier", at=rig.first)
        await write(reset("fresh"))
        await rig.read(runtime, "reset")
        await write(assistant("after reset"))
        await rig.read(runtime, "after")
        await runtime.commit(lambda tx, row: DONE)

    task = definition("test.context-reads", reads)
    with closing(store(kind, tmp_path)) as backing:
        rig = Rig(backing, tasks=(task,))
        holder.append(rig)
        rig.run(task, None)
        assert rig.read_rows == {
            "initial": 21,
            "again": 0,
            "extended": 2,
            "edited": 1,
            "cutoff": 0,
            "earlier": 0,
            "reset": 1,
            "after": 1,
        }
        rig.check_views()
        assert len(rig.views["reset"][0].messages) == 1
        rig.session.close()


@KINDS
def test_a_conversation_keeps_its_read_across_tasks_for_the_retention_once_idle(
    kind: str, tmp_path: Path
) -> None:
    with closing(store(kind, tmp_path)) as backing:
        rig = Rig(backing)
        rig.run(rig.probe, "first")
        assert rig.kept() == (rig.cid,)
        rig.run(rig.probe, "idle")
        rig.clock += DEFAULT_CONTEXT_RETENTION_MS
        # No timer fires: the next task change finds the range expired.
        rig.run(rig.probe, "expired")
        assert rig.read_rows == {"first": 21, "idle": 0, "expired": 21}
        rig.check_views()
        rig.session.close()
        assert rig.scheduler._kept.conversations() == ()


@KINDS
def test_zero_retention_drops_the_read_once_idle(kind: str, tmp_path: Path) -> None:
    with closing(store(kind, tmp_path)) as backing:
        rig = Rig(backing, retention=0)
        rig.run(rig.probe, "first")
        assert rig.kept() == ()
        rig.run(rig.probe, "second")
        assert rig.read_rows == {"first": 21, "second": 21}
        assert rig.timers.live() == []
        rig.session.close()


@KINDS
def test_an_idle_read_is_dropped_on_its_timer_without_a_commit(
    kind: str, tmp_path: Path
) -> None:
    with closing(store(kind, tmp_path)) as backing:
        rig = Rig(backing, retention=1_000)
        rig.run(rig.probe, "first")
        assert rig.kept() == (rig.cid,)
        assert rig.timers.live() == [1_000]
        rig.clock += 400
        rig.timers.fire()  # early: the range stays and the timer is armed again
        assert rig.kept() == (rig.cid,)
        assert rig.timers.live() == [600]
        rig.clock += 600
        rig.timers.fire()
        assert rig.kept() == ()
        assert rig.timers.live() == []
        rig.run(rig.probe, "second")
        assert rig.read_rows == {"first": 21, "second": 21}
        rig.session.close()


@KINDS
def test_a_busy_conversation_keeps_its_range_past_the_retention(
    kind: str, tmp_path: Path
) -> None:
    holder: list[Rig] = []

    async def busy(task: Any, runtime: Any, _context: Any) -> None:
        rig = holder[0]
        await rig.read(runtime, "first")
        rig.clock += 10_000

        async def change(tx: Any, _row: Any) -> None:
            await tx.append_entry(user("more"))

        await runtime.commit(change)
        await rig.read(runtime, "busy")
        await runtime.commit(lambda tx, row: DONE)

    task = definition("test.context-busy", busy)
    with closing(store(kind, tmp_path)) as backing:
        rig = Rig(backing, retention=1_000, tasks=(task,))
        holder.append(rig)
        rig.run(task, None)
        assert rig.read_rows == {"first": 21, "busy": 1}
        rig.check_views()
        rig.session.close()


def test_a_clock_that_goes_back_keeps_an_idle_range_until_it_passes() -> None:
    rig = Rig(MemoryStorage(), retention=1_000)
    rig.run(rig.probe, "first")
    assert rig.timers.live() == [1_000]
    rig.clock = 500.0  # back before the idle period started
    rig.timers.fire()
    assert rig.kept() == (rig.cid,)
    assert rig.timers.live() == [1_500]
    rig.clock = 1_999.0
    rig.timers.fire()
    assert rig.kept() == (rig.cid,)
    rig.clock = 2_000.0
    rig.timers.fire()
    assert rig.kept() == ()
    rig.session.close()


def test_without_host_timers_a_host_commit_arms_the_expiry_on_the_phase_loop() -> None:
    """A settle from a host-thread commit re-arms the phase-loop fallback timer
    on the phase loop (``call_later`` is not thread-safe; a debug loop raises
    and would fail the Session)."""
    retention: list[object] = [600_000]
    rig = Rig(MemoryStorage(), retention=lambda: retention[0], host_timers=False)
    scheduler = rig.scheduler
    scheduler._loop.call_soon_threadsafe(scheduler._loop.set_debug, True)
    threads: list[threading.Thread] = []
    arm = scheduler._timers.arm

    def recording(callback: Callable[[], None], delay: float) -> Any:
        threads.append(threading.current_thread())
        return arm(callback, delay)

    scheduler._timers.arm = recording  # type: ignore[method-assign]
    rig.run(rig.probe, "first")
    assert rig.kept() == (rig.cid,)
    retention[0] = 500_000  # a new expiry, armed again at the next settle
    armed = len(threads)
    rig.session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
    assert rig.kept() == (rig.cid,)
    assert len(threads) > armed
    assert set(threads) == {scheduler._thread}, threads
    assert rig.session._owner._failure is None
    rig.session.close()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (None, DEFAULT_CONTEXT_RETENTION_MS),
        (math.nan, DEFAULT_CONTEXT_RETENTION_MS),
        (-1, DEFAULT_CONTEXT_RETENTION_MS),
        (True, DEFAULT_CONTEXT_RETENTION_MS),
        ("5", DEFAULT_CONTEXT_RETENTION_MS),
        (0, 0.0),
        (250, 250.0),
        (math.inf, math.inf),
    ],
)
def test_a_retention_that_is_not_milliseconds_means_the_default(
    given: object, expected: float
) -> None:
    assert context_retention(given) == expected


def test_a_getter_is_read_at_every_use_and_a_raising_one_means_zero() -> None:
    values: list[object] = [0, 0]
    calls = 0

    def getter() -> object:
        nonlocal calls
        calls += 1
        if values[0] == "raise":
            raise RuntimeError("settings failed")
        return values[0]

    rig = Rig(MemoryStorage(), retention=getter)
    rig.run(rig.probe, "zero")
    assert rig.kept() == ()
    values[0] = 1_000
    rig.run(rig.probe, "kept")
    assert rig.kept() == (rig.cid,)
    assert calls > 2
    values[0] = "raise"
    rig.run(rig.probe, "raising")
    assert rig.kept() == ()
    assert rig.read_rows == {"zero": 21, "kept": 21, "raising": 21}
    assert any(isinstance(report.error, RuntimeError) for report in rig.reports), (
        rig.reports
    )
    rig.session.close()


def test_without_the_argument_the_agent_settings_apply() -> None:
    agent = AgentSource(Registry(), settings=HarnessSettings(context_retention_ms=0))
    assert retention_getter(None, agent)() == 0
    settings = [HarnessSettings(context_retention_ms=5)]
    agent = AgentSource(Registry(), settings=lambda: settings[0])
    getter = retention_getter(None, agent)
    assert getter() == 5
    settings[0] = HarnessSettings()
    assert getter() == DEFAULT_CONTEXT_RETENTION_MS
    assert retention_getter(7, agent)() == 7
    assert retention_getter(None, None)() == DEFAULT_CONTEXT_RETENTION_MS
    # An agent-sourced scheduler keeps nothing with retention 0.
    with closing(MemoryStorage()) as backing:
        source = AgentSource(
            Registry(), settings=HarnessSettings(context_retention_ms=0)
        )
        rig = Rig(backing, agent=source)
        assert rig.scheduler._kept.retention() == 0
        rig.session.close()


def test_a_reopened_scheduler_starts_without_kept_ranges(tmp_path: Path) -> None:
    rig = Rig(store("sqlite", tmp_path))
    rig.run(rig.probe, "before")
    view = rig.views["before"][0]
    cid = rig.cid
    rig.session.close()
    rig.session._owner.storage.close()
    reopened = Rig(
        open_sqlite_storage(str(tmp_path / "contexts.sqlite"), mode="open"),
        conversation=cid,
    )
    assert reopened.kept() == ()
    reopened.run(reopened.probe, "after")
    assert reopened.read_rows == {"after": 21}
    assert reopened.views["after"][0] == view
    reopened.session.close()
    reopened.session._owner.storage.close()


def _plan(generator: random.Random) -> list[tuple[str, Any]]:
    """A seeded workload of appends, resets, edits, reads and clock steps."""
    plan: list[tuple[str, Any]] = []
    for step in range(60):
        roll = generator.random()
        if roll < 0.45:
            plan.append(
                ("append", user(f"u{step}") if step % 2 else assistant(f"a{step}"))
            )
        elif roll < 0.55:
            plan.append(("reset", reset(f"r{step}")))
        elif roll < 0.65:
            plan.append(("edit", step))
        elif roll < 0.8:
            plan.append(("at", generator.random()))
        elif roll < 0.9:
            plan.append(("clock", generator.choice([10, 600, 2_000])))
        else:
            plan.append(("read", None))
    return plan


@KINDS
@pytest.mark.parametrize("retention", [0, 1_000, math.inf])
def test_kept_reads_give_the_same_views_as_whole_reads(
    kind: str, tmp_path: Path, retention: float
) -> None:
    """Pi "derives the same view from extended reads as from whole reads";
    later reads from separate tasks with clock steps between them see their
    range kept, expired or dropped by the retention."""

    plan = _plan(random.Random(27))
    holder: list[Rig] = []

    async def workload(task: Any, runtime: Any, _context: Any) -> None:
        rig = holder[0]
        seen: list[int] = [rig.first]
        for index, (action, argument) in enumerate(plan):
            if action in ("append", "reset", "edit"):
                draft = argument
                if action == "edit":
                    target = seen[argument % len(seen)]
                    draft = {
                        "kind": "edit",
                        "edits": [{"target": target, "action": "omit"}],
                    }

                async def change(tx: Any, _row: Any, draft: Any = draft) -> None:
                    seen.append((await tx.append_entry(draft)).id)

                await runtime.commit(change)
            elif action == "clock":
                rig.clock += argument
            else:
                at = None if action == "read" else seen[int(argument * len(seen))]
                await rig.read(runtime, f"{index}", at=at)
        await runtime.commit(lambda tx, row: DONE)

    task = definition("test.context-workload", workload)
    with closing(store(kind, tmp_path)) as backing:
        rig = Rig(backing, retention=retention, tasks=(task,))
        holder.append(rig)
        rig.run(task, None)
        assert rig.views
        for step in range(4):
            rig.clock += 700
            rig.append(assistant(f"later {step}"))
            rig.run(rig.probe, f"later-{step}")
        rig.check_views()
        later = [rig.read_rows[f"later-{step}"] for step in range(4)]
        if retention == 0:
            assert min(later) > 1  # dropped once idle: every read is whole
        elif retention == math.inf:
            assert later[1:] == [1, 1, 1]  # kept: only the new entry
        else:
            assert later[1] == 1 and max(later) > 1  # kept, then expired
        rig.session.close()
