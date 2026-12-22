"""Shared rig for DE31g (scoped idle checks, forgotten task chains).

Pi's ``Work``/``Hold`` tasks hold their phase until a gate opens; native runs
one invocation at a time, so a held phase would block every other task. Here
a task sleeps instead (``until`` far ahead, the host timers never fire) and
"opening its gate" marks it open and wakes it (pending again): its next phase
completes. Its abort handler ends it ``aborted``. A ``read`` input reads that
conversation's context on the first run (the DE27f kept range).
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pipy_harness.native.durable.idle_scopes import idle_state, index_sizes
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
ABORTED = {"status": "terminal", "outcome": {"status": "aborted"}}
SLEEP = {"status": "sleeping", "checkpoint": {"phase": "run"}, "until": 1e15}
LIVE = ("pending", "running", "waiting", "sleeping", "completing")

OPEN: set[str] = set()
READ: dict[str, threading.Event] = {}
RUNS: dict[str, int] = {}


def reset() -> None:
    OPEN.clear()
    READ.clear()
    RUNS.clear()


def read_event(name: str) -> threading.Event:
    return READ.setdefault(name, threading.Event())


async def _work(task: Any, runtime: Any, _context: Any) -> None:
    given = task["input"]
    name = given["name"]
    RUNS[name] = RUNS.get(name, 0) + 1
    if given.get("read") is not None and not read_event(name).is_set():
        await runtime.context(given["read"])
        read_event(name).set()
    # Decided in the commit, as ``Rig.open`` opens a gate in one: a gate opened
    # in between would find the task awake and leave it asleep.
    await runtime.commit(lambda _tx, _row: DONE if name in OPEN else SLEEP)


async def _abort(_task: Any, runtime: Any, _context: Any) -> None:
    await runtime.commit(lambda _tx, _row: ABORTED)


WORK: Any = define_task(
    "test.idle.work", 1, lambda _: {"phase": "run"}, {"run": _work}, _abort
)


async def _wait(task: Any, runtime: Any, _context: Any) -> None:
    on = list(task["input"]["on"])
    await runtime.commit(
        lambda _tx, _row: {
            "status": "waiting",
            "checkpoint": {"phase": "done"},
            "on": on,
            "policy": "allSettled",
        }
    )


async def _done(_task: Any, runtime: Any, _context: Any) -> None:
    await runtime.commit(lambda _tx, _row: DONE)


WAITER: Any = define_task(
    "test.retention.waiter",
    1,
    lambda _: {"phase": "wait"},
    {"wait": _wait, "done": _done},
    _abort,
)


class Timers:
    """Host timers that never fire: Pi's declined background timers."""

    def set_timer(
        self, _callback: Callable[[], None], _delay: float
    ) -> Callable[[], None]:
        return lambda: None


def storage(kind: str, path: Path, name: str = "idle.sqlite") -> Any:
    if kind == "memory":
        return MemoryStorage()
    file = path / name
    return open_sqlite_storage(str(file), mode="open" if file.exists() else "create")


class Rig:
    """A Session and a resumed scheduler running ``WORK``; ``rows`` counts the
    entry rows of range scans (page size above 1)."""

    def __init__(
        self,
        backing: Any,
        *,
        clock: float = 1_000.0,
        retention: float = 600_000.0,
        defs: tuple[Any, ...] = (),
        resume: bool = True,
    ) -> None:
        self.backing = backing
        self.clock = clock
        self.retention = retention
        self.rows = 0
        scan = backing.scan_entries

        def counting(query: Any, limit: int, cursor: Any = None) -> Any:
            page = scan(query, limit, cursor)
            if limit > 1:
                self.rows += len(page.items)
            return page

        backing.scan_entries = counting
        self.session = Session(backing)
        self.scheduler = TaskScheduler(
            self.session,
            [WORK, WAITER, *defs],
            now=lambda: self.clock,
            set_timer=Timers().set_timer,
            context_retention_ms=lambda: self.retention,
        )
        self.scheduler.open()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        if resume:
            self.scheduler.resume()

    def close(self) -> None:
        try:
            self.session.close(timeout=10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)
            close = getattr(self.backing, "close", None)
            if close is not None:
                close()

    # -- commits ---------------------------------------------------------------

    def commit(self, change: Callable[[Any], Any]) -> Any:
        return self.session.commit(change)

    def conversation(self, entries: int = 2) -> int:
        cid: int = self.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        for index in range(entries):
            note: dict[str, Any] = {"kind": "app.note", "data": index}
            self.commit(
                lambda tx, n=note: tx.append_entry(  # type: ignore[misc]
                    cid, n
                )
            )
        return cid

    def work(
        self, name: str, into: int, read: int | None = None, *, background: bool = False
    ) -> int:
        given: dict[str, Any] = {"name": name}
        if read is not None:
            given["read"] = read
        id: int = self.commit(
            lambda tx: tx.create_task(
                WORK,
                given,
                ownership={"kind": "conversation"},
                conversation_id=into,
                background=background,
            )
        )
        if read is not None:
            assert read_event(name).wait(10), name
        return id

    def open(self, *names_ids: tuple[str, int]) -> None:
        """Open the gates and wake the sleeping tasks, in one commit."""

        def change(tx: Any) -> None:
            rows = [tx.task(id).to_tree() for _, id in names_ids]
            for (name, _), row in zip(names_ids, rows, strict=True):
                OPEN.add(name)
                if row["state"]["status"] == "sleeping":
                    state = {
                        "status": "pending",
                        "checkpoint": row["state"]["checkpoint"],
                    }
                    tx.set_task({**row, "state": state})

        self.commit(change)

    def end(self, name: str, id: int) -> dict[str, Any]:
        self.open((name, id))
        return self.wait_task(id)

    def rows_of(self, name: str, into: int, read: int) -> int:
        before = self.rows
        id = self.work(name, into, read)
        rows = self.rows - before
        self.end(name, id)
        return rows

    # -- waits -----------------------------------------------------------------

    def spawn(self, coroutine: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def idle(self, conversation_id: int | None) -> Any:
        return self.spawn(self.scheduler.await_idle(conversation_id))

    def wait_task(self, id: int) -> dict[str, Any]:
        record = self.spawn(self.scheduler.await_task(id)).result(20)
        tree: dict[str, Any] = record.to_tree()
        return tree

    def status(self, id: int) -> str:
        record = self.session.read_on_line(lambda: self.backing.task(id))
        status: str = record.to_tree()["state"]["status"]
        return status

    def eventually(self, check: Callable[[], bool], timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        while not check():
            assert time.monotonic() < deadline, "condition not reached"
            time.sleep(0.01)

    def quiet(self) -> None:
        """No task is pending or running (but those no definition takes), and
        the phase loop ran once more."""

        def settled() -> bool:
            rows: list[Any] = [r.to_tree() for r in self.scheduler.inspect()]
            return not any(
                row["state"]["status"] in ("pending", "running")
                and not row["kind"].endswith(".missing")
                for row in rows
            )

        self.eventually(settled)
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0), self.scheduler._loop).result(
            5
        )
        time.sleep(0.02)

    def state(self) -> dict[str, int]:
        return idle_state(self.scheduler)

    def sizes(self) -> dict[str, int]:
        return index_sizes(self.scheduler)


def settled(future: Any, delay: float = 0.2) -> bool:
    """Whether the future is done after the work it started had time to run."""
    time.sleep(delay)
    return bool(future.done())
