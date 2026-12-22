"""DE25a: tool rounds, unoffered calls as tasks and sequential rounds.

Pi 1.5.0 (f9a26365) ``generation.ts`` ``startToolRound`` and the ``tools``
phase, ``tool.ts`` ``isUnoffered`` (bridge U46), over Memory and SQLite:
every call of a round gets a ``pi.tool`` version 3 task in call order, a
call its request did not offer is flagged and settles ``tool_unavailable``
in its own task through ``afterTool``, a sequential round starts one call
at a time, an abort keeps a call that has not started from running, and
the transcript keeps call order.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from generation_support import admit, definition, seed
from test_tool_boundaries import MultiRound, isolated, run_idle
from test_tool_execution import KeyedTool

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable import completed_values
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_tasks import TOOL_VERSION
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)

NAMES = ("read", "bash", "edit")


@pytest.fixture(name="session", params=["memory", "sqlite"])
def session_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


class Gate(KeyedTool):
    """Blocks its first call until released."""

    def __init__(self, name, calls):
        super().__init__(name, calls)
        self.entered = threading.Event()
        self.release = threading.Event()

    def invoke(self, request, context):
        if not self.entered.is_set():
            self.entered.set()
            self.release.wait(10)
        return super().invoke(request, context)


class Rig:
    """Tools ``read``, ``bash`` and ``edit`` (``sequential`` names those the
    registry declares sequential), a generation reading the agent and
    ``afterTool`` recording every result it sees."""

    def __init__(self, tmp_path, rounds, sequential=(), settings=None, gate=None):
        self.calls: list[Any] = []
        self.ports = {
            name: (Gate if name == gate else KeyedTool)(name, self.calls)
            for name in NAMES
        }
        self.after: list[Any] = []

        def observe(call, result, api, context):
            self.after.append((call.name, call.code, result.content.value))

        self.registry: Registry[DurableTool] = Registry()
        self.registry.install(
            Extension(
                "coding",
                tools=tuple(
                    DurableTool(
                        replace(p.definition, execution_mode="sequential")
                        if n in sequential
                        else p.definition
                    )
                    for n, p in self.ports.items()
                ),
                hooks=(Hook("pi.tool", {"afterTool": observe}),),
            )
        )
        self.wire = MultiRound(rounds)
        self.generation = definition(
            tmp_path,
            self.wire,
            agent=AgentSource(self.registry, settings=settings),
        )
        self.tool = define_tool_task(
            {
                name: ToolRegistration(port, "fixture", "1", "safe")
                for name, port in self.ports.items()
            },
            workspace_root=tmp_path,
        )
        self.seed = snapshot_provider_request(
            replace(
                seed(tmp_path).request,
                system_prompt="",
                available_tools=tuple(p.definition for p in self.ports.values()),
            )
        )

    def admit(self, session, change=None):
        conversation, _, task = admit(session, self.generation, self.seed)
        if change is not None:
            session.commit(lambda tx: configure(tx, conversation, change))
        return conversation, task

    def run(self, session, change=None):
        conversation, task = self.admit(session, change)
        self.scheduler = run_idle(session, [self.generation, self.tool])
        return conversation, record(self.scheduler, task)


def record(scheduler, task):
    return next(r.to_tree() for r in scheduler.inspect() if r.id == task)


def entries(session, conversation) -> list[dict]:
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return [e.to_tree() for e in sorted(found, key=lambda e: e.id)]


def transcript(session, conversation) -> list[Any]:
    """The tool results in transcript order: a parallel round's calls run
    beside each other (DE25e), so this is their completion order."""
    return [
        (row, decode_canonical(row["model"][0]))
        for row in entries(session, conversation)
        if row["kind"] == "pi.tool-result"
    ]


def results(session, conversation) -> list[Any]:
    """The tool results in call order (the fixtures' ``call:<n>``), each
    round after the one before: a round's results follow its assistant
    entry and precede the next one, in completion order (DE25e)."""
    keyed, round_ = [], 0
    for row in entries(session, conversation):
        if row["kind"] == "pi.assistant":
            round_ += 1
        elif row["kind"] == "pi.tool-result":
            message: Any = decode_canonical(row["model"][0])
            index = int(message.provider_correlation_id.split(":")[1])
            keyed.append(((round_, index), (row, message)))
    return [item for _, item in sorted(keyed, key=lambda pair: pair[0])]


def tool_rows(scheduler) -> list[dict]:
    return sorted(
        (
            t
            for t in (r.to_tree() for r in scheduler.inspect())
            if t["kind"] == "pi.tool"
        ),
        key=lambda r: r["id"],
    )


def sent(wire, index) -> list[tuple[str, str]]:
    """The tool results the ``index``-th provider request sent, in order."""
    body = wire.calls[index][1].get("json") or wire.calls[index][1].get("body")
    return [
        (m["tool_call_id"], m["content"])
        for m in body["messages"]
        if m["role"] == "tool"
    ]


def test_the_tool_task_is_version_3():
    assert TOOL_VERSION == 3


def test_an_unoffered_call_settles_in_its_own_flagged_task(session, tmp_path):
    rig = Rig(tmp_path, (("bash", "read"), ()))
    conversation, parent = rig.run(session, AgentChange(model_tools=["read"]))
    assert parent["state"]["outcome"]["status"] == "completed", parent
    rows = tool_rows(rig.scheduler)
    assert [(r["version"], r["input"].get("unoffered")) for r in rows] == [
        (3, True),
        (3, None),
    ]
    assert all(r["state"]["outcome"]["status"] == "completed" for r in rows)
    # The unoffered call never resolved its tool: only read ran.
    assert [c[0] for c in rig.calls] == ["read"]
    (bash, bash_message), (read, _) = results(session, conversation)
    assert bash["byTaskId"] == rows[0]["id"]
    assert bash_message.is_error
    unavailable = (
        "<harness>\n[error (tool_unavailable)] Tool bash is not available\n</harness>"
    )
    assert bash_message.content.value == unavailable
    # afterTool ran on the unoffered call's result too, as each call ended
    # (completion order, DE25e).
    assert sorted(rig.after) == [
        ("bash", "tool_unavailable", ""),
        ("read", None, "actual:read"),
    ]
    assert [content for _, content in sent(rig.wire, 1)] == [
        unavailable,
        "actual:read",
    ]


def test_parallel_rounds_admit_every_call_before_the_first_runs(session, tmp_path):
    rig = Rig(tmp_path, (("read", "bash"), ()))
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    rows = tool_rows(rig.scheduler)
    found = [row["id"] for row, _ in results(session, conversation)]
    # Both tasks exist before the first result (one ID namespace).
    assert rows[1]["id"] < min(found)


@pytest.mark.parametrize(
    ("sequential", "settings"),
    [
        (("bash",), None),
        ((), HarnessSettings(tool_execution="sequential")),
    ],
)
def test_a_sequential_round_starts_one_call_at_a_time(
    session, tmp_path, sequential, settings
):
    rig = Rig(tmp_path, (("read", "bash", "edit"), ()), sequential, settings)
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    rows = tool_rows(rig.scheduler)
    found = results(session, conversation)
    # Each later task is created after the previous call's result.
    assert [r["id"] for r in rows] == sorted(r["id"] for r in rows)
    assert found[0][0]["id"] < rows[1]["id"] < found[1][0]["id"] < rows[2]["id"]
    assert [c[0] for c in rig.calls] == ["read", "bash", "edit"]
    assert [m.content.value for _, m in found] == [
        "actual:read",
        "actual:bash",
        "actual:edit",
    ]


def test_an_unoffered_sequential_tool_does_not_serialize(session, tmp_path):
    rig = Rig(tmp_path, (("read", "bash"), ()), sequential=("bash",))
    conversation, parent = rig.run(session, AgentChange(model_tools=["read"]))
    assert parent["state"]["outcome"]["status"] == "completed", parent
    rows = tool_rows(rig.scheduler)
    (first, _), _ = results(session, conversation)
    assert rows[1]["id"] < first["id"]


def test_an_abort_keeps_a_call_not_started_from_running(session, tmp_path, monkeypatch):
    """Native has no public abort of a waiting generation (DE22d2), so the
    generation's abort closure runs on a real round whose generation is
    stopped before it starts its second call (the hold a pipy before DE25b
    wrote for a terminate result)."""
    from pipy_harness.native.durable import generation
    from pipy_harness.native.durable.generation import _close_aborted_round
    from pipy_harness.native.durable.scheduler import TaskTx

    async def stopped(tx, frame):
        held = frame.to_tree()
        held["phase"] = "blocked"
        return {"status": "pending", "checkpoint": held}

    monkeypatch.setattr(generation, "start_next", stopped)
    rig = Rig(tmp_path, (("read", "bash", "edit"), ()), sequential=("read",))
    conversation, task = rig.admit(session, AgentChange(model_tools=["read", "bash"]))
    scheduler = run_idle(session, [rig.generation, rig.tool])
    parent = record(scheduler, task)
    assert parent["state"]["checkpoint"]["phase"] == "blocked", parent
    # Only the first call ever had a task; the others never started.
    assert len(tool_rows(scheduler)) == 1
    assert [c[0] for c in rig.calls] == ["read"]

    async def close(tx):
        current = {**(await tx.task(task)).to_tree(), "abortRequested": True}
        await _close_aborted_round(TaskTx(tx, conversation, task), current)

    asyncio.run(session.acommit(close))
    found = results(session, conversation)
    assert [m.provider_correlation_id for _, m in found] == [
        "call:0",
        "call:1",
        "call:2",
    ]
    tail = [(m.content.value, m.details) for _, m in found][-2:]
    assert tail == [
        (
            "<harness>\n[error (aborted)] Tool bash was aborted\n</harness>",
            {"code": "aborted"},
        ),
        (
            "<harness>\n[error (tool_unavailable)] Tool edit is not available\n</harness>",
            {"code": "tool_unavailable"},
        ),
    ]
    assert len(tool_rows(scheduler)) == 1


def _agent(rig):
    from generation_support import agent_of

    return agent_of([rig.generation, rig.tool])


CHILD = r"""
import os, signal, sys, threading
sys.path[:0] = [{tests!r}]
from pathlib import Path
from test_tool_rounds import kill_rig
kill_rig(Path({root!r}), {db!r}, {cut!r})
"""


class Killing(KeyedTool):
    """Counts its applications in a file and SIGKILLs the process on cut."""

    def __init__(self, name, calls, root, cut):
        super().__init__(name, calls)
        self.root, self.cut = root, cut

    def invoke(self, request, context):
        result = super().invoke(request, context)
        with open(self.root / ("effects-" + request.tool_name), "a") as out:
            out.write(context.call_key + "\n")
        if self.cut == request.tool_name:
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait()
        return result


def kill_rig(root: Path, db: str, cut: str) -> None:
    """Run a sequential round of ``read`` then ``bash``; killed in ``cut``."""
    rig = Rig(root, (("read", "bash"), ()), sequential=("read",))
    for name in ("read", "bash"):
        port = Killing(name, rig.calls, root, cut)
        rig.ports[name] = port
    rig.tool = define_tool_task(
        {
            name: ToolRegistration(port, "fixture", "1", "safe")
            for name, port in rig.ports.items()
        },
        workspace_root=root,
    )
    session = Session(open_sqlite_storage(db, mode="open"))
    try:
        run_idle(session, [rig.generation, rig.tool])
    finally:
        session.close(timeout=10)


def effects(root, name):
    path = root / ("effects-" + name)
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("cut", ["read", "bash"])
def test_a_kill_mid_round_never_repeats_a_committed_effect(tmp_path, monkeypatch, cut):
    isolated(monkeypatch, tmp_path)
    db = str(tmp_path / "session.sqlite")
    rig = Rig(tmp_path, (("read", "bash"), ()), sequential=("read",))
    session = Session(open_sqlite_storage(db, mode="create"))
    try:
        conversation, task = rig.admit(session)
    finally:
        session.close(timeout=10)
    tests = str(Path(__file__).parent)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD.format(tests=tests, root=str(tmp_path), db=db, cut=cut),
        ],
        env={**os.environ},
        timeout=60,
        capture_output=True,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()[-2000:]
    before = {name: effects(tmp_path, name) for name in ("read", "bash")}
    assert len(before[cut]) == 1
    session = Session(open_sqlite_storage(db, mode="open"))
    try:
        # The first request was answered before the kill.
        rig = Rig(tmp_path, ((),), sequential=("read",))
        for name in ("read", "bash"):
            rig.ports[name] = Killing(name, rig.calls, tmp_path, "")
        rig.tool = define_tool_task(
            {
                name: ToolRegistration(port, "fixture", "1", "safe")
                for name, port in rig.ports.items()
            },
            workspace_root=tmp_path,
        )
        scheduler = run_idle(session, [rig.generation, rig.tool])
        parent = record(scheduler, task)
        assert parent["state"]["outcome"]["status"] == "completed", parent
        after = {name: effects(tmp_path, name) for name in ("read", "bash")}
        # A committed result is never run again; a safe call cut in its
        # effect runs again under the same key.
        if cut == "read":
            assert after["read"] == before["read"] * 2
        else:
            assert after["read"] == before["read"]
            assert after["bash"] == before["bash"] * 2
        assert len(after["bash"]) == (2 if cut == "bash" else 1)
        assert [m.content.value for _, m in results(session, conversation)] == [
            "actual:read",
            "actual:bash",
        ]
    finally:
        session.close(timeout=10)


def test_a_stored_version_2_tool_task_migrates_and_completes(
    session, tmp_path, monkeypatch
):
    from pipy_harness.native.durable import (
        scheduler_tool_admission,
        tasks,
        tool_rounds,
    )
    from pipy_harness.native.durable.generation_tasks import abort_tool

    rig = Rig(tmp_path, (("read", "bash"), ()))
    conversation, task = rig.admit(session)
    migrated = []
    original = tasks.migrate

    def spy(definition, row):
        migrated.append((row["kind"], row["version"], definition.version))
        return original(definition, row)

    # The round is admitted as a version 2 Harness wrote it.
    old = tasks.define_task("pi.tool", 2, lambda _: {"phase": "call"}, {}, abort_tool)
    monkeypatch.setattr(tool_rounds, "TOOL_TASK", old)
    monkeypatch.setattr(scheduler_tool_admission, "TOOL_VERSION", 2)
    monkeypatch.setattr(tasks, "migrate", spy)
    scheduler = run_idle(session, [rig.generation, rig.tool])
    assert migrated == [("pi.tool", 2, 3), ("pi.tool", 2, 3)]
    rows = tool_rows(scheduler)
    assert [(r["version"], r["state"]["status"]) for r in rows] == [
        (3, "terminal"),
        (3, "terminal"),
    ]
    assert record(scheduler, task)["state"]["outcome"]["status"] == "completed"
    assert [m.content.value for _, m in results(session, conversation)] == [
        "actual:read",
        "actual:bash",
    ]


def _fault(monkeypatch, *names):
    """Calls of ``names`` end their task without a result: a phase raises."""
    from pipy_harness.native.durable import tool_execution

    decide = tool_execution.decide_arguments

    async def broken(hooks, executor, call, *rest, **options):
        if call.tool_name in names:
            raise RuntimeError("defect")
        return await decide(hooks, executor, call, *rest, **options)

    monkeypatch.setattr(tool_execution, "decide_arguments", broken)


@pytest.mark.parametrize("sequential", [(), ("read",)])
@pytest.mark.parametrize(
    "faulted", [("read",), ("bash",), ("edit",), ("read", "bash", "edit")]
)
def test_a_round_closes_when_a_call_ends_without_a_result(
    session, tmp_path, monkeypatch, sequential, faulted
):
    """A task that faulted writes no result. The round waited for it for
    ever, and so did every reopen."""
    _fault(monkeypatch, *faulted)
    rig = Rig(tmp_path, (("read", "bash", "edit"), ()), sequential)
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    found = results(session, conversation)
    assert [m.tool_name for _, m in found] == ["read", "bash", "edit"]
    assert [m.is_error for _, m in found] == [
        name in faulted for name in ("read", "bash", "edit")
    ]
    # The generation wrote the failed calls' results; the others are the tasks'.
    for row, message in found:
        assert (row["byTaskId"] == parent["id"]) == (message.tool_name in faulted)
    assert [content for _, content in sent(rig.wire, 1)] == [
        m.content.value for _, m in found
    ]
    assert sorted(c[0] for c in rig.calls) == sorted(set(NAMES) - set(faulted))
    # The committed history of such a round is readable.
    owned = asyncio.run(
        session.aread_on_line(
            lambda: completed_values.capture(session._owner.storage, conversation)
        )
    )
    assert owned is not None


def test_an_unoffered_call_that_ends_without_a_result_stays_unavailable(
    session, tmp_path, monkeypatch
):
    from pipy_harness.native.durable import tool_execution

    async def broken(*args):
        raise RuntimeError("defect")

    monkeypatch.setattr(tool_execution._Tool, "_reject", broken)
    rig = Rig(tmp_path, (("bash", "read"), ()))
    conversation, parent = rig.run(session, AgentChange(model_tools=["read"]))
    assert parent["state"]["outcome"]["status"] == "completed", parent
    (bash, message), _ = results(session, conversation)
    assert bash["byTaskId"] == parent["id"]
    assert message.details == {"code": "tool_unavailable"}


def test_a_store_that_waits_for_a_faulted_call_goes_on_when_reopened(
    tmp_path, monkeypatch
):
    """What a pipy before the change left behind: the round's call faulted
    and its generation waits."""
    from pipy_harness.native.durable import tool_graph

    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    rig = Rig(tmp_path, (("read", "bash"), ()))
    session = Session(open_sqlite_storage(path, mode="create"))
    with monkeypatch.context() as old:
        _fault(old, "bash")
        old.setattr(tool_graph, "ended_without_result", lambda slot, rows: False)
        conversation, task = rig.admit(session)
        scheduler = run_idle(session, [rig.generation, rig.tool])
        assert record(scheduler, task)["state"]["status"] == "waiting"
        session.close(timeout=10)
    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        scheduler = run_idle(session, [rig.generation, rig.tool])
        assert record(scheduler, task)["state"]["outcome"]["status"] == "completed"
        found = results(session, conversation)
        assert [m.is_error for _, m in found] == [False, True]
    finally:
        session.close(timeout=10)
