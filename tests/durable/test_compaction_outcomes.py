"""DE29d: compaction outcomes and recovery (Pi ``harness-compaction.test.ts``).

Ports the Pi 1.5 "compaction outcomes" hook, retry and ``model_error`` cases,
"places a hook's summary and holds while work the hook created runs",
"removes the status of a faulted compaction", the recovery cases "reruns
select and its hook after a crash in select" and "resumes a retry backoff
after reopen", the restart limit (bridge U01) and "blocked compaction" to the
native ``pi.compaction`` task over Memory and SQLite. The SIGKILL cuts around
the retried paid request are in ``test_compaction_outcomes_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import (
    Summarizer,
    Tracker,
    conversation,
    definition,
    document,
    error,
    live,
)
from de17_clock import Clock
from generation_support import SPEC

from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import compact, define_compaction
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.submissions import LIVE
from pipy_harness.native.durable.tasks import define_task

RETRY = {"enabled": True, "maxRetries": 2, "baseDelayMs": 1}


class Timers(Clock):
    """A manual clock whose timers the test fires."""

    def __init__(self) -> None:
        super().__init__(1_000_000)
        self.lock = threading.Lock()

    def set_timer(self, callback: Callable[[], None], delay: float) -> Any:
        with self.lock:
            return self.arm(int(delay), callback).disarm

    def advance(self, by: int) -> None:
        with self.lock:
            self.advance_to(self.now + by)
        self.fire_due()


class Rig:
    def __init__(self, kind: str, tmp_path: Path) -> None:
        self.kind, self.tmp_path = kind, tmp_path
        self.path = tmp_path / "session.sqlite"
        self.memory = MemoryStorage()
        store = (
            self.memory
            if kind == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.reports: list[tuple[str, str | None]] = []
        self.all: list[Any] = []
        self.session = Session(store, on_report=self._report)
        self.tracker = Tracker(self.session)
        self.registry: Registry[Any] = Registry()
        self.scheduler: TaskScheduler | None = None

    def install(
        self, name: str, *, tasks: tuple[Any, ...] = (), **handlers: Any
    ) -> None:
        self.registry.install(
            Extension(name, tasks=tasks, hooks=(Hook("pi.compaction", handlers),))
        )

    def _report(self, report: Any) -> None:
        self.all.append(report)
        if report.kind == "extension_error":
            self.reports.append((str(report.error), report.extension))

    def source(self) -> AgentSource:
        return AgentSource(self.registry)

    def run(self, task: Any, *, agent: bool = False, **options: Any) -> TaskScheduler:
        self.scheduler = TaskScheduler(
            self.session, [task], agent=self.source() if agent else None, **options
        )
        self.scheduler.open()
        self.scheduler.resume()
        return self.scheduler

    def reopen(self) -> None:
        """Close and open a fresh Session over the same stored state."""
        self.session.close(timeout=10)
        if self.kind == "memory":
            fresh = MemoryStorage()
            with self.memory._lock:
                fresh._state = self.memory._state
            self.memory = fresh
            self.session = Session(fresh, on_report=self._report)
        else:
            store = open_sqlite_storage(str(self.path), mode="open")
            self.session = Session(store, on_report=self._report)
        self.tracker = Tracker(self.session)

    def entries(self, cid: int) -> list[dict[str, Any]]:
        page = self.session.commit(
            lambda tx: tx.scan_entries(
                EntryQuery({"conversationId": cid, "order": "ascending"}), 100
            )
        )
        return [record.to_tree() for record in page.items]

    def kinds(self, cid: int) -> list[str]:
        return [entry["kind"] for entry in self.entries(cid)]

    def row(self, task_id: int) -> dict[str, Any]:
        found = self.session.commit(lambda tx: tx.task(task_id))
        assert found is not None
        return cast(dict[str, Any], found.to_tree())


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Rig]:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.session.close(timeout=10)


def outcome(rig: Rig, task_id: int) -> dict[str, Any]:
    return rig.tracker.wait(task_id)["outcome"]


def last_text(rig: Rig, cid: int) -> str:
    message: Any = decode_canonical(rig.entries(cid)[-1]["model"][0])
    return str(message.content.value)


def output_tokens(rig: Rig, cid: int) -> int:
    usage = document(rig.session, USAGE_DOC, cid)
    return 0 if usage is None else usage["models"]["openai/gpt-test"]["output"]


def seed(rig: Rig, task_id: int, **fields: Any) -> None:
    """Record what a crash would leave (a healthy close counts nothing)."""

    def change(tx: Any) -> None:
        found = tx.task(task_id)
        assert found is not None
        tx.set_task({**found.to_tree(), **fields})

    rig.session.commit(change)


def close_while_answering(rig: Rig, wire: Summarizer) -> None:
    """Close the Session while the summarizer answers: the attempt is cut off."""
    assert wire.entered.wait(10)
    closing_ = threading.Thread(target=rig.session.close, kwargs={"timeout": 10})
    closing_.start()
    wire.release.set()
    closing_.join(10)
    assert not closing_.is_alive()


def test_a_raising_settings_getter_is_reported_and_faults_the_compaction(
    rig: Rig,
) -> None:
    """DE39b review 9: the compaction's settings getter is a host callback:
    its exception is reported (``host_error``, ``settings``, with the task)
    and the phase faults on it, as before."""
    broke = RuntimeError("settings broke")

    def settings() -> Any:
        raise broke

    task = define_compaction(
        SPEC,
        auth_path=rig.tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=Summarizer(),
        settings=settings,
    )
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid, "why")

    assert outcome(rig, task_id)["status"] == "faulted"
    rig.session.close(timeout=10)  # every report delivered
    hosts = [r for r in rig.all if r.kind == "host_error"]
    assert [(r.error, r.callback, r.task.id) for r in hosts] == [
        (broke, "settings", task_id)
    ]
    faults = [r for r in rig.all if r.kind == "task_faulted"]
    assert [r.task.id for r in faults] == [task_id]


# ─── beforeCompact ────────────────────────────────────────────────────────


def test_before_compact_first_decision_wins_and_a_throw_is_reported(rig: Rig) -> None:
    seen: list[Any] = []

    def broke(_compaction: Any, _api: Any, _context: Any) -> None:
        raise RuntimeError("hook broke")

    def supplies(compaction: Any, api: Any, _context: Any) -> dict[str, str]:
        seen.append((compaction, api.task_id))
        return {"summary": "FROM HOOK"}

    def declines(*_args: Any) -> dict[str, bool]:
        seen.append("declines")
        return {"decline": True}

    rig.install("a", beforeCompact=broke)
    rig.install("b", beforeCompact=supplies)
    rig.install("c", beforeCompact=declines)
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    entries = rig.entries(cid)
    rig.run(task, agent=True)
    task_id = compact(rig.session, task, cid, "why")

    result = outcome(rig, task_id)
    assert result["status"] == "completed" and "submissionId" in result["result"]
    assert wire.calls == [] and output_tokens(rig, cid) == 0
    assert last_text(rig, cid) == f"{SUMMARY_PREFIX}FROM HOOK{SUMMARY_SUFFIX}"
    assert rig.entries(cid)[-1]["head"] == entries[4]["id"]
    assert rig.reports == [("hook broke", "a")]
    # The first decision wins: the declining hook is never asked.
    [(compaction, asked_by)] = seen
    assert asked_by == task_id
    assert (compaction["reason"], compaction["instructions"]) == ("manual", "why")
    assert compaction["firstKept"] == entries[4]["id"]
    assert [e.id for e in compaction["entries"]] == [e["id"] for e in entries[:4]]
    assert [type(m) for m in compaction["messages"]][0] is AgentUserMessage
    assert len(compaction["messages"]) == 4
    assert live(rig.session, cid) == {}


def test_a_declining_hook_completes_without_a_summary_or_spend(rig: Rig) -> None:
    rig.install("a", beforeCompact=lambda *_: {"decline": True})
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task, agent=True)
    assert outcome(rig, compact(rig.session, task, cid)) == {
        "status": "completed",
        "result": {},
    }
    assert wire.calls == [] and output_tokens(rig, cid) == 0
    assert "pi.compaction" not in rig.kinds(cid)
    assert live(rig.session, cid) == {}


def test_an_invalid_or_oversized_hook_value_is_reported_and_skipped(rig: Rig) -> None:
    rig.install("long", beforeCompact=lambda *_: {"summary": "x" * (300 * 1024)})
    rig.install("odd", beforeCompact=lambda *_: {"decline": False})
    rig.install("truthy", beforeCompact=lambda *_: {"decline": 1})
    rig.install("none", beforeCompact=lambda *_: None)
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task, agent=True)
    assert outcome(rig, compact(rig.session, task, cid))["status"] == "completed"
    assert [extension for _, extension in rig.reports] == ["long", "odd", "truthy"]
    # No hook decided: the summarizer wrote the summary.
    assert len(wire.calls) == 1
    assert last_text(rig, cid) == f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"


def test_a_hook_summary_is_placed_and_holds_while_work_the_hook_created_runs(
    rig: Rig,
) -> None:
    gate = threading.Event()

    async def child_run(_record: Any, runtime: Any, _context: Any) -> None:
        await asyncio.to_thread(gate.wait, 10)
        await runtime.commit(
            lambda *_: {"status": "terminal", "outcome": {"status": "completed"}}
        )

    async def child_abort(_record: Any, runtime: Any, _context: Any) -> None:
        await runtime.commit(
            lambda *_: {"status": "terminal", "outcome": {"status": "aborted"}}
        )

    child: Any = define_task(
        "test.child", 1, lambda _: {"phase": "run"}, {"run": child_run}, child_abort
    )

    async def creates(_compaction: Any, api: Any, _context: Any) -> dict[str, str]:
        def create(tx: Any) -> None:
            tx.create_task(
                child,
                {},
                ownership={"kind": "task", "taskId": api.task_id},
                conversation_id=api.conversation_id,
            )

        await asyncio.to_thread(rig.session.commit, create)
        return {"summary": "HOOK"}

    rig.install("a", tasks=(child,), beforeCompact=creates)
    task = definition(rig.tmp_path, Summarizer())
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task, agent=True)
    task_id = compact(rig.session, task, cid)
    try:
        rig.tracker.wait(task_id, "completing")
        # The summary and the status removal landed at the hold.
        assert rig.kinds(cid)[-1] == "pi.compaction"
        assert live(rig.session, cid) == {}
        assert rig.row(task_id)["state"]["status"] == "completing"
    finally:
        gate.set()
    assert outcome(rig, task_id)["status"] == "completed"


def test_reruns_select_and_its_hook_after_a_cut_in_select(rig: Rig) -> None:
    calls: list[int] = []
    entered, release = threading.Event(), threading.Event()

    async def hook(*_args: Any) -> None:
        calls.append(1)
        if len(calls) == 1:
            entered.set()
            await asyncio.to_thread(release.wait, 10)

    rig.install("a", beforeCompact=hook)
    task = definition(rig.tmp_path, Summarizer())
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task, agent=True)
    task_id = compact(rig.session, task, cid)
    assert entered.wait(10)
    closing_ = threading.Thread(target=rig.session.close, kwargs={"timeout": 10})
    closing_.start()
    release.set()
    closing_.join(10)
    rig.reopen()
    wire = Summarizer()
    rig.run(definition(rig.tmp_path, wire), agent=True)
    assert outcome(rig, task_id)["status"] == "completed"
    assert len(calls) == 2 and len(wire.calls) == 1


# ─── Retries and model_error ──────────────────────────────────────────────


def test_retries_a_retryable_error_with_the_pinned_request(rig: Rig) -> None:
    timers = Timers()
    seen: list[dict[str, Any]] = []
    cid = conversation(rig.session, "1", "2", "3")
    wire = Summarizer(error(503, "overloaded"), {"content": "SUMMARY"})
    wire.on_request = lambda: seen.append(live(rig.session, cid))
    task = definition(rig.tmp_path, wire, retry={**RETRY, "baseDelayMs": 60_000})
    rig.run(task, now=lambda: timers.now, set_timer=timers.set_timer)
    task_id = compact(rig.session, task, cid)

    sleeping = rig.tracker.wait(task_id, "sleeping")
    until = timers.now + 60_000
    assert sleeping["until"] == until
    assert sleeping["checkpoint"]["phase"] == "retry"
    assert sleeping["checkpoint"]["attempt"] == 1
    assert sleeping["checkpoint"]["until"] == until
    [status] = live(rig.session, cid)["compactions"]
    assert status["attempt"] == 1 and status["retry"]["at"] == until
    assert status["retry"]["error"]

    timers.advance(60_000)
    assert outcome(rig, task_id)["status"] == "completed"
    assert len(wire.calls) == 2
    # The retry resent the pinned request, with the live attempt advanced.
    assert wire.calls[0]["body"] == wire.calls[1]["body"]
    assert seen[1]["compactions"][0]["attempt"] == 2
    assert "retry" not in seen[1]["compactions"][0]
    assert output_tokens(rig, cid) == 10
    assert live(rig.session, cid) == {}


@pytest.mark.parametrize(
    ("answers", "retry", "calls"),
    [
        ([error(503, "overloaded")], RETRY, 3),
        ([error(400, "bad request")], RETRY, 1),
        ([error(503, "overloaded")], {**RETRY, "enabled": False}, 1),
    ],
    ids=["retries run out", "a non-retryable error", "retry disabled"],
)
def test_fails_with_model_error_after_any_retries(
    rig: Rig, answers: list[Any], retry: dict[str, Any], calls: int
) -> None:
    wire = Summarizer(*answers)
    task = definition(rig.tmp_path, wire, retry=retry)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    result = outcome(rig, task_id)
    assert result["status"] == "failed"
    assert result["error"]["detail"] == {"reason": "model_error"}
    assert result["error"]["message"].startswith("Summarization failed: ")
    assert len(wire.calls) == calls
    assert "pi.compaction" not in rig.kinds(cid)
    assert live(rig.session, cid) == {
        "compactionFailure": {
            "taskId": task_id,
            "trigger": "manual",
            "error": result["error"]["message"],
        }
    }


def test_resumes_a_retry_backoff_after_reopen(rig: Rig) -> None:
    timers = Timers()
    wire = Summarizer(error(503, "overloaded"))
    task = definition(rig.tmp_path, wire, retry={**RETRY, "baseDelayMs": 60_000})
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task, now=lambda: timers.now, set_timer=timers.set_timer)
    task_id = compact(rig.session, task, cid)
    until = rig.tracker.wait(task_id, "sleeping")["until"]

    # Reopened before its time it keeps sleeping and sends nothing.
    rig.reopen()
    again = Summarizer()
    rig.run(
        definition(rig.tmp_path, again, retry={**RETRY, "baseDelayMs": 60_000}),
        now=lambda: timers.now,
        set_timer=timers.set_timer,
    )
    assert rig.row(task_id)["state"]["status"] == "sleeping"
    assert again.calls == []
    timers.advance(until - timers.now)
    assert outcome(rig, task_id)["status"] == "completed"
    assert len(again.calls) == 1 and len(wire.calls) == 1


# ─── Restart limit, faults and orphans ────────────────────────────────────


@pytest.mark.parametrize("limit", [1, 2])
def test_fails_restart_limit_once_cut_off_too_often(rig: Rig, limit: int) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    close_while_answering(rig, wire)
    rig.reopen()
    # The request was cut off once.
    assert rig.row(task_id)["state"]["checkpoint"]["phase"] == "summarize"
    seed(rig, task_id, restarts=1)
    again = Summarizer()
    rig.run(definition(rig.tmp_path, again), restart_limit=limit)
    result = outcome(rig, task_id)
    if limit == 1:
        message = "Compaction was interrupted once"
        assert result == {
            "status": "failed",
            "error": {"message": message, "detail": {"reason": "restart_limit"}},
        }
        assert again.calls == []
        assert live(rig.session, cid) == {
            "compactionFailure": {
                "taskId": task_id,
                "trigger": "manual",
                "error": message,
            }
        }
    else:
        assert result["status"] == "completed" and len(again.calls) == 1


def test_a_faulted_compaction_removes_its_status_and_records_the_fault(
    rig: Rig,
) -> None:
    def broken() -> Any:
        raise RuntimeError("settings broke")

    task = define_compaction(
        SPEC,
        auth_path=rig.tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=Summarizer(),
        settings=broken,
    )
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    result = outcome(rig, task_id)
    assert result["status"] == "faulted"
    assert live(rig.session, cid) == {
        "compactionFailure": {
            "taskId": task_id,
            "trigger": "manual",
            "error": result["error"]["message"],
        }
    }


def newer(rig: Rig, cid: int) -> int:
    """A compaction stored by a newer version than this process registers."""

    async def idle(*_args: Any) -> None:
        return None

    stored: Any = define_task(
        "pi.compaction", 2, lambda _: {"phase": "select"}, {"select": idle}, idle
    )

    def create(tx: Any) -> int:
        task_id: int = tx.create_task(
            stored,
            {"reason": "manual"},
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
        tx.doc(LIVE, conversation_id=cid)["compactions"] = [
            {"taskId": task_id, "trigger": "manual", "blocking": False, "attempt": 1}
        ]
        return task_id

    return rig.session.commit(create)


def test_a_blocked_compaction_survives_reopen_and_is_orphaned_on_abort(
    rig: Rig,
) -> None:
    cid = conversation(rig.session, "1")
    task_id = newer(rig, cid)
    rig.reopen()
    task = definition(rig.tmp_path, Summarizer())
    scheduler = rig.run(task)
    inspected = scheduler.inspect_task(task_id)
    assert inspected is not None
    assert (inspected.status, inspected.compatibility) == ("pending", "unsupported")
    assert inspected.reason == "stored_version_newer"
    assert rig.row(task_id)["state"]["status"] == "pending"
    asyncio.run(scheduler.aabort_task(task_id))
    assert outcome(rig, task_id) == {"status": "orphaned", "reason": "task_too_old"}
    assert live(rig.session, cid) == {
        "compactionFailure": {
            "taskId": task_id,
            "trigger": "manual",
            "error": "task_too_old",
        }
    }


def test_an_abort_handler_cut_off_at_the_limit_removes_the_status_only(
    rig: Rig,
) -> None:
    task = definition(rig.tmp_path, Summarizer())
    cid = conversation(rig.session, "1", "2", "3")
    task_id = compact(rig.session, task, cid)
    # Its abort handler was cut off once: a marked record with a restart.
    seed(rig, task_id, abortRequested=True, restarts=1)
    rig.run(task, restart_limit=1)
    result = outcome(rig, task_id)
    assert result["status"] == "faulted"
    assert result["error"]["detail"] == {"reason": "restart_limit"}
    # An aborted compaction is no failure.
    assert live(rig.session, cid) == {}
