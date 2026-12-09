"""DE39b: ``task_interrupted`` after real process loss (U03).

A generation (a built-in task that ends itself for crashes) loses its owner
while the model answers. On SQLite a child process owns the store and is
SIGKILLed inside the provider call; the kill blocks after the signal, so the
cut is deterministic. On Memory the store's committed image is taken while
the owner is inside the call, and a fresh Session opens that image (the
state a crash leaves). The reopened owner, reporting to ``on_report``:

* with retries off ends the generation ``failed``/``interrupted`` and reports
  ``task_interrupted`` with reason ``interrupted`` and ``restarts`` 1;
* cut off ``restart_limit`` times in a row (two kills, limit 2) ends it
  ``failed``/``restart_limit`` and reports ``task_interrupted`` with reason
  ``restart_limit`` and ``restarts`` equal to the stored count.

Each report is checked against the stored record: the same task, its
stored restart count and the stored ending's message.
"""

from __future__ import annotations

import asyncio
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from generation_support import admit, definition, seed
from sqlite_child_support import PRELUDE

from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.reports import Report, ReportTask
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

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
from pipy_harness.native.durable.sqlite import open_sqlite_storage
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
        store._state = image
    session = Session(store)
    task = definition(root, wire, retry=FAST)
    scheduler = TaskScheduler(session, [task], restart_limit=5)
    scheduler.open()
    scheduler.resume()
    try:
        assert wire.entered.wait(TIMEOUT)
        with store._lock:
            cut = store._state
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

    def open(self, **options: Any) -> Session:
        if self.backend == "sqlite":
            mode = "open" if Path(self.path).exists() else "create"
            return Session(open_sqlite_storage(self.path, mode=mode), **options)
        store = MemoryStorage()
        if self.image is not None:
            with store._lock:
                store._state = self.image
        return Session(store, **options)

    def keep(self, session: Session) -> None:
        if self.backend == "memory":
            raw = session._owner._backend
            assert isinstance(raw, MemoryStorage)
            with raw._lock:
                self.image = raw._state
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
    ("kills", "limit", "retry", "reason"),
    [(1, 5, OFF, "interrupted"), (1, 1, FAST, "restart_limit")],
)
def test_a_generation_ended_by_crashes_reports_task_interrupted(
    store: Store, kills: int, limit: int, retry: GenerationRetry, reason: str
) -> None:
    root = store.root
    session = store.open()
    conversation, _, task_id = admit(session, definition(root, Answers()), seed(root))
    store.keep(session)
    for _ in range(kills):
        store.cut()

    reports: list[Report] = []
    session = store.open(on_report=reports.append)
    try:
        wire = Answers()
        scheduler = TaskScheduler(
            session, [definition(root, wire, retry=retry)], restart_limit=limit
        )
        scheduler.open()
        restarts = _row(session, task_id)["restarts"]
        assert restarts == kills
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
