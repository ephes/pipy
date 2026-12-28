"""DE33c: Pi durable's ``read`` as a durable tool on the call's environment.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/tools/read.ts``: the tool takes
the call's environment (``requireEnv``), returns the text or the image
block as output and structured output (U53), reports truncation and
continuation as diagnostics, and asks the conversation's model whether it
takes images (``imageModel``: ``api.agent(context).model`` resolved by
``api.models``). Here the tool runs as a registry tool of an agent whose
conversation has an environment (``Conversations(env=...)``, DE32b2) over
Memory and SQLite: the stored result keeps its text, diagnostics and
details across a reopen, a thrown error is an error result with a
``tool_error`` diagnostic, the image note follows the agent's model, and a
SIGKILL while the tool reads through the environment leaves an
``unsafe`` call that settles interrupted without a second read.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import generation_support
import pytest
from coding_images_support import png
from generation_support import admit, definition, seed
from test_tool_adapters import completed, drain, tool_results
from test_tool_boundaries import isolated
from tool_support import CountedWire, database

from pipy_harness.native.agent.content import ImageContent, TextContent
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.coding_tools.image_processor import to_base64
from pipy_harness.native.durable.coding_tools.read import create_read_tool
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

SPEC = generation_support.SPEC
VISION = replace(SPEC, input=("text", "image"))
LINES = "\n".join(f"Line {i + 1}" for i in range(2500))


class ArgsWire(CountedWire):
    """The fixture provider, calling each tool with ``arguments``."""

    def __init__(self, root, names, arguments):
        super().__init__(root, names)
        self.arguments = arguments

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        for call in response.body["choices"][0]["message"].get("tool_calls", ()):
            call["function"]["arguments"] = json.dumps(self.arguments)
        return response


class Models:
    """Pi ``api.models`` with one model: the fixture generation's."""

    def __init__(self, spec):
        self.spec = spec
        self.asked: list[tuple[str, str]] = []

    def find(self, provider_name, model_id):
        self.asked.append((provider_name, model_id))
        if (provider_name, model_id) == (self.spec.provider_name, self.spec.model_id):
            return self.spec
        return None


def tool(port, replay="unsafe"):
    return executable_tool(ToolRegistration(port, "pi.coding.read", "1", replay))


def declared(tools):
    return tuple(
        ToolDefinition(
            t.definition.name,
            t.definition.description,
            t.definition.input_schema,
            schema_mode=t.definition.schema_mode,
        )
        for t in tools
    )


def setup(root, tools, arguments, calls=("read",)):
    database(root)
    registry = Registry()
    registry.install(Extension("coding-tools", tools=tuple(tools)))
    source = AgentSource(registry)
    task = define_tool_task({}, workspace_root=root)
    generation = definition(root, ArgsWire(root, calls, arguments), agent=source)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared(tools))
    )
    return generation, task, snapshot, source


def local(target):
    return LocalExecutionEnv(cwd=target.cwd or "/")


def run(session, root, tools, arguments, *, model=None, calls=("read",)):
    """One conversation whose agent works in ``root/work`` (and uses
    ``model`` when given): the model calls ``read`` once, then answers."""
    Conversations(session, env=local)
    generation, task, snapshot, source = setup(root, tools, arguments, calls)
    conversation, _, _ = admit(session, generation, snapshot)
    change = AgentChange(cwd=str(root / "work"), model=model)
    session.commit(lambda tx: configure(tx, conversation, change))
    scheduler = drain(session, [generation, task], source)
    return conversation, [r.to_tree() for r in scheduler.inspect()]


def work(root, name, content):
    folder = root / "work"
    folder.mkdir(exist_ok=True)
    (folder / name).write_bytes(
        content if isinstance(content, bytes) else content.encode()
    )


def provider_bodies(root):
    with closing(sqlite3.connect(Path(root) / "effects.sqlite")) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT body FROM providers")]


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


TRUNCATED = (
    "<harness>\n[info (truncated)] Showing lines 1-2000 of 2500. "
    "Use offset=2001 to continue.\n</harness>"
)


def test_a_text_read_settles_with_its_text_diagnostic_and_details(session, tmp_path):
    work(tmp_path, "large.txt", LINES)
    conversation, rows = run(
        session, tmp_path, [tool(create_read_tool())], {"path": "large.txt"}
    )
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert not result.is_error
    shown = "\n".join(f"Line {i + 1}" for i in range(2000))
    assert result.content.value == shown + "\n" + TRUNCATED
    assert result.details["truncation"]["outputLines"] == 2000
    assert "content" not in result.details["truncation"]
    # The next request carries the text and the rendered diagnostic.
    later = json.dumps(provider_bodies(tmp_path)[-1])
    assert json.dumps(TRUNCATED)[1:-1] in later


def test_a_limited_read_reports_the_continuation(session, tmp_path):
    work(tmp_path, "short.txt", "one\ntwo\nthree")
    conversation, rows = run(
        session,
        tmp_path,
        [tool(create_read_tool())],
        {"path": "short.txt", "offset": 2, "limit": 1},
    )
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.content.value == (
        "two\n<harness>\n[info] 1 more lines in file. Use offset=3 to continue."
        "\n</harness>"
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            {"path": "short.txt", "offset": 9},
            "Offset 9 is beyond end of file (1 lines total)",
        ),
        (
            {"path": "short.txt", "offset": 2.5e20},
            "Offset 250000000000000000000 is beyond end of file (1 lines total)",
        ),
    ],
    ids=["offset", "huge-offset"],
)
def test_a_thrown_read_error_settles_as_an_error_result(
    session, tmp_path, arguments, message
):
    work(tmp_path, "short.txt", "x")
    conversation, rows = run(session, tmp_path, [tool(create_read_tool())], arguments)
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    assert (
        result.content.value == f"<harness>\n[error (tool_error)] {message}\n</harness>"
    )
    (row,) = [r for r in rows if r["kind"] == "pi.tool"]
    assert row["state"]["outcome"]["status"] == "completed"


def test_without_an_environment_the_read_is_an_error_result(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    session = Session(MemoryStorage())
    try:
        generation, task, snapshot, source = setup(
            tmp_path, [tool(create_read_tool())], {"path": "x"}
        )
        conversation, _, _ = admit(session, generation, snapshot)
        scheduler = drain(session, [generation, task], source)
        assert completed([r.to_tree() for r in scheduler.inspect()])
        (result,) = tool_results(session, conversation)
        assert result.is_error
        assert result.content.value == (
            "<harness>\n[error (tool_error)] No execution environment is "
            "configured\n</harness>"
        )
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(
    ("spec", "agent_model", "details"),
    [
        (
            SPEC,
            ModelRef("openai", "gpt-test"),
            {"imageUnsupportedByModel": "gpt-test"},
        ),
        (VISION, ModelRef("openai", "gpt-test"), NO_TOOL_DETAILS),
        (SPEC, None, NO_TOOL_DETAILS),
    ],
    ids=["text-only", "vision", "no-agent-model"],
)
def test_the_image_details_follow_the_agents_model(
    session, tmp_path, monkeypatch, spec, agent_model, details
):
    """Pi ``imageModel``: the conversation's agent model, resolved through
    ``api.models``; an agent without a model takes images within the
    defaults."""
    monkeypatch.setattr(generation_support, "SPEC", spec)
    image = png(8, 6)
    work(tmp_path, "a.png", image)
    models = Models(spec)
    conversation, rows = run(
        session,
        tmp_path,
        [tool(create_read_tool(models=models))],
        {"path": "a.png"},
        model=agent_model,
    )
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    text = "<harness>\n[info (image)] Read image file a.png [image/png].\n</harness>"
    assert result.details == details
    assert result.blocks == (
        ImageContent(to_base64(image), "image/png"),
        TextContent(text),
    )
    assert models.asked == ([] if agent_model is None else [("openai", "gpt-test")])
    later = json.dumps(provider_bodies(tmp_path)[-1])
    assert (to_base64(image) in later) is ("image" in spec.input)


def test_without_an_agent_source_the_image_takes_the_defaults(session, tmp_path):
    """A scheduler without an agent source gives the call no agent
    (``api.agent()`` raises): even with a stored agent model the lookup is
    not asked and the image is read within the defaults (DE33 decision 30,
    DE34d)."""
    image = png(8, 6)
    work(tmp_path, "a.png", image)
    models = Models(SPEC)
    database(tmp_path)
    Conversations(session, env=local)
    port = create_read_tool(models=models)
    registration = ToolRegistration(port, "pi.coding.read", "1", "unsafe")
    task = define_tool_task({"read": registration}, workspace_root=tmp_path)
    wire = ArgsWire(tmp_path, ("read",), {"path": "a.png"})
    generation = definition(tmp_path, wire)
    snapshot = snapshot_provider_request(
        replace(seed(tmp_path).request, available_tools=declared([tool(port)]))
    )
    conversation, _, _ = admit(session, generation, snapshot)
    change = AgentChange(
        cwd=str(tmp_path / "work"), model=ModelRef("openai", "gpt-test")
    )
    session.commit(lambda tx: configure(tx, conversation, change))
    scheduler = drain(session, [generation, task], None)
    assert completed([r.to_tree() for r in scheduler.inspect()])
    (result,) = tool_results(session, conversation)
    text = "<harness>\n[info (image)] Read image file a.png [image/png].\n</harness>"
    assert result.blocks == (
        ImageContent(to_base64(image), "image/png"),
        TextContent(text),
    )
    assert models.asked == []


class Caller:
    """Calls ``read`` as a nested call and records the structured value."""

    definition = ToolDefinition(
        "caller",
        "caller",
        {"type": "object", "properties": {"path": {"type": "string"}}},
    )

    def __init__(self, root):
        self.root = Path(root)

    def invoke(self, request, context):
        result = context.nested_tools.execute(
            "read", {"path": "short.txt", "offset": 2}
        )
        (self.root / "nested.json").write_text(
            json.dumps(
                {"is_error": result.is_error, "structured": result.structured_content}
            )
        )
        return ToolExecutionResult(
            request.tool_request_id,
            "called",
            provider_correlation_id=request.provider_correlation_id,
        )


def test_a_nested_call_gets_the_text_as_structured_output(session, tmp_path):
    """U53: the structured value is the text, within ``read``'s declared
    schema (a value outside it would be ``invalid_structured_output``)."""
    work(tmp_path, "short.txt", "one\ntwo\nthree")
    tools = [
        tool(create_read_tool()),
        executable_tool(
            ToolRegistration(Caller(tmp_path), "fixture.caller", "1", "unsafe")
        ),
    ]
    conversation, rows = run(
        session, tmp_path, tools, {"path": "short.txt"}, calls=("caller",)
    )
    assert completed(rows)
    assert json.loads((tmp_path / "nested.json").read_text()) == {
        "is_error": False,
        "structured": "two\nthree",
    }


def test_the_read_result_is_projected_again_after_a_reopen(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    work(tmp_path, "large.txt", LINES)
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        conversation, rows = run(
            session, tmp_path, [tool(create_read_tool())], {"path": "large.txt"}
        )
        assert completed(rows)
        before = tool_results(session, conversation)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert tool_results(reopened, conversation) == before
    finally:
        reopened.close(timeout=10)
    assert before[0].content.value.endswith(TRUNCATED)


# -- a SIGKILL while the tool reads through the environment ------------------------

PROGRAM = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from test_coding_tools_read_receipt import admit_only, local
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

root = Path(sys.argv[1])


class Dying(LocalExecutionEnv):
    def open_binary_reader(self, path, **options):
        opened = super().open_binary_reader(path, **options)
        reader = opened.value
        read = reader.read

        def cut(offset, length, **more):
            found = read(offset, length, **more)
            with open(root / "reads.log", "a") as log:
                log.write(f"{offset}:{len(found.value)}\n")
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain in the read until the kernel delivers the signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")

        reader.read = cut
        return opened


session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
Conversations(session, env=lambda target: Dying(cwd=target.cwd))
generation, task, source = admit_only(session, root)
scheduler = TaskScheduler(session, [generation, task], agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""


def admit_only(session, root):
    """The SIGKILL program's conversation: ``read`` of ``work/a.txt``."""
    generation, task, snapshot, source = setup(
        root, [tool(create_read_tool())], {"path": "a.txt"}
    )
    conversation, _, _ = admit(session, generation, snapshot)
    change = AgentChange(cwd=str(root / "work"))
    session.commit(lambda tx: configure(tx, conversation, change))
    return generation, task, source


def read_rows(path):
    from test_env_call import tool_rows

    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = tool_rows(session)
        return row["state"]["status"], row["conversationId"]
    finally:
        session.close(timeout=10)


def test_a_sigkill_while_reading_settles_the_unsafe_call_interrupted(
    tmp_path, monkeypatch
):
    """The tool's first read through the environment kills the process.
    Two reopens see the same running call; the resumed run settles it
    ``interrupted`` without reading again, and the run continues."""
    isolated(monkeypatch, tmp_path)
    work(tmp_path, "a.txt", "alpha\n")
    child = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(tmp_path), os.path.dirname(__file__)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL
    path = tmp_path / "session.sqlite"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    first = read_rows(path)
    assert read_rows(path) == first
    status, conversation = first
    assert status == "running"
    log = tmp_path / "reads.log"
    assert log.read_text() == "0:6\n"
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        Conversations(session, env=local)
        generation, task, _, source = setup(
            tmp_path, [tool(create_read_tool())], {"path": "a.txt"}
        )
        scheduler = drain(session, [generation, task], source)
        assert completed([r.to_tree() for r in scheduler.inspect()])
        (result,) = tool_results(session, conversation)
        assert result.is_error and "interrupted" in result.content.value
    finally:
        session.close(timeout=10)
    assert log.read_text() == "0:6\n"
