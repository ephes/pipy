"""DE35b: the durable ``codemode`` tool's first attempt and its journal.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``CodemodeCall``: ``execute``, ``checkFingerprint``, ``onCall``,
``onIdle``, ``release``, ``launchCovered``, ``launch``, ``pump``,
``decide``): the model-only, replay-safe tool pins its start in
``pi.codemode.run`` in its first commit, records the sandbox's fingerprint
before any call is admitted, runs each tool call as a nested call keyed
``c<id>``, journals every result in ``pi.codemode.journal`` before it is
delivered, with the counts the script acknowledged, and launches a call only
once the count of the drain that made it is committed. A decided outcome is
stored once and returned on a rerun without a worker. Memory and SQLite;
SQLite reopened; SIGKILL cuts before the first admission, after a journal
commit before its delivery, after a delivery before the next count commit,
after the last result's journal commit and after the outcome. Since DE36a
a rerun replays its journal (``test_durable_codemode_replay.py``): a cut
whose script ended within the journal completes, one that must go on past
it ends with the narrowed interim, and one without journal entries keeps
the interim refusal without a worker.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import REAL_RUNTIME, real_runtime_skip_reason
from test_durable_tool_search import DONE, Host, call, entries, tool_results
from test_tool_boundaries import isolated

from pipy_harness.native.codemode.outcome import ScriptLimits
from pipy_harness.native.codemode.runtime import RUNTIME_PIN, CodemodePaths
from pipy_harness.native.durable import codemode_journal, codemode_tool
from pipy_harness.native.durable.codemode_discovery import (
    CodemodeNamespace,
    discovery_record,
)
from pipy_harness.native.durable.codemode_docs import (
    CODEMODE_MODULE_VERSION,
    JOURNAL_DOC,
    LIMIT_FIELDS,
    RUN_DOC,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_EXTENSION,
    CODEMODE_SCHEMA,
    CODEMODE_TOOL_NAME,
    IMPLEMENTATION,
    REVISION,
    CodemodeToolOptions,
    codemode_extension,
    codemode_registration,
)
from pipy_harness.native.durable.generation_tasks import TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    builtin_registrations,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

TESTS_DIR = Path(__file__).parent
needs_runtime = pytest.mark.skipif(
    real_runtime_skip_reason() is not None, reason=str(real_runtime_skip_reason())
)
ECHO_SCHEMA = {
    "type": "object",
    "properties": {"v": {"description": "A value to echo"}},
}
GITHUB = CodemodeNamespace("github", "mcp__github__", "GitHub tools", "Use them.")


def runs(root: Path) -> list[str]:
    path = Path(root) / "echo.runs"
    return path.read_text().splitlines() if path.exists() else []


class Echo:
    """Answers ``echo <v>`` and records each run's arguments."""

    def __init__(self, root: Path, name: str = "echo") -> None:
        self.root = Path(root)
        self.definition = ToolDefinition(
            name, "Echo a value back", ECHO_SCHEMA, schema_mode="foreign"
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        value = request.arguments.get("v")
        with open(self.root / "echo.runs", "a") as out:
            out.write(json.dumps(value) + "\n")
        if value == "fail":
            return ToolExecutionResult(
                request.tool_request_id,
                "echo refused",
                is_error=True,
                provider_correlation_id=request.provider_correlation_id,
            )
        return ToolExecutionResult(
            request.tool_request_id,
            f"echo {value}",
            provider_correlation_id=request.provider_correlation_id,
        )


def tool_of(port: Any) -> Any:
    name = port.definition.name
    return executable_tool(ToolRegistration(port, "fixture." + name, "1", "safe"))


def runtime_paths(root: Path) -> CodemodePaths:
    """The installed runtime under a private root: the tests isolate HOME."""
    base = Path(root) / "codemode"
    (base / "runtime").mkdir(parents=True, exist_ok=True)
    link = base / "runtime" / RUNTIME_PIN.dir_name
    if not link.exists():
        link.symlink_to(REAL_RUNTIME)
    return CodemodePaths(base)


def codemode_registry(root: Path) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    value.install(
        Extension(
            "tool:mcp__github__echo",
            tools=(tool_of(Echo(root, "mcp__github__echo")),),
        )
    )
    options = CodemodeToolOptions(namespaces=(GITHUB,), paths=runtime_paths(root))
    value.install(codemode_extension(options))
    return value


def codemode_host(session: Session, root: Path, code: str) -> Host:
    return Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}), DONE],
        codemode_registry(root),
    )


class Observed:
    """The module's seam: what the call did, in order."""

    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []
        self.lock = threading.Lock()

    def __call__(self, event: str, value: Any) -> None:
        with self.lock:
            self.events.append((event, value))

    def of(self, kind: str) -> list[Any]:
        with self.lock:
            return [value for event, value in self.events if event == kind]

    def kinds(self) -> list[str]:
        with self.lock:
            return [event for event, _ in self.events]


@pytest.fixture(name="observed")
def observed_fixture(monkeypatch: pytest.MonkeyPatch) -> Observed:
    seen = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", seen)
    return seen


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture(name="session")
def session_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


def codemode_result(session: Session, cid: int) -> Any:
    (result,) = [
        r for r in tool_results(entries(session, cid)) if r.tool_name == "codemode"
    ]
    return result


def tool_rows(session: Session) -> list[dict[str, Any]]:
    def read() -> list[dict[str, Any]]:
        page = session._owner.storage.scan_tasks(TaskQuery({"kind": TOOL_NAME}), 50)
        return [row.to_tree() for row in page.items]

    return session.read_on_line(read)


def nested_keys(session: Session) -> list[str]:
    return sorted(
        row["input"]["key"]
        for row in tool_rows(session)
        if row["input"].get("kind") == "nested"
    )


# -- the registration ---------------------------------------------------------------


def test_the_tool_is_pis_model_only_replay_safe_and_opt_in():
    """Pi ``createCodemodeTool``: ``codemode``, model-only, replay-safe, the
    open ``code`` schema; nothing installs it by default."""
    assert "codemode" not in builtin_registrations() or (
        builtin_registrations()["codemode"].implementation != IMPLEMENTATION
    )
    extension = codemode_extension()
    assert extension.name == CODEMODE_EXTENSION == "codemode"
    (tool,) = extension.tools
    assert tool.name == CODEMODE_TOOL_NAME == "codemode"
    assert tool.callers == ("model",) and tool.deferred is False
    assert [section.key for section in extension.sections] == ["codemode"]
    registration = tool.registration
    assert (registration.implementation, registration.revision) == (
        IMPLEMENTATION,
        REVISION,
    )
    assert IMPLEMENTATION == "pi.codemode.codemode"
    assert registration.replay == "safe"
    assert codemode_registration().revision == REVISION
    # Pi ``obj({code: str(...)}, {open: true})``: no additionalProperties.
    assert CODEMODE_SCHEMA == {
        "type": "object",
        "properties": {"code": {"type": "string", "description": "Raw Python source."}},
        "required": ["code"],
    }
    assert tool.definition.input_schema == CODEMODE_SCHEMA
    # The options line is part of the description.
    assert "// @options:" in tool.definition.description
    assert CODEMODE_MODULE_VERSION == 3
    assert (RUN_DOC.kind, RUN_DOC.scope, RUN_DOC.version) == (
        "pi.codemode.run",
        "task",
        1,
    )
    assert (JOURNAL_DOC.kind, JOURNAL_DOC.scope, JOURNAL_DOC.initial()) == (
        "pi.codemode.journal",
        "task",
        {"entries": []},
    )


def test_importing_the_durable_tool_imports_no_wasmtime():
    """Codemode stays opt-in: pipy runs without ``wasmtime``."""
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys\n"
            "import pipy_harness.native.durable.codemode_tool\n"
            "import pipy_harness.native.durable.codemode_journal\n"
            "assert 'wasmtime' not in sys.modules, 'wasmtime was imported'\n",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr


def test_an_invalid_options_line_is_an_error_before_anything_is_stored(
    session, tmp_path, observed
):
    """Pi ``parseCodemodeSource`` throws before the first commit; the Harness
    stores an error result with a ``tool_error`` diagnostic."""
    host = codemode_host(session, tmp_path, '// @options: {"x": 1}\ntext(1)')
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session, cid)
    assert result.is_error
    assert "@options only supports" in result.content.value
    assert observed.events == []


# -- the first attempt ----------------------------------------------------------------

SCRIPT = """\
a = tools.echo({"v": 1})
first = tools.echo.submit({"v": 2})
second = tools.mcp__github__echo.submit({"v": 3})
found = search_tools("github echo", limit=1)
text(f"{a}|{first.result()}|{second.result()}|{found[0]['name']}")
"""


@needs_runtime
def test_the_first_attempt_pins_its_start_and_journals_every_result(
    session, tmp_path, observed
):
    host = codemode_host(session, tmp_path, SCRIPT)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session, cid)
    assert not result.is_error, result.content.value
    assert result.content.value.startswith("Script completed\n")
    assert result.content.value.endswith(
        "Output:\n\necho 1|echo 2|echo 3|mcp__github__echo"
    )
    assert sorted(runs(tmp_path)) == ["1", "2", "3"]
    # Each tool call is a nested call keyed by its id; the global is not.
    assert nested_keys(session) == ["c1", "c2", "c3"]

    (start,) = observed.of("start")
    conversation = host.conversations.conversation(cid)
    assert conversation is not None
    callable_tools = conversation.agent().callable
    assert start["version"] == CODEMODE_MODULE_VERSION
    assert type(start["startedAt"]) is int and type(start["seed"]) is int
    assert 0 <= start["seed"] <= 0xFFFFFFFF
    assert start["deadline"] is None and "fingerprint" not in start
    assert start["limits"] == {
        name: getattr(ScriptLimits(), name) for name in LIMIT_FIELDS
    }
    record = discovery_record(callable_tools, (GITHUB,))
    assert start["tools"] == record["tools"]
    assert start["namespaces"] == record["namespaces"]
    assert start["globals"] == [
        {"name": name}
        for name in ("search_tools", "describe_tool", "describe_namespace")
    ] + [{"name": "api", "spread": True}]
    assert start["maxOutputTokens"] == 10_000
    assert start["store"] == {}
    (fingerprint,) = observed.of("fingerprint")
    assert fingerprint.startswith("cpython-wasi ")

    # The fingerprint is recorded before any call is launched, and every
    # call launches only once a committed count covers it.
    kinds = observed.kinds()
    assert kinds.index("fingerprint") < kinds.index("launch")
    covered = 0
    for event, value in observed.events:
        if event == "journal":
            counts = [value.get("firstIssued", 0)] + [
                e.get("issuedAfter", 0) for e in value["entries"]
            ]
            covered = max(covered, *counts)
        if event == "launch":
            assert value <= covered, (value, covered)

    # The stored journal is the exact issue trace: the results in delivery
    # order, each journaled before it was delivered, and the counts the
    # script acknowledged.
    journal = observed.of("journal")[-1]
    calls = observed.of("call")
    idles = observed.of("idle")
    delivered = observed.of("delivered")
    assert [entry["id"] for entry in journal["entries"]] == [
        seq_id for _seq, seq_id in delivered
    ]
    assert [seq for seq, _id in delivered] == [1, 2, 3, 4]
    assert journal["firstIssued"] == 1
    # The script ended after the last result: it never waited after it.
    assert "issuedAfter" not in journal["entries"][-1]
    assert [(0, journal["firstIssued"])] + [
        (k + 1, e["issuedAfter"]) for k, e in enumerate(journal["entries"][:-1])
    ] == idles
    assert idles[:2] == [(0, 1), (1, 4)]
    assert [(c.id, c.target, c.name, c.args) for c in calls] == [
        (1, "tool", "echo", {"v": 1}),
        (2, "tool", "echo", {"v": 2}),
        (3, "tool", "mcp__github__echo", {"v": 3}),
        (
            4,
            "global",
            "search_tools",
            {"query": "github echo", "limit": 1, "namespace": None},
        ),
    ]
    for entry in journal["entries"]:
        assert type(entry["at"]) is int and entry["at"] >= start["startedAt"]
        if entry["id"] == 4:
            assert entry["global"] == {
                "name": "search_tools",
                "args": {"query": "github echo", "limit": 1, "namespace": None},
                "outcome": {
                    "ok": True,
                    "value": [
                        {
                            "name": "mcp__github__echo",
                            "description": record["tools"][1]["description"],
                        }
                    ],
                },
            }
        else:
            assert "global" not in entry
    # Each result is delivered only after the commit that journaled it.
    order = [
        (event, value)
        for event, value in observed.events
        if event in ("journal", "delivered")
    ]
    seen = 0
    for event, value in order:
        if event == "journal":
            seen = len(value["entries"])
        else:
            assert value[0] <= seen
    # The outcome is stored once.
    (stored,) = observed.of("result")
    header, body = result.content.value.split("\n\n", 1)
    calls = stored["details"]["calls"]
    assert stored == {
        "output": [
            {"type": "text", "text": header + "\n"},
            {"type": "text", "text": body},
        ],
        "isError": False,
        # One row per tool call (DE37b), carried by the tool result.
        "details": {"calls": calls},
    }
    assert result.details == stored["details"]
    assert [(row["id"], row["status"]) for row in calls] == [
        (call_id, "ok") for call_id in sorted(row["id"] for row in calls)
    ]


@needs_runtime
def test_an_options_line_sets_the_deadline_and_the_output_budget(
    session, tmp_path, observed
):
    code = '// @options: {"max_output_tokens": 50, "timeout_ms": 60000}\ntext(1)'
    host = codemode_host(session, tmp_path, code)
    cid = host.create()
    host.submit(cid)
    assert not codemode_result(session, cid).is_error
    (start,) = observed.of("start")
    assert start["deadline"] == start["startedAt"] + 60_000
    assert start["maxOutputTokens"] == 50
    # A script without calls never waits: nothing is journaled.
    assert observed.of("journal") == []


@needs_runtime
def test_a_failing_call_raises_and_a_failing_script_is_a_stored_error(
    session, tmp_path, observed
):
    code = (
        "try:\n"
        '    tools.echo({"v": "fail"})\n'
        "except ToolError as error:\n"
        "    print('caught', error)\n"
        "describe_tool(1)\n"
    )
    host = codemode_host(session, tmp_path, code)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session, cid)
    assert result.is_error
    text = result.content.value
    assert text.startswith("Script failed\n")
    assert "caught echo refused" in text
    assert "describe_tool() expects a tool name" in text
    journal = observed.of("journal")[-1]
    assert journal["entries"][1]["global"] == {
        "name": "describe_tool",
        "args": {"name": 1},
        "outcome": {"ok": False, "message": "describe_tool() expects a tool name"},
    }
    (stored,) = observed.of("result")
    assert stored["isError"] is True


@needs_runtime
def test_a_reopened_session_keeps_the_result_and_runs_nothing_again(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        host = codemode_host(session, tmp_path, SEQUENTIAL)
        cid = host.create()
        host.submit(cid)
        rows = entries(session, cid)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        host = codemode_host(reopened, tmp_path, SEQUENTIAL)
        host.open()
        assert entries(reopened, cid) == rows
        assert codemode_result(reopened, cid).content.value.endswith("echo 1 echo 2")
        # The task settled: its documents retired with it.
        task = next(
            row["id"]
            for row in tool_rows(reopened)
            if row["input"].get("kind") != "nested"
        )
        assert reopened.snapshot(RUN_DOC, task_id=task) is None
        assert reopened.snapshot(JOURNAL_DOC, task_id=task) is None
    finally:
        reopened.close(timeout=10)
    assert runs(tmp_path) == ["1", "2"]


# -- process death ---------------------------------------------------------------------

SEQUENTIAL = """\
a = tools.echo({"v": 1})
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""
TIMED = '// @options: {"timeout_ms": 600000}\n' + SEQUENTIAL

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
root, cut, code = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
from test_durable_codemode_tool import codemode_host
from pipy_harness.native.durable import codemode_journal, codemode_tool
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def observe(event, value):
    if cut == "admission" and event == "fingerprint":
        die()
    if cut == "journal" and event == "journal" and value["entries"]:
        die()
    if cut == "journal2" and event == "journal" and len(value["entries"]) == 2:
        die()
    if cut == "delivered" and event == "delivered":
        die()
    if cut == "result" and event == "result":
        die()

codemode_journal._observe = observe
if os.environ.get("CODEMODE_CHILD_VERSION"):
    # A start pinned under an earlier module version.
    from pipy_harness.native.durable import codemode_docs
    version = int(os.environ["CODEMODE_CHILD_VERSION"])
    codemode_docs.CODEMODE_MODULE_VERSION = version
    codemode_journal.CODEMODE_MODULE_VERSION = version
from pipy_harness.native.durable import tool_nested
real_execute = tool_nested.DurableNestedCalls.execute

def execute(self, *args, admitted=None, **kwargs):
    # ``admitted``: after the first call's admission commit, on the phase
    # loop before its tool is driven: the key exists, nothing ran.
    if cut == "admitted" and admitted is not None:
        passed = admitted

        def admitted():
            passed()
            die()

    return real_execute(self, *args, admitted=admitted, **kwargs)

tool_nested.DurableNestedCalls.execute = execute
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = codemode_host(session, root, code)
host.submit(host.create())
raise AssertionError("the cut was not reached")
"""


def run_child(
    tmp_path: Path, cut: str, code: str, env: dict[str, str] | None = None
) -> None:
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(tmp_path), cut, code],
        timeout=120,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def codemode_task(session: Session) -> dict[str, Any]:
    (row,) = [row for row in tool_rows(session) if row["input"].get("kind") != "nested"]
    return row


def read_cut(path: Path) -> tuple[Any, Any, list[str], str]:
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        task = codemode_task(session)
        run = session.snapshot(RUN_DOC, task_id=task["id"])
        journal = session.snapshot(JOURNAL_DOC, task_id=task["id"])
        return (
            None if run is None else run.value.thaw(),
            None if journal is None else journal.value.thaw(),
            nested_keys(session),
            task["state"]["status"],
        )
    finally:
        session.close(timeout=10)


def resume(tmp_path: Path, code: str) -> tuple[Any, list[str]]:
    """Reopen the killed session and let its generation finish."""
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        host = codemode_host(session, tmp_path, code)
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed"
        cid: int = tree["conversationId"]
        return codemode_result(session, cid), nested_keys(session)
    finally:
        session.close(timeout=10)


class NoWorker:
    """A rerun must not start a worker."""

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a rerun started a worker")


@needs_runtime
@pytest.mark.parametrize("cut", ["admission", "admitted", "journal", "delivered"])
def test_a_sigkill_before_the_outcome_resumes_on_reopen(tmp_path, monkeypatch, cut):
    """``admission``: after the fingerprint's commit, before any call is
    launched. ``admitted``: after the first call's admission, before its
    tool ran or its result was journaled. ``journal``: after the first
    result's journal commit, before its delivery. ``delivered``: after its
    delivery, before the next count commit. Each rerun replays what was
    journaled, releases (DE36b), reattaches an admitted key, goes on live
    and stores the uninterrupted output; each tool ran once per key."""
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, cut, SEQUENTIAL)
    path = tmp_path / "session.sqlite"
    run, journal, keys, status = read_cut(path)
    assert read_cut(path) == (run, journal, keys, status)
    assert status == "running"
    assert "result" not in run
    assert run["start"]["fingerprint"].startswith("cpython-wasi ")
    if cut == "admission":
        assert keys == [] and runs(tmp_path) == []
        assert journal is None or journal["entries"] == []
    elif cut == "admitted":
        assert keys == ["c1"] and runs(tmp_path) == []
        assert journal["firstIssued"] == 1 and journal["entries"] == []
    else:
        assert keys == ["c1"] and runs(tmp_path) == ["1"]
        assert journal["firstIssued"] == 1
        (entry,) = journal["entries"]
        assert entry["id"] == 1 and "issuedAfter" not in entry and "global" not in entry
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    result, keys_after = resume(tmp_path, SEQUENTIAL)
    assert not result.is_error, result.content.value
    assert result.content.value.endswith("Output:\n\necho 1 echo 2")
    assert keys_after == ["c1", "c2"]
    assert runs(tmp_path) == ["1", "2"]
    (stored,) = observed.of("result")
    assert stored["isError"] is False
    if cut in ("admission", "admitted"):
        assert observed.of("launch") == [1, 2]
        assert observed.of("delivered") == [(1, 1), (2, 2)]
    else:
        assert observed.of("launch") == [2]
        assert observed.of("delivered") == [(1, 1), (2, 2)]
        # The rerun recorded the count the first attempt never committed.
        recorded = observed.of("journal")[0]
        assert recorded["entries"][0]["issuedAfter"] == 2


@needs_runtime
def test_api_answers_from_the_calls_tools_and_a_rerun_replays_it(tmp_path, monkeypatch):
    """B35: ``api()`` is a journaled host function. A script reads a tool and
    a namespace; killed after that answer's commit, the rerun hands it the
    stored text without asking the catalog again."""
    isolated(monkeypatch, tmp_path)
    code = (
        'shown = api("echo", "GitHub")\nprint(shown)\nprint(tools.mcp.github.echo(v=1))'
    )
    run_child(tmp_path, "journal", code)
    _run, journal, keys, _status = read_cut(tmp_path / "session.sqlite")
    assert keys == []
    (entry,) = journal["entries"]
    assert entry["global"]["name"] == "api"
    shown = entry["global"]["outcome"]["value"]
    assert "echo(" in shown and "mcp__github__echo(" in shown

    def refuse(*_args: Any) -> str:
        raise AssertionError("a rerun asked the catalog again")

    monkeypatch.setattr(codemode_tool, "answer_api", refuse)
    result, keys_after = resume(tmp_path, code)
    assert not result.is_error, result.content.value
    assert shown in result.content.value
    assert "echo 1" in result.content.value.split(shown, 1)[1]
    assert keys_after == ["c2"]  # api() was the script's first call


@needs_runtime
def test_a_sigkill_after_the_last_journal_commit_replays_to_the_outcome(
    tmp_path, monkeypatch
):
    """DE36a: cut after the last result's journal commit, before its
    delivery; the reopened session replays both results, runs no tool
    again, admits no key and stores the uninterrupted output."""
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "journal2", SEQUENTIAL)
    run, journal, keys, status = read_cut(tmp_path / "session.sqlite")
    assert status == "running" and "result" not in run
    assert [entry["id"] for entry in journal["entries"]] == [1, 2]
    assert keys == ["c1", "c2"] and runs(tmp_path) == ["1", "2"]
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    result, keys_after = resume(tmp_path, SEQUENTIAL)
    assert not result.is_error, result.content.value
    assert result.content.value.endswith("Output:\n\necho 1 echo 2")
    assert keys_after == ["c1", "c2"]
    assert runs(tmp_path) == ["1", "2"]
    assert observed.of("launch") == [] and observed.of("journal") == []
    assert observed.of("delivered") == [(1, 1), (2, 2)]
    assert len(observed.of("result")) == 1


@needs_runtime
def test_a_sigkill_after_the_outcome_returns_it_without_a_worker(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "result", SEQUENTIAL)
    run, journal, keys, status = read_cut(tmp_path / "session.sqlite")
    assert status == "running"
    stored = run["result"]
    assert stored["isError"] is False
    assert stored["output"][0]["text"].endswith("Output:\n")
    assert stored["output"][1]["text"] == "echo 1 echo 2"
    assert [entry["id"] for entry in journal["entries"]] == [1, 2]
    assert keys == ["c1", "c2"]
    monkeypatch.setattr(codemode_journal, "start_script", NoWorker())
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    result, _keys = resume(tmp_path, SEQUENTIAL)
    assert not result.is_error
    assert result.content.value == "\n".join(b["text"] for b in stored["output"])
    assert observed.of("result") == []
    assert runs(tmp_path) == ["1", "2"]


@needs_runtime
@pytest.mark.parametrize("refusal", ["version", "version-1", "deadline"])
def test_a_rerun_refuses_another_module_version_and_a_passed_deadline(
    tmp_path, monkeypatch, refusal
):
    """``version-1``: a start pinned before DE37b's result mapping (DE37
    decision 5)."""
    isolated(monkeypatch, tmp_path)
    old = {"CODEMODE_CHILD_VERSION": "1"} if refusal == "version-1" else None
    run_child(tmp_path, "admission", TIMED, old)
    run, _journal, _keys, _status = read_cut(tmp_path / "session.sqlite")
    monkeypatch.setattr(codemode_journal, "start_script", NoWorker())
    if refusal == "version-1":
        assert run["start"]["version"] == 1
        expected = (
            "The script cannot resume: it started under code mode version 1, this is 3."
        )
    elif refusal == "version":
        monkeypatch.setattr(codemode_journal, "CODEMODE_MODULE_VERSION", 4)
        expected = (
            "The script cannot resume: it started under code mode version 3, this is 4."
        )
    else:
        deadline = run["start"]["deadline"]
        monkeypatch.setattr(codemode_journal, "_now", lambda: deadline)
        expected = "Script timed out: its deadline passed while it was not running."
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    result, keys = resume(tmp_path, TIMED)
    assert result.is_error
    if refusal == "deadline":
        # Pi 1.12 ``timedOut``: the script's own failure, in its layout.
        assert expected in result.content.value
        assert "No tool calls were made." in result.content.value
    else:
        assert result.content.value == expected
    assert keys == []
    (stored,) = observed.of("result")
    # Its outcome has its rows too: no call was made (DE37b).
    assert stored["details"] == {"calls": []}


@needs_runtime
def test_arguments_that_are_not_durable_json_fail_only_the_scripts_call(
    session, tmp_path, observed
):
    """A refused nested call and a global whose arguments cannot be
    journaled raise in the script; the call goes on (review round 1)."""
    code = (
        "try:\n"
        '    tools.echo({"v": 2**53 + 1})\n'
        "except ToolError as error:\n"
        "    print('tool refused')\n"
        "try:\n"
        "    describe_tool(2**53 + 1)\n"
        "except ValueError as error:\n"
        "    print('global refused', 'durable JSON' in str(error))\n"
        'text(tools.echo({"v": 1}))\n'
    )
    host = codemode_host(session, tmp_path, code)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session, cid)
    assert not result.is_error, result.content.value
    assert "tool refused" in result.content.value
    assert "global refused True" in result.content.value
    assert result.content.value.splitlines()[4] == "echo 1"
    # The refused call admitted nothing.
    assert nested_keys(session) == ["c3"]
    assert runs(tmp_path) == ["1"]
    entries_ = observed.of("journal")[-1]["entries"]
    assert [e["id"] for e in entries_] == [1, 2, 3]
    assert entries_[1]["global"]["name"] == "describe_tool"
    assert "args" not in entries_[1]["global"]
    assert entries_[1]["global"]["outcome"]["ok"] is False
