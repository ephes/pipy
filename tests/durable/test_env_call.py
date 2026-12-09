"""DE32b2: the environment of a call (Pi v1.5.0).

Pi: ``harness/harness.ts`` (``buildEnv``: the builder gets an ``EnvTarget``
with the conversation's current agent ``cwd``), ``harness/tool.ts`` (the
environment is built for each execution, so a rerun after recovery gets the
conversation's environment at that time; a throw from building it ends the
call like a throw from ``execute``), ``harness/generation.ts`` (the prompt
input's ``env``; a builder that throws is reported as the host callback
``env`` and the sections render without one) and ``tools/env.ts``
(``requireEnv``). Tests: ``harness-tools`` "builds the environment per call
from the conversation's cwd…" and "answers a throwing environment with a
tool_error result and reports it once while preparing",
``harness-tools-recovery`` "reruns a safe tool with the environment of the
conversation's cwd at rerun, and not once it is deselected",
``harness-reports`` "…tell them from a failing environment builder".
"""

from __future__ import annotations

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from generation_support import admit, definition, seed
from report_routes import (
    SINKS,
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_conversation_handles import history
from test_tool_boundaries import MultiRound, isolated

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.call_env import (
    NO_ENV,
    prompt_env,
    require_env,
    tool_env,
)
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_tasks import TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.prompt import PromptInput, PromptSection
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.reports import Report, ReportFrom
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

FAILED_TEXT = "<harness>\nTool failed (invocation_exception).\n</harness>"


class Probe:
    """A model tool that reads ``note.txt`` through its call's environment.

    ``plan`` runs on the tool's thread before the read (it may block)."""

    definition = ToolDefinition(
        "probe", "probe", {"type": "object", "properties": {"x": {"type": "integer"}}}
    )

    def __init__(self, plan=None):
        self.plan = plan
        self.seen: list[object] = []

    def invoke(self, request, context):
        env = context.env
        self.seen.append(None if env is None else env.cwd)
        if self.plan is not None:
            self.plan(context, len(self.seen))
        text = get_or_throw(require_env(context).read_text_file("note.txt"))
        return ToolExecutionResult(
            request.tool_request_id,
            text,
            provider_correlation_id=request.provider_correlation_id,
        )


class Rig:
    """A generation reading the agent of a registry that offers ``probe``,
    a tool task running it, and directories ``one`` and ``two`` with a
    ``note.txt`` each."""

    def __init__(self, root: Path, rounds, probe, *, replay="unsafe", sections=()):
        self.root = root
        for name in ("one", "two"):
            (root / name).mkdir(exist_ok=True)
            (root / name / "note.txt").write_text("note " + name)
        self.probe = probe
        self.registry: Registry[DurableTool] = Registry()
        self.registry.install(
            Extension(
                "coding", tools=(DurableTool(Probe.definition),), sections=sections
            )
        )
        self.reports: list[Report] = []
        SINKS.append(self.reports.append)
        self.source = AgentSource(self.registry)
        self.wire = MultiRound(rounds)
        self.generation = definition(root, self.wire, agent=self.source)
        self.tool = define_tool_task(
            {"probe": ToolRegistration(probe, "fixture.probe", "1", replay)},
            workspace_root=root,
        )
        self.seed = snapshot_provider_request(
            replace(
                seed(root).request,
                system_prompt="",
                available_tools=(Probe.definition,),
            )
        )

    def dir(self, name: str) -> str:
        return str(self.root / name)

    def admit(self, session, cwd="one"):
        conversation, _, task = admit(session, self.generation, self.seed)
        change = AgentChange(cwd=self.dir(cwd), model_tools=["probe"])
        session.commit(lambda tx: configure(tx, conversation, change))
        return conversation, task

    def run(self, session):
        return drain(session, [self.generation, self.tool], self.source)


def drain(session, definitions, source):
    """Open a scheduler and wait until its main drain finds nothing to run."""
    scheduler = TaskScheduler(session, definitions, agent=source)
    idle = threading.Event()
    original = scheduler._reserve

    async def reserve(owner=None):
        result = await original(owner)
        if owner is None and result is None and not scheduler.wake()["active"]:
            idle.set()
        return result

    scheduler._reserve = reserve
    scheduler.open()
    scheduler.resume()
    assert idle.wait(20), (scheduler.inspect(), session.failure)
    return scheduler


def local(target):
    return LocalExecutionEnv(cwd=target.cwd or "/")


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


class Store:
    """A Session over Memory or SQLite that can be closed and reopened."""

    def __init__(self, root: Path, backend: str) -> None:
        self.backend = backend
        self.path = root / "session.sqlite"
        self.storage: Any = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.session = Session(self.storage, on_report=route)

    def reopen(self) -> Session:
        self.session.close(timeout=10)
        if self.backend == "sqlite":
            storage: Any = open_sqlite_storage(str(self.path), mode="open")
        else:
            storage = MemoryStorage()
            with self.storage._lock:
                storage._state = self.storage._state
        self.storage, self.session = storage, Session(storage, on_report=route)
        return self.session


@pytest.fixture(name="store")
def store_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    store = Store(tmp_path, backend)
    yield store
    store.session.close(timeout=10)


def tool_rows(session):
    storage = session._owner.storage
    query = TaskQuery({"kind": TOOL_NAME})
    return session.read_on_line(
        lambda: [r.to_tree() for r in storage.scan_tasks(query, 100).items]
    )


def results(session, conversation):
    entries, _ = history(session, session._owner.storage, conversation)
    return [
        decode_canonical(e["model"][0])
        for e in entries
        if e["kind"] == "pi.tool-result"
    ]


def last_kind(session, conversation):
    entries, _ = history(session, session._owner.storage, conversation)
    return entries[-1]["kind"]


# -- the environment of each call ------------------------------------------------


@pytest.mark.parametrize("flavor", ["sync", "async"])
def test_each_call_builds_the_environment_of_the_conversations_cwd(
    store, tmp_path, flavor
):
    """Pi "builds the environment per call from the conversation's cwd": the
    first call moves the conversation to ``two``; the next call's
    environment is built when it executes, from the ``cwd`` then. The
    builder may be async."""
    session = store.session
    targets: list[tuple[int, str | None, bool]] = []

    def record(target):
        targets.append((target.conversation_id, target.cwd, target.read is session))
        return local(target)

    async def arecord(target):
        return record(target)

    Conversations(session, env=record if flavor == "sync" else arecord)

    def move(context, attempt):
        if attempt == 1:
            change = AgentChange(cwd=rig.dir("two"))
            session.commit(lambda tx: configure(tx, conversation, change))

    probe = Probe(move)
    rig = Rig(tmp_path, (("probe",), ("probe",), ()), probe)
    conversation, _ = rig.admit(session)
    rig.run(session)
    assert probe.seen == [rig.dir("one"), rig.dir("two")]
    assert [r.content.value for r in results(session, conversation)] == [
        "note one",
        "note two",
    ]
    assert (conversation, rig.dir("one"), True) in targets
    assert (conversation, rig.dir("two"), True) in targets
    assert last_kind(session, conversation) == "pi.assistant"


@pytest.mark.parametrize("installed", [False, True])
def test_without_a_builder_a_call_has_no_environment(store, tmp_path, installed):
    """Defaults unchanged: without ``Conversations(env=...)`` (or without
    ``Conversations`` at all) ``context.env`` is ``None``; ``require_env``
    raises, which fails the call like any throw, and the run continues."""
    session = store.session
    if installed:
        Conversations(session)
    errors: list[str] = []

    def check(context, _attempt):
        try:
            require_env(context)
        except RuntimeError as error:
            errors.append(str(error))
            raise

    probe = Probe(check)
    rig = Rig(tmp_path, (("probe",), ()), probe)
    conversation, _ = rig.admit(session)
    rig.run(session)
    assert probe.seen == [None]
    assert errors == ["No execution environment is configured"]
    (result,) = results(session, conversation)
    assert result.is_error and result.content.value == FAILED_TEXT
    assert last_kind(session, conversation) == "pi.assistant"


def test_a_raising_builder_fails_the_call_and_is_reported_per_preparation(
    store, tmp_path
):
    """Pi "answers a throwing environment with a tool_error result and
    reports it once while preparing": the call ends ``failed`` with the
    fixed invocation cause without running the tool; each of the two
    preparations reports the builder's error once as the host callback
    ``env`` and renders its sections without an environment."""
    session = store.session
    built = []

    def broken(target):
        built.append(target.cwd)
        raise RuntimeError("no sandbox")

    Conversations(session, env=broken)
    seen_env: list[object] = []

    async def render(prompt: PromptInput) -> str:
        seen_env.append(prompt.env)
        return "section"

    probe = Probe()
    rig = Rig(
        tmp_path,
        (("probe",), ()),
        probe,
        sections=(PromptSection("sandbox", render),),
    )
    conversation, _ = rig.admit(session)
    rig.run(session)
    assert probe.seen == []
    (result,) = results(session, conversation)
    assert result.is_error and result.content.value == FAILED_TEXT
    (row,) = tool_rows(session)
    assert row["state"]["outcome"]["status"] == "failed"
    assert seen_env == [None, None]
    # Two preparations and one call built (and failed) it.
    assert built == [rig.dir("one")] * 3
    # DE39b: Pi's tagged host_error with the generation task; the error is
    # the builder's own.
    assert len(rig.reports) == 2
    for report in rig.reports:
        assert (report.kind, report.callback, report.extension) == (
            "host_error",
            "env",
            None,
        )
        assert report.task is not None and report.task.kind == "pi.generation"
        assert report.task.conversation_id == conversation
        assert type(report.error) is RuntimeError
        assert str(report.error) == "no sandbox"
    assert last_kind(session, conversation) == "pi.assistant"


def test_sections_render_with_the_prompt_input(store, tmp_path):
    """Pi ``PromptInput``: a section renders with the conversation, the
    resolved agent, the environment built for this preparation, the
    sections already shown and the Session for committed reads."""
    session = store.session
    Conversations(session, env=local)
    inputs: list[tuple[object, ...]] = []

    async def render(prompt: PromptInput) -> str:
        env = prompt.env
        assert env is not None
        inputs.append(
            (
                prompt.conversation_id,
                env.cwd,
                [tool.name for tool in prompt.agent.tools],
                dict(prompt.shown),
                prompt.read is session,
            )
        )
        return "cwd " + env.cwd

    rig = Rig(
        tmp_path, ((),), Probe(), sections=(PromptSection("place", render, tag=False),)
    )
    conversation, _ = rig.admit(session)
    rig.run(session)
    assert inputs == [
        (conversation, rig.dir("one"), ["probe"], {}, True),
    ]
    assert rig.reports == []


# -- recovery ----------------------------------------------------------------------


@pytest.mark.parametrize("change", ["cwd", "deselect"])
def test_a_safe_rerun_builds_the_environment_of_the_cwd_at_rerun(
    store, tmp_path, change
):
    """Pi "reruns a safe tool with the environment of the conversation's cwd
    at rerun, and not once it is deselected": the first attempt is cut by
    the Session's close after the conversation moved to ``two``; after a
    reopen the rerun reads through the environment of ``two``. A tool the
    agent no longer offers is not rerun: the call ends interrupted."""
    started = threading.Event()

    def hold(context, attempt):
        if attempt == 1:
            started.set()
            assert context.cancel_event.wait(10)
            raise RuntimeError("cut")

    probe = Probe(hold)
    rig = Rig(tmp_path, (("probe",), ()), probe, replay="safe")
    session = store.session
    Conversations(session, env=local)
    conversation, _ = rig.admit(session)
    scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
    scheduler.open()
    scheduler.resume()
    assert started.wait(10)
    update = (
        AgentChange(cwd=rig.dir("two"))
        if change == "cwd"
        else AgentChange(extensions=[])
    )
    session.commit(lambda tx: configure(tx, conversation, update))
    session = store.reopen()
    Conversations(session, env=local)
    rig.run(session)
    (row,) = tool_rows(session)
    assert row["state"]["status"] == "terminal"
    (result,) = results(session, conversation)
    if change == "cwd":
        assert probe.seen == [rig.dir("one"), rig.dir("two")]
        assert not result.is_error and result.content.value == "note two"
    else:
        assert probe.seen == [rig.dir("one")]
        assert result.is_error and "interrupted" in result.content.value
    assert last_kind(session, conversation) == "pi.assistant"


PROGRAM = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from test_env_call import Probe, Rig, local
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.call_env import require_env
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, replay = Path(sys.argv[1]), sys.argv[3]
session = Session(open_sqlite_storage(str(path), mode="create"))
Conversations(session, env=local)


def cut(context, attempt):
    env = require_env(context)
    reader = get_or_throw(env.open_binary_reader("note.txt"))
    head = get_or_throw(reader.read(0, 4))
    with open(path.parent / "attempts.log", "a") as log:
        log.write(env.cwd + ":" + head.decode() + "\n")
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain in the read until the kernel delivers the signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")


rig = Rig(path.parent, (("probe",), ()), Probe(cut), replay=replay)
conversation, _ = rig.admit(session)
scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def killed(tmp_path, replay):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(path), os.path.dirname(__file__), replay],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return path


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = tool_rows(session)
        return row["id"], row["state"]["status"], row["conversationId"]
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_process_death_while_a_tool_reads_through_its_environment(
    tmp_path, monkeypatch, replay
):
    """A SIGKILL while the call reads ``note.txt`` through its environment.
    Two reopens read the same running call. The conversation then moves to
    ``two``: a replay-safe rerun builds the environment of ``two`` and
    reads there; an unsafe call ends interrupted without a second run."""
    isolated(monkeypatch, tmp_path)
    path = killed(tmp_path, replay)
    first = read_cut(path)
    assert read_cut(path) == first
    _task, status, conversation = first
    assert status == "running"
    log = tmp_path / "attempts.log"
    one = str(tmp_path / "one")
    assert log.read_text() == one + ":note\n"
    probe = Probe()
    rig = Rig(tmp_path, ((),), probe, replay=replay)
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        Conversations(session, env=local)
        change = AgentChange(cwd=rig.dir("two"))
        session.commit(lambda tx: configure(tx, conversation, change))
        rig.run(session)
        (row,) = tool_rows(session)
        assert row["state"]["status"] == "terminal"
        (result,) = results(session, conversation)
        if replay == "safe":
            assert probe.seen == [rig.dir("two")]
            assert not result.is_error and result.content.value == "note two"
            assert row["state"]["outcome"]["status"] == "completed"
        else:
            assert probe.seen == []
            assert result.is_error and "interrupted" in result.content.value
        assert last_kind(session, conversation) == "pi.assistant"
    finally:
        session.close(timeout=10)
    assert log.read_text() == one + ":note\n"


# -- what counts as a builder failure ------------------------------------------------


class _FakeSession:
    """Only what ``call_env`` reads: the cache's builder and the snapshot."""

    def __init__(self, build, failing):
        self._cache = SimpleNamespace(env=build)
        self.failing = failing

    async def asnapshot(self, doc, *, conversation_id):
        if self.failing:
            raise RuntimeError("read failed")
        return None


def _runtime(build, failing=False, reports=None):
    session = _FakeSession(build, failing)
    sink = reports if reports is not None else []
    return SimpleNamespace(
        _scheduler=SimpleNamespace(_session=session),
        conversation_id=7,
        signal=SimpleNamespace(cancelled=False),
        report=lambda error, from_=None: sink.append((error, from_)),
    )


@pytest.mark.parametrize("path", ["tool", "prompt"])
def test_a_failing_cwd_read_propagates_and_is_no_builder_failure(path):
    """Only the builder's own raise fails the call or is reported: the
    committed read of the agent ``cwd`` comes first, and its failure
    propagates without calling the builder or reporting anything."""
    calls: list[object] = []
    reports: list[object] = []

    def build(target):
        calls.append(target)
        raise AssertionError("not reached")

    runtime = _runtime(build, failing=True, reports=reports)
    with pytest.raises(RuntimeError, match="read failed"):
        if path == "tool":
            asyncio.run(tool_env(runtime))
        else:
            asyncio.run(prompt_env(runtime))
    assert calls == [] and reports == []


def test_the_builders_own_raise_is_the_failure():
    """The same raise from the builder: ``NO_ENV`` for a call, one report
    from the host callback ``env`` and ``None`` for a preparation; the
    target has no ``cwd`` without an agent document."""
    reports: list[tuple[BaseException, ReportFrom | None]] = []
    targets: list[object] = []

    def build(target):
        targets.append((target.conversation_id, target.cwd))
        raise ValueError("no sandbox")

    assert asyncio.run(tool_env(_runtime(build))) is NO_ENV
    assert asyncio.run(prompt_env(_runtime(build, reports=reports))) is None
    assert targets == [(7, None), (7, None)]
    ((error, from_),) = reports
    assert from_ == ReportFrom("host", callback="env")
    assert type(error) is ValueError and str(error) == "no sandbox"
