"""DE28e: the task graph view (Pi 1.5 ``observeTaskGraph``/``watchTaskGraph``).

Ported from Pi durable 1.5.0 (f9a26365) ``harness-task-graph.test.ts`` (every
case) and the graph half of ``harness-observers.test.ts`` over Memory, SQLite
and the SQLite store reopened after every commit, plus a reopened SQLite file
and SIGKILL cuts around a task's terminal commit in a child process. Pi's
Harness is native's ``TaskScheduler``; Pi's ``ControlledStorage.adopting`` is
checked here as "the commit is stored when the observer is called".
"""

from __future__ import annotations

import asyncio
import gc
import json
import signal
import subprocess
import sys
import threading
import time
import weakref
from typing import Any

import pytest
from sqlite_child_support import PRELUDE
from storage_contract_cases import backend as backend
from test_document_observers import _queued
from test_session_tx_core import Store, Worker

from pipy_harness.native.agent.json_values import OwnedJson
from pipy_harness.native.durable.delta_ops import apply_operations
from pipy_harness.native.durable.document_observers import WatchEnd
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.reports import Report
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session import (
    CancelLatch,
    SessionClosedError,
    WaitCancelled,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.task_graph import (
    TaskGraph,
    TaskGraphNode,
    TaskGraphState,
    TaskGraphValue,
    blocked_reason,
)
from pipy_harness.native.durable.tasks import define_task

WAIT = 10
DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
ABORTED = {"status": "terminal", "outcome": {"status": "aborted", "reason": "test"}}
STOPPED = WatchEnd("stopped")
ENDED = WatchEnd("ended")

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)


def until(check, what="condition"):
    deadline = time.monotonic() + WAIT
    while not check():
        assert time.monotonic() < deadline, f"{what} never held"
        time.sleep(0.005)


class Rig:
    """A Session over one backend with a root conversation and a scheduler."""

    def __init__(self, inner, definitions=(), *, agent=None):
        self.inner = inner
        self.store = Store(inner)
        self.reports: list[Report] = []
        self.session = Session(self.store, on_report=self.reports.append)
        self.root = self.session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        self.scheduler = TaskScheduler(self.session, list(definitions), agent=agent)
        self.scheduler.open()

    def create(self, definition, value=None, **options):
        options.setdefault("ownership", {"kind": "conversation"})
        return self.session.commit(
            lambda tx: tx.create_task(
                definition, value, conversation_id=self.root, **options
            )
        )

    def settle_graph(self):
        """Wait for a queued blocked refresh, then for the line once more."""
        graph = self.scheduler._task_graph
        until(lambda: graph is None or not graph._refresh_queued, "refresh")
        self.session.read_on_line(lambda: None)

    def close(self):
        self.store.release_all()
        if self.session.end is None:
            self.session.close(timeout=WAIT)


@pytest.fixture
def make(backend):
    made: list[Rig] = []

    def build(definitions=(), **options):
        rig = Rig(backend.new(), definitions, **options)
        made.append(rig)
        return rig

    yield build
    for rig in made:
        try:
            rig.close()
        except Exception:  # noqa: BLE001, S110 - a failed rig already failed
            pass


class Recorder:
    """A graph observer recording each call (thawed) and end."""

    def __init__(self, check=None):
        self.calls: list[Any] = []
        self.check = check

    def advance(self, call, context):
        assert context is None and type(call) is TaskGraphValue
        assert call.kind == "value" and call.retired is False
        stored = None if self.check is None else self.check(call)
        self.calls.append(("advance", call.value.thaw(), call.ops.thaw(), stored))

    def end(self, end):
        self.calls.append(("end", end))


async def gated(event, runtime):
    """Wait for ``event`` or the runtime's signal; True when the event came."""
    while not event.is_set():
        if runtime.signal.cancelled:
            return False
        await asyncio.sleep(0.002)
    return True


def statuses(graph):
    return {
        f"{node['kind']}#{node['id']}": node["state"]["status"]
        for node in graph["tasks"].values()
    }


def family(child_gate, late_gate):
    """Pi's parent: two owned conversations, a child to wait for, then a late
    child still live when it completes, so its outcome is held."""

    async def work(task, runtime, context):
        gate = late_gate if task["input"]["late"] else child_gate
        if await gated(gate, runtime):
            await runtime.commit(lambda tx, row: DONE)

    child = define_task(
        "test.graph-child", 1, lambda _: {"phase": "work"}, {"work": work}, _no_abort
    )

    async def spawn(task, runtime, context):
        async def conversations(tx, row):
            for _ in range(2):
                await tx._tx.create_conversation({"kind": "task", "taskId": task["id"]})

        # Two conversations in a commit that leaves the parent's record unchanged.
        await runtime.commit(conversations)

        async def join(tx, row):
            first = await tx.create_task(child, {"late": False})
            return {
                "status": "waiting",
                "checkpoint": {"phase": "join", "child": first},
                "on": [first],
                "policy": "allSettled",
            }

        await runtime.commit(join)

    async def join(task, runtime, context):
        async def late(tx, row):
            await tx.create_task(child, {"late": True})
            return {"status": "running", "checkpoint": {"phase": "finish"}}

        await runtime.commit(late)

    async def finish(task, runtime, context):
        await runtime.commit(lambda tx, row: DONE)

    parent = define_task(
        "test.graph-parent",
        1,
        lambda _: {"phase": "spawn"},
        {"spawn": spawn, "join": join, "finish": finish},
        _no_abort,
    )
    return parent, child


async def _no_abort(*_args):
    return None


def watching(scheduler, seen):
    watch = scheduler.watch_task_graph()

    def listener(call, context):
        seen.append(call.value.thaw())

    watch.start(listener)
    return watch


# -- harness-task-graph.test.ts ------------------------------------------------------


@BACKENDS
def test_follows_every_live_task_through_its_statuses_owner_edges_and_conversations(
    make,
):
    child_gate, late_gate = threading.Event(), threading.Event()
    parent_task, child_task = family(child_gate, late_gate)
    r = make([parent_task, child_task])
    seen: list[Any] = []
    graph = watching(r.scheduler, seen)
    assert graph.value.thaw() == {"tasks": {}}

    def rebuild():
        """The advanced value equals a fresh build once the last observer left."""
        nonlocal graph
        advanced = graph.value
        assert graph.stop() == STOPPED
        graph = watching(r.scheduler, seen)
        assert graph.value is not advanced
        assert graph.value == advanced

    parent = r.create(parent_task)
    key = str(parent)
    until(lambda: key in graph.value.tasks, "the parent node")
    assert graph.value.tasks[key].thaw() == {
        "id": parent,
        "kind": "test.graph-parent",
        "conversationId": r.root,
        "background": False,
        "abortRequested": False,
        "state": {"status": "pending", "phase": "spawn"},
        "conversations": [],
    }

    r.scheduler.resume()

    def child_running():
        tasks = graph.value.thaw()["tasks"]
        return len(tasks) == 2 and "running" in [
            n["state"]["status"]
            for n in tasks.values()
            if n["kind"] == "test.graph-child"
        ]

    until(child_running, "the running child")
    first = next(n for n in graph.value.tasks.values() if n.kind == "test.graph-child")
    node = graph.value.tasks[key]
    assert node.state.thaw() == {
        "status": "waiting",
        "phase": "join",
        "on": [first.id],
        "policy": "allSettled",
    }
    assert len(node.conversations) == 2
    assert list(node.conversations) == sorted(node.conversations)
    assert first.owner == parent and first.conversation_id == r.root
    owned = node.conversations[0]
    assert r.session.read_on_line(lambda: r.inner.conversation(owned)) is not None
    rebuild()

    child_gate.set()

    # The parent completes while the late child lives: its outcome is held.
    def held():
        nodes = graph.value.tasks
        late = [n for n in nodes.values() if n.kind == "test.graph-child"]
        return nodes[key].state.status == "completing" and [
            n.state.status for n in late
        ] == ["running"]

    until(held, "a held outcome beside the running late child")
    assert graph.value.tasks[key].state.thaw() == {
        "status": "completing",
        "outcome": "completed",
    }
    assert str(first.id) not in graph.value.tasks
    # Owned conversations stay listed while the owner lives.
    assert graph.value.tasks[key].conversations == node.conversations
    rebuild()

    late_gate.set()
    asyncio.run(asyncio.wait_for(r.scheduler.await_task(parent), WAIT))
    until(lambda: graph.value.thaw() == {"tasks": {}}, "an empty graph")
    # Every revision is one commit that changed a node; none repeats its
    # predecessor (a rebuild restarts the comparison at its acquisition value).
    for earlier, later in zip(seen, seen[1:], strict=False):
        assert earlier != later
    # The commit that created the two conversations published one revision.
    assert any(
        len(value["tasks"].get(key, {}).get("conversations", ())) == 2 for value in seen
    )
    graph.stop()


@pytest.mark.parametrize("acquire", ["sync", "async"])
def test_builds_from_committed_tasks_pending_after_reopen_and_marks_aborts(
    tmp_path, acquire
):
    path = str(tmp_path / "graph.sqlite")
    gate = threading.Event()

    async def run(task, runtime, context):
        if await gated(gate, runtime):
            await runtime.commit(lambda tx, row: DONE)

    async def abort(task, runtime, context):
        await runtime.commit(lambda tx, row: ABORTED)

    work = define_task(
        "test.graph-work", 1, lambda _: {"phase": "work"}, {"work": run}, abort
    )
    session = Session(open_sqlite_storage(path, mode="create"))
    root = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def create(tx):
        # Native runs one root task at a time, in ID order: the background
        # task runs first, so the abort below reaches a running task.
        background = tx.create_task(
            work,
            None,
            ownership={"kind": "conversation"},
            conversation_id=root,
            background=True,
        )
        foreground = tx.create_task(
            work, None, ownership={"kind": "conversation"}, conversation_id=root
        )
        owned = tx.create_conversation({"kind": "task", "taskId": foreground}).id
        return foreground, background, owned

    foreground, background, owned = session.commit(create)
    scheduler = TaskScheduler(session, [work])
    scheduler.open()
    scheduler.resume()
    running = scheduler.watch_task_graph()
    running.start(lambda call, context: None)
    until(
        lambda: (
            statuses(running.value.thaw())
            == {
                f"test.graph-work#{foreground}": "pending",
                f"test.graph-work#{background}": "running",
            }
        ),
        "the running background task",
    )
    session.close(timeout=WAIT)
    assert running.wait_closed(timeout=WAIT) == ENDED

    # Acquired after reopen: built from the committed records and owner edges;
    # open reconciled running to pending.
    session = Session(open_sqlite_storage(path, mode="open"))
    scheduler = TaskScheduler(session, [work])
    scheduler.open()
    try:
        if acquire == "sync":
            watch = scheduler.watch_task_graph()
        else:

            async def acquired():
                return await scheduler.awatch_task_graph()

            watch = asyncio.run(acquired())
        assert statuses(watch.value.thaw()) == {
            f"test.graph-work#{foreground}": "pending",
            f"test.graph-work#{background}": "pending",
        }
        assert watch.value.tasks[str(foreground)].conversations == (owned,)
        assert watch.value.tasks[str(background)].background is True

        # Exact frames: replaying their operations from the acquisition
        # revision gives each delivered value.
        replica = [OwnedJson(watch.value.thaw())]
        frames: list[Any] = []
        mismatches: list[Any] = []

        def listener(call, context):
            replica[0] = apply_operations(replica[0], call.ops)
            if replica[0].thaw() != call.value.thaw():
                mismatches.append(call.ops.thaw())
            frames.append(call.ops.thaw())

        watch.start(listener)
        scheduler.resume()
        until(
            lambda: (
                watch.value.tasks.get(str(background)) is not None
                and watch.value.tasks[str(background)].state.status == "running"
            ),
            "the background task running",
        )
        assert asyncio.run(scheduler.aabort_task(background)) == "marked"
        asyncio.run(asyncio.wait_for(scheduler.await_task(background), WAIT))
        until(lambda: str(background) not in watch.value.tasks, "the abort")
        assert not mismatches
        marked = [
            f
            for f in frames
            if f[:1]
            and f[0][:2] == ["s", ["tasks", str(background)]]
            and f[0][2]["abortRequested"] is True
        ]
        assert marked
        assert frames[-1] == [["d", ["tasks", str(background)]]]
        assert list(replica[0].thaw()["tasks"]) == [str(foreground)]
        watch.stop()
        gate.set()
        asyncio.run(asyncio.wait_for(scheduler.await_task(foreground), WAIT))
    finally:
        session.close(timeout=WAIT)


@BACKENDS
def test_lists_owned_conversations_in_id_order_whatever_order_one_commit_creates_them(
    make,
):
    gate = threading.Event()
    created: list[int] = []

    async def spawn(task, runtime, context):
        async def change(tx, row):
            ownership = {"kind": "task", "taskId": task["id"]}
            entry = (await tx.entries())[-1]
            forked = await tx._tx.fork_conversation(
                task["conversationId"], entry.id, ownership
            )
            fresh = await tx._tx.create_conversation(ownership)
            created.extend((forked.id, fresh.id))

        await runtime.commit(change)
        if await gated(gate, runtime):
            await runtime.commit(lambda tx, row: DONE)

    spawner = define_task(
        "test.graph-spawner",
        1,
        lambda _: {"phase": "spawn"},
        {"spawn": spawn},
        _no_abort,
    )
    r = make([spawner])
    graph = r.scheduler.watch_task_graph()
    graph.start(lambda call, context: None)

    def create(tx):
        tx.append_entry(r.root, {"kind": "note"})
        return tx.create_task(
            spawner, None, ownership={"kind": "conversation"}, conversation_id=r.root
        )

    id = r.session.commit(create)
    r.scheduler.resume()
    until(
        lambda: len(getattr(graph.value.tasks.get(str(id)), "conversations", ())) == 2,
        "two owned conversations",
    )
    advanced = graph.value
    assert list(advanced.tasks[str(id)].conversations) == sorted(created)
    graph.stop()
    rebuilt = r.scheduler.watch_task_graph()
    assert rebuilt.value == advanced
    rebuilt.stop()
    gate.set()
    asyncio.run(asyncio.wait_for(r.scheduler.await_task(id), WAIT))


@BACKENDS
@pytest.mark.parametrize("spelling", ["watch", "observe", "awatch", "aobserve"])
def test_registers_nothing_for_an_acquisition_cancelled_while_it_waits(make, spelling):
    _parent, child = family(threading.Event(), threading.Event())
    r = make()
    r.create(child, {"late": False})
    gate = r.store.hold("commit")
    blocking = Worker(
        "commit",
        lambda: r.session.commit(
            lambda tx: tx.append_entry(r.root, {"kind": "blocker"})
        ),
    )
    blocking.thread.start()
    assert gate.entered.wait(WAIT)
    latch = CancelLatch()
    recorder = Recorder()

    def acquire():
        if spelling == "watch":
            return r.scheduler.watch_task_graph(cancel=latch.view())
        if spelling == "observe":
            return r.scheduler.observe_task_graph(recorder, cancel=latch.view())

        async def run():
            if spelling == "awatch":
                return await r.scheduler.awatch_task_graph(cancel=latch.view())
            return await r.scheduler.aobserve_task_graph(recorder, cancel=latch.view())

        return asyncio.run(run())

    attaching = Worker("attach", acquire)
    attaching.thread.start()
    _queued(r)
    latch.cancel()
    gate.release.set()
    blocking.value()
    with pytest.raises(WaitCancelled):
        attaching.value()
    assert r.scheduler._task_graph is None or r.scheduler._task_graph.mount is None
    r.session.commit(lambda tx: tx.append_entry(r.root, {"kind": "after"}))
    # No observer kept the mount: each new observer builds a new revision.
    first = r.scheduler.watch_task_graph()
    value = first.value
    first.stop()
    second = r.scheduler.watch_task_graph()
    assert second.value is not value and second.value == value
    second.stop()
    assert recorder.calls == []


@BACKENDS
def test_publishes_no_revision_for_a_commit_that_changes_no_node_and_shares_one_mount(
    make,
):
    gate, reached = threading.Event(), threading.Event()

    async def work(task, runtime, context):
        await runtime.memo("seen", True)
        reached.set()
        if await gated(gate, runtime):
            await runtime.commit(lambda tx, row: DONE)

    memo = define_task(
        "test.graph-memo", 1, lambda _: {"phase": "work"}, {"work": work}, _no_abort
    )
    r = make([memo])
    id = r.create(memo)
    first = r.scheduler.watch_task_graph()
    second = r.scheduler.watch_task_graph()
    assert second.value is first.value
    updates: list[str] = []

    def listener(call, context):
        node = call.value.tasks.get(str(id))
        updates.append("gone" if node is None else node.state.status)

    first.start(listener)
    r.scheduler.resume()
    assert reached.wait(WAIT)
    r.session.read_on_line(lambda: None)
    until(lambda: updates == ["running"], "the reservation")
    # Reservation changed the node; the memo commit did not.
    time.sleep(0.05)
    assert updates == ["running"]
    gate.set()
    asyncio.run(asyncio.wait_for(r.scheduler.await_task(id), WAIT))
    until(lambda: updates == ["running", "gone"], "the terminal commit")
    last = first.value
    first.stop()
    second.stop()
    # No observer is left, so the mount was dropped: a new one builds anew.
    rebuilt = r.scheduler.watch_task_graph()
    assert rebuilt.value == last and rebuilt.value is not last
    rebuilt.stop()


@BACKENDS
def test_advances_with_the_conversation_view_at_the_publication_of_one_commit(make):
    parent, child = family(threading.Event(), threading.Event())
    r = make([parent, child])
    seen: list[str] = []

    class Record:
        def __init__(self, name):
            self.name = name

        def advance(self, call, context):
            seen.append(f"{self.name} stored={committed[0] in stored_ids()}")

        def end(self, end):
            pass

    committed: list[int] = [0]

    def stored_ids():
        from pipy_harness.native.durable.storage import TaskQuery

        page = r.inner.scan_tasks(TaskQuery({}), 64)
        return [record.to_tree()["id"] for record in page.items]

    view = r.session.observe_conversation(r.root, Record("view"))
    graph = r.scheduler.observe_task_graph(Record("graph"))

    def change(tx):
        tx.append_entry(r.root, {"kind": "note"})
        committed[0] = tx.create_task(
            parent, None, ownership={"kind": "conversation"}, conversation_id=r.root
        )

    r.session.commit(change)
    # Both at the one publication, after Storage stored it, in no promised order.
    assert sorted(seen) == ["graph stored=True", "view stored=True"]
    view.detach()
    graph.detach()


# -- harness-observers.test.ts (graph half) --------------------------------------------


@BACKENDS
def test_starts_at_the_current_value_and_ends_failed_at_close_while_a_watch_ends(make):
    r = make()
    graph = Recorder()
    observation = r.scheduler.observe_task_graph(graph)
    assert observation.value.thaw() == {"tasks": {}}
    r.session.commit(lambda tx: tx.append_entry(r.root, {"kind": "note"}))
    # No task changed: the graph got nothing.
    assert graph.calls == []
    watch = r.scheduler.watch_task_graph()
    r.session.close(timeout=WAIT)
    assert len(graph.calls) == 1
    kind, end = graph.calls[0]
    assert kind == "end" and end.kind == "failed"
    assert type(end.error) is RuntimeError and str(end.error) == "session closed"
    assert watch.wait_closed(timeout=WAIT) == ENDED


@BACKENDS
def test_ends_with_the_error_that_failed_the_session(make):
    r = make()

    class Refusing(Recorder):
        """A failure asks no observer how it ends."""

        @property
        def ends_ended_at_close(self):
            raise RuntimeError("asked")

    refusing, graph = Refusing(), Recorder()
    r.scheduler.observe_task_graph(refusing)
    r.scheduler.observe_task_graph(graph)
    failure = RuntimeError("disk gone")
    r.store.fault("commit", failure)
    with pytest.raises(Exception, match="disk gone"):
        r.session.commit(lambda tx: tx.append_entry(r.root, {"kind": "note"}))
    until(lambda: graph.calls, "the end")
    assert refusing.calls == graph.calls == [("end", WatchEnd("failed", failure))]


@BACKENDS
def test_reports_a_throwing_observer_detaches_it_and_keeps_the_graph_going(make):
    _parent, child = family(threading.Event(), threading.Event())
    r = make()
    bug = RuntimeError("observer bug")
    ends: list[Any] = []

    class Throwing:
        def advance(self, call, context):
            raise bug

        def end(self, end):
            ends.append(end)

    r.scheduler.observe_task_graph(Throwing())
    healthy = Recorder()
    r.scheduler.observe_task_graph(healthy)
    r.create(child, {"late": False})
    r.create(child, {"late": True})
    assert [report.kind for report in r.reports] == ["listener_error"]
    assert ends == [WatchEnd("listener_error", bug)]
    assert len(healthy.calls) == 2
    r.session.close(timeout=WAIT)
    assert len(ends) == 1


@BACKENDS
@pytest.mark.parametrize("spelling", ["observe", "watch", "aobserve", "awatch"])
def test_refuses_on_a_closed_session(make, spelling):
    r = make()
    r.session.close(timeout=WAIT)

    async def run():
        if spelling == "aobserve":
            return await r.scheduler.aobserve_task_graph(Recorder())
        return await r.scheduler.awatch_task_graph()

    with pytest.raises(SessionClosedError):
        if spelling == "observe":
            r.scheduler.observe_task_graph(Recorder())
        elif spelling == "watch":
            r.scheduler.watch_task_graph()
        else:
            asyncio.run(run())


def _missing():
    async def run(task, runtime, context):
        await runtime.commit(lambda tx, row: DONE)

    return define_task(
        "test.observers.missing", 1, lambda _: {"phase": "run"}, {"run": run}, _no_abort
    )


@BACKENDS
def test_advances_a_graph_observer_with_a_blocked_refresh_outside_any_commit(make):
    missing = _missing()
    registry = Registry()
    r = make(agent=AgentSource(registry))
    graph = Recorder(check=lambda call: r.session._owner._line_holder() is not None)
    observation = r.scheduler.observe_task_graph(graph)
    # Scheduling is not resumed: the task stays pending, blocked while its
    # definition is missing.
    id = r.create(missing)
    key = str(id)
    assert len(graph.calls) == 1
    kind, value, ops, _ = graph.calls[0]
    assert value["tasks"][key]["blocked"] == "missing_task"
    assert ops == [["s", ["tasks", key], value["tasks"][key]]]
    commits = len(r.store.commits)
    registry.install(Extension("late", tasks=(missing,)))
    until(lambda: len(graph.calls) == 2, "the refresh")
    # The registry change re-derives the reason on the line, with no commit.
    kind, value, ops, on_line = graph.calls[1]
    assert ops == [["d", ["tasks", key, "blocked"]]]
    assert "blocked" not in value["tasks"][key] and on_line is True
    assert len(r.store.commits) == commits
    r.scheduler.resume()
    asyncio.run(asyncio.wait_for(r.scheduler.await_task(id), WAIT))
    observation.detach()


@BACKENDS
def test_a_registry_change_while_the_first_mount_builds_refreshes_it(make, monkeypatch):
    """Review round 1: the change lands after the build read the registry and
    before the mount is installed, when no mount can hear it."""
    from pipy_harness.native.durable import scheduler_registry, task_graph

    missing = _missing()
    registry = Registry()
    registry.install(Extension("jobs", tasks=(missing,)))
    r = make(agent=AgentSource(registry))
    id = r.create(missing)
    key = str(id)
    heard = threading.Event()
    notify = scheduler_registry.blocked_changed

    def heard_change(scheduler):
        notify(scheduler)
        heard.set()

    monkeypatch.setattr(scheduler_registry, "blocked_changed", heard_change)
    read = task_graph._Graph._registry

    def read_then_uninstall(graph):
        value = read(graph)
        registry.uninstall("jobs")
        # The phase loop syncs and announces it without the line.
        assert heard.wait(WAIT)
        return value

    monkeypatch.setattr(task_graph._Graph, "_registry", read_then_uninstall)
    graph = Recorder()
    observation = r.scheduler.observe_task_graph(graph)
    monkeypatch.setattr(task_graph._Graph, "_registry", read)
    assert observation.value.tasks[key].blocked is None
    until(lambda: graph.calls, "the refresh")
    assert graph.calls[0][2] == [["s", ["tasks", key, "blocked"], "missing_task"]]
    observation.detach()


@BACKENDS
def test_a_definition_publication_and_a_failed_migration_refresh_blocked(make):
    old = define_task(
        "test.graph-migrating",
        1,
        lambda _: {"phase": "run"},
        {"run": _no_abort},
        _no_abort,
    )
    tried = threading.Event()

    def failing(*_):
        tried.set()
        raise ValueError("cannot migrate")

    async def run(task, runtime, context):
        await runtime.commit(lambda tx, row: DONE)

    newer = define_task(
        "test.graph-migrating",
        2,
        lambda _: {"phase": "run"},
        {"run": run},
        _no_abort,
        migrate=failing,
    )
    r = make()
    id = r.create(old)
    key = str(id)
    graph = Recorder()
    observation = r.scheduler.observe_task_graph(graph)
    assert observation.value.tasks[key].blocked == "missing_task"
    commits = len(r.store.commits)
    # A newer definition with a migration takes it until migrating fails.
    assert r.scheduler.install_definition(newer) is True
    r.settle_graph()
    assert graph.calls[-1][2] == [["d", ["tasks", key, "blocked"]]]
    r.scheduler.resume()
    assert tried.wait(WAIT)
    until(lambda: len(graph.calls) == 2, "the failed-migration refresh")
    r.settle_graph()
    assert graph.calls[-1][2] == [["s", ["tasks", key, "blocked"], "migration_failed"]]
    assert len(r.store.commits) == commits
    # Removing the definition, once the drain that migrated ended: missing again.
    until(lambda: not r.scheduler._draining, "the drain's end")
    assert r.scheduler.remove_definition("test.graph-migrating") is True
    r.settle_graph()
    assert graph.calls[-1][2] == [["s", ["tasks", key, "blocked"], "missing_task"]]
    assert len(graph.calls) == 3
    observation.detach()


@BACKENDS
def test_keeps_no_detached_observer_alive(make):
    r = make()

    def attach(detach):
        observer = Recorder()
        observation = r.scheduler.observe_task_graph(observer)
        if detach:
            observation.detach()
        return observation, weakref.ref(observer)

    attached, kept = attach(False)
    gc.collect()
    assert kept() is not None
    attached.detach()
    _observation, dropped = attach(True)
    gc.collect()
    assert dropped() is None


# -- blocked reasons (pure) ------------------------------------------------------------


def test_blocked_reason_follows_pi_blocked_reason():
    from pipy_harness.native.durable.definition_generation import (
        DefinitionBinding,
        DefinitionGeneration,
    )
    from pipy_harness.native.durable.task_graph import _Subject

    def task(version, migrate=None):
        return define_task(
            "test.kind",
            version,
            lambda _: {"phase": "run"},
            {"run": _no_abort},
            _no_abort,
            migrate=migrate,
        )

    def subject(version=1, status="pending", abort=False, reason=None):
        return _Subject(1, "test.kind", version, abort, reason, status, False)

    def migrate(*_):
        return {"input": None, "checkpoint": {"phase": "run"}}

    v1, v2 = DefinitionBinding.own(task(1)), DefinitionBinding.own(task(2, migrate))
    plain = DefinitionBinding.own(task(2))
    none = DefinitionGeneration(())
    assert blocked_reason(subject(), none, {}) == "missing_task"
    assert blocked_reason(subject(), DefinitionGeneration((v1,)), {}) is None
    assert blocked_reason(subject(2), DefinitionGeneration((v1,)), {}) == "task_too_old"
    assert blocked_reason(subject(), DefinitionGeneration((v2,)), {}) is None
    assert (
        blocked_reason(subject(), DefinitionGeneration((v2,)), {1: v2})
        == "migration_failed"
    )
    assert blocked_reason(subject(), DefinitionGeneration((plain,)), {}) == (
        "migration_failed"
    )
    # Running, held and explicitly marked tasks are never blocked; a restart
    # mark waits for its definition.
    for status in ("running", "completing"):
        assert blocked_reason(subject(status=status), none, {}) is None
    assert blocked_reason(subject(abort=True), none, {}) is None
    assert blocked_reason(subject(abort=True, reason="restart"), none, {}) == (
        "missing_task"
    )


def test_records_thaw_to_pi_shapes():
    node = TaskGraphNode(
        4,
        "k",
        1,
        3,
        True,
        False,
        TaskGraphState("sleeping", "nap", until=12),
        (5, 6),
        "task_too_old",
    )
    assert TaskGraph({"4": node}).thaw() == {
        "tasks": {
            "4": {
                "id": 4,
                "kind": "k",
                "conversationId": 1,
                "owner": 3,
                "background": True,
                "abortRequested": False,
                "state": {"status": "sleeping", "phase": "nap", "until": 12},
                "conversations": [5, 6],
                "blocked": "task_too_old",
            }
        }
    }
    waiting = TaskGraphState("waiting", "join", on=(2,), policy="failFast")
    assert waiting.thaw() == {
        "status": "waiting",
        "phase": "join",
        "on": [2],
        "policy": "failFast",
    }
    assert TaskGraphState("completing", outcome="faulted").thaw() == {
        "status": "completing",
        "outcome": "faulted",
    }


# -- SIGKILL around a task's terminal commit --------------------------------------------

CHILD = r"""
import asyncio, threading, signal
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

path, cut = sys.argv[1], sys.argv[2]
DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}

def die(_connection=None):
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

async def run(task, runtime, context):
    setattr(sqlite, "_" + cut + "_commit", die)
    await runtime.commit(lambda tx, row: DONE)

async def abort(*_):
    return None

work = define_task("test.graph-cut", 1, lambda _: {"phase": "run"}, {"run": run}, abort)
session = Session(open_sqlite_storage(path, mode="create"))
cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
tid = session.commit(lambda tx: tx.create_task(
    work, None, ownership={"kind": "conversation"}, conversation_id=cid))
say("ids", tid=tid)
scheduler = TaskScheduler(session, [work])
scheduler.open()

class Observer:
    def advance(self, call, context):
        say("advance", value=call.value.thaw())
    def end(self, end):
        say("end", kind=end.kind)

scheduler.observe_task_graph(Observer())
scheduler.resume()
threading.Event().wait(30)
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sigkill_around_a_terminal_commit_reopens_at_storage(tmp_path, cut):
    path = tmp_path / "store.sqlite"
    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(path), cut],
        capture_output=True,
        timeout=60,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    events = [json.loads(line) for line in child.stdout.decode().splitlines()]
    key = str(events[0]["tid"])
    # The graph saw the reservation and nothing of the cut commit: observers
    # see a stored commit only at its publication, after COMMIT.
    assert [e["value"]["tasks"][key]["state"]["status"] for e in events[1:]] == [
        "running"
    ]
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        scheduler = TaskScheduler(session, [])
        scheduler.open()
        tasks = scheduler.observe_task_graph(Recorder()).value.thaw()["tasks"]
        if cut == "before":
            # Open reconciled the surviving running task to pending.
            assert tasks[key]["state"] == {"status": "pending", "phase": "run"}
            assert tasks[key]["blocked"] == "missing_task"
        else:
            assert tasks == {}
    finally:
        session.close(timeout=WAIT)
