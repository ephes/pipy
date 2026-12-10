"""DE39b: ``task_interrupted`` after real process loss (U03).

A generation (a built-in task that ends itself for crashes) loses its owner
while the model answers. On SQLite a child process owns the store and is
SIGKILLed inside the provider call; the kill blocks after the signal, so the
cut is deterministic. On Memory the store's committed image is taken while
the owner is inside the call, and a fresh Session opens that image (the
state a crash leaves). The reopened owner, reporting to ``on_report``:

* with retries off ends the generation ``failed``/``interrupted`` and reports
  ``task_interrupted`` with reason ``interrupted`` and ``restarts`` 1;
* cut off at its restart limit (one cut at limit 1, or at limit 2 with a
  fractional restart count seeded before reopening) ends it
  ``failed``/``restart_limit`` and reports ``task_interrupted`` with reason
  ``restart_limit`` and ``restarts`` equal to the stored count.

Each report is checked against the stored record: the same task, its
stored restart count and the stored ending's message.
"""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest
from generation_support import admit, definition, seed
from sqlite_child_support import PRELUDE

from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.reports import Report, ReportTask
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage

TIMEOUT = 20
KEYS = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")
FAST = GenerationRetry(True, 5, 1)
OFF = GenerationRetry(False, 0, 0)

CHILD = r"""
import signal, threading
from pathlib import Path
from generation_support import definition
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage
root = Path(sys.argv[1])

class Dying:
    def post_json(self, url, **kwargs):
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain here until the kernel delivers the signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

session = Session(open_sqlite_storage(str(root / "gen.sqlite"), mode="open"))
task = definition(root, Dying(), retry=GenerationRetry(True, 5, 1))
scheduler = TaskScheduler(session, [task], restart_limit=5)
scheduler.open()
scheduler.resume()
assert threading.Event().wait(10), "missing cut"
"""


class Answers:
    """A provider that answers; the reopened owner must never call it."""

    def __init__(self) -> None:
        self.calls: list[Any] = []

    def post_json(self, url: str, **kwargs: Any) -> Any:
        self.calls.append(url)
        raise AssertionError("an interrupted generation sent a request")


class Held:
    """A provider call that holds until released, then fails."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def post_json(self, url: str, **kwargs: Any) -> Any:
        self.entered.set()
        self.release.wait(TIMEOUT)
        raise RuntimeError("the abandoned owner's call")


def _sqlite_cut(root: Path) -> None:
    env = {key: str(root / key) for key in KEYS}
    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(root)],
        capture_output=True,
        timeout=60,
        env=env,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()


def _memory_cut(root: Path, image: Any) -> Any:
    """Run an owner into the provider call and return the committed image
    taken there; the abandoned owner is then released and closed."""
    wire = Held()
    store = MemoryStorage()
    with store._lock:
        store._state = image.detached()
    session = Session(store)
    task = definition(root, wire, retry=FAST)
    scheduler = TaskScheduler(session, [task], restart_limit=5)
    scheduler.open()
    scheduler.resume()
    try:
        assert wire.entered.wait(TIMEOUT)
        with store._lock:
            cut = store._state.detached()
    finally:
        wire.release.set()
        try:
            session.close(timeout=TIMEOUT)
        except Exception:  # noqa: BLE001 - the abandoned owner's outcome is moot
            pass
    return cut


class Store:
    def __init__(self, backend: str, root: Path) -> None:
        self.backend, self.root = backend, root
        self.image: Any = None
        self.path = str(root / "gen.sqlite")

    def open(self, wrap: Any = None, **options: Any) -> Session:
        if self.backend == "sqlite":
            mode = "open" if Path(self.path).exists() else "create"
            backend: Any = open_sqlite_storage(self.path, mode=mode)
        else:
            backend = MemoryStorage()
            if self.image is not None:
                with backend._lock:
                    backend._state = self.image.detached()
        return Session(backend if wrap is None else wrap(backend), **options)

    def keep(self, session: Session) -> None:
        if self.backend == "memory":
            raw = session._owner._backend
            assert isinstance(raw, MemoryStorage)
            with raw._lock:
                self.image = raw._state.detached()
        session.close(timeout=TIMEOUT)

    def cut(self) -> None:
        if self.backend == "sqlite":
            _sqlite_cut(self.root)
        else:
            self.image = _memory_cut(self.root, self.image)


@pytest.fixture(params=["memory", "sqlite"])
def store(request: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Store:
    for key in KEYS:
        monkeypatch.setenv(key, str(tmp_path / key))
    return Store(request.param, tmp_path)


def _row(session: Session, task_id: int) -> dict[str, Any]:
    found = session.commit(lambda tx: tx.task(task_id))
    assert found is not None
    return found.to_tree()


@pytest.mark.parametrize(
    ("kills", "limit", "retry", "reason", "stored"),
    [
        (1, 5, OFF, "interrupted", None),
        (1, 1, FAST, "restart_limit", None),
        # A stored count the record holds as a fraction is reported as stored.
        (1, 2, FAST, "restart_limit", 2.5),
    ],
)
def test_a_generation_ended_by_crashes_reports_task_interrupted(
    store: Store,
    kills: int,
    limit: int,
    retry: GenerationRetry,
    reason: str,
    stored: float | None,
) -> None:
    root = store.root
    session = store.open()
    conversation, _, task_id = admit(session, definition(root, Answers()), seed(root))
    store.keep(session)
    for _ in range(kills):
        store.cut()
    if stored is not None:
        session = store.open()

        def count(tx: Any) -> None:
            row = tx.task(task_id).to_tree()
            row["restarts"] = stored - 1  # the reopen counts the cut
            tx.set_task(row)

        session.commit(count)
        store.keep(session)

    reports: list[Report] = []
    session = store.open(on_report=reports.append)
    try:
        wire = Answers()
        scheduler = TaskScheduler(
            session, [definition(root, wire, retry=retry)], restart_limit=limit
        )
        scheduler.open()
        restarts = _row(session, task_id)["restarts"]
        assert restarts == (kills if stored is None else stored)
        scheduler.resume()

        async def wait() -> Any:
            return await asyncio.wait_for(scheduler.await_task(task_id), TIMEOUT)

        row = asyncio.run(wait()).to_tree()
        assert wire.calls == []
    finally:
        session.close(timeout=TIMEOUT)
    outcome = row["state"]["outcome"]
    assert outcome["status"] == "failed"
    assert outcome["error"]["detail"] == {"reason": reason}
    interrupted = [r for r in reports if r.kind == "task_interrupted"]
    assert len(interrupted) == 1, reports
    (report,) = interrupted
    assert report == Report(
        "task_interrupted",
        report.error,
        task=ReportTask(task_id, "pi.generation", conversation),
        reason=reason,
        restarts=restarts,
    )
    assert type(report.error) is RuntimeError
    assert str(report.error) == outcome["error"]["message"]
    assert [r.kind for r in reports] == ["task_interrupted"]


@pytest.mark.parametrize(
    ("limit", "reason"), [(5, "interrupted"), (1, "restart_limit")]
)
def test_a_tool_call_ended_by_a_crash_reports_from_its_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int, reason: str
) -> None:
    """Review round 1: an unsafe tool call SIGKILLed after its intent ends
    ``interrupted`` below the limit and ``restart_limit`` at limit 1; the
    report carries the reason and the restart count of the recovery receipt
    (the row's count is cleared by the settle transition). SQLite only: the
    cut is the real child process of ``test_tool_checkpoints``."""
    from generation_support import agent_of
    from test_tool_boundaries import isolated, run_idle
    from test_tool_checkpoints import cut_after_intent
    from test_tool_hooks import hooked

    isolated(monkeypatch, tmp_path)
    cut_after_intent(tmp_path, "unsafe")
    generation, tool, _ = hooked(tmp_path, replay="unsafe")
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        rows = [
            cast(dict[str, Any], _decode(row[0]))
            for row in db.execute("SELECT record FROM tasks")
        ]
    (before,) = [r for r in rows if r["kind"] == "pi.tool"]
    reports: list[Report] = []
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open"),
        on_report=reports.append,
    )
    try:
        scheduler = TaskScheduler(
            session,
            [generation, tool],
            agent=agent_of([generation]),
            restart_limit=limit,
        )
        run_idle(session, [generation, tool], scheduler=scheduler)
        after = _row(session, before["id"])
    finally:
        session.close(timeout=TIMEOUT)
    assert "restarts" not in before  # the reopen counts the cut: 1
    assert "restarts" not in after
    interrupted = [r for r in reports if r.kind == "task_interrupted"]
    assert len(interrupted) == 1, reports
    (report,) = interrupted
    assert report == Report(
        "task_interrupted",
        report.error,
        task=ReportTask(before["id"], "pi.tool", before["conversationId"]),
        reason=reason,
        restarts=1,
    )
    assert str(report.error) == after["state"]["outcome"]["error"]["message"]


def test_an_interrupted_ending_the_backend_stored_before_raising_is_reported(
    store: Store,
) -> None:
    """Review round 2: the reopened owner ends the cut generation
    ``interrupted``; the backend stores that commit and then raises. The
    Session publishes it before it fails, and ``task_interrupted`` is still
    reported (a rolled-back ending would report nothing)."""
    from task_migration_support import ObservedStorage

    root = store.root
    session = store.open()
    conversation, _, task_id = admit(session, definition(root, Answers()), seed(root))
    store.keep(session)
    store.cut()
    boom = RuntimeError("backend raised")

    def after(writes: Any) -> None:
        for write in writes:
            tree = write.to_tree()
            value = tree["value"]
            if (
                tree["type"] == "task"
                and value["id"] == task_id
                and value["state"]["status"] == "terminal"
            ):
                raise boom

    def wrap(inner: Any) -> Any:
        observed = ObservedStorage(inner)
        observed.after_commit = after
        return observed

    reports: list[Report] = []
    session = store.open(wrap=wrap, on_report=reports.append)
    try:
        scheduler = TaskScheduler(
            session, [definition(root, Answers(), retry=OFF)], restart_limit=5
        )
        scheduler.open()
        scheduler.resume()
        deadline = time.monotonic() + TIMEOUT
        while not {"storage_failed", "task_interrupted"} <= {r.kind for r in reports}:
            assert time.monotonic() < deadline, reports
            time.sleep(0.01)
    finally:
        try:
            session.close(timeout=TIMEOUT)
        except Exception:  # noqa: BLE001 - the Session failed on purpose
            pass
    (interrupted,) = [r for r in reports if r.kind == "task_interrupted"]
    assert interrupted == Report(
        "task_interrupted",
        interrupted.error,
        task=ReportTask(task_id, "pi.generation", conversation),
        reason="interrupted",
        restarts=1,
    )
    assert [r for r in reports if r.kind == "storage_failed"] == [
        Report("storage_failed", boom)
    ]
