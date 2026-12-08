"""DE34c: durable codemode discovery values (Pi durable 1.5.0, pin
``f9a26365``: ``codemode/describe.ts`` and the discovery part of
``codemode/codemode.ts``).

Pure values first: Pi ``codemode-describe.test.ts``'s section cases, the
discovery case of ``codemode.test.ts`` ("finds tools with searchTools(),
describeTool(), and describeNamespace(), and lists them in ALL_TOOLS"), the
deferred tool in ``ALL_TOOLS`` and the hidden tools of
``codemode-models.test.ts``, in pipy's Python spelling (decision 15 of the
DE34 spec).

Then the record across a cut: a fixture task stands in for DE35's codemode
tool. Its phase resolves the conversation's agent, builds the start record
from ``agent.callable`` and stores it in its task document in its first
commit. The process dies right after that commit (SIGKILL on SQLite; on
Memory the state as of that commit), the registry changes (a tool removed,
one added, one redeclared, a namespace changed), and the rerun answers from
the stored record. A cut before the commit records the changed registry.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.codemode.declarations import (
    render_tool_sample,
    to_codemode_identifier,
)
from pipy_harness.native.durable.agent import AGENT_DOC, resolve_agent
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.codemode_discovery import (
    CODEMODE_INTERNAL_PREFIX,
    DEFAULT_CODEMODE_INLINE_BUDGET,
    CodemodeNamespace,
    DiscoveryError,
    all_tools,
    codemode_section,
    declaration_of,
    discover,
    discovery_record,
    namespace_of,
    sample_of,
    script_tools,
    section_tools,
)
from pipy_harness.native.durable.documents import Doc, define_doc
from pipy_harness.native.durable.generation_agent import (
    AgentSource,
    DurableTool,
    phase_snapshot,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.tools.base import ToolDefinition

PATH = {
    "type": "object",
    "properties": {"path": {"type": "string", "description": "File path"}},
    "required": ["path"],
}
COUNT = {
    "type": "object",
    "properties": {"count": {"type": "number"}},
    "required": ["count"],
}
GITHUB = CodemodeNamespace(
    name="github", description="GitHub MCP server", prefix="mcp__github__"
)


def tool(name, description, *, callers=None, deferred=False, output=None):
    return DurableTool(
        ToolDefinition(name, description, PATH, output_schema=output),
        callers,
        deferred,
    )


# -- describe.ts: the section -------------------------------------------------


def test_lists_callable_tools_as_declarations_grouped_by_namespace():
    section = codemode_section(
        [
            tool("read", "Read a file."),
            tool("mcp__github__list_issues", "List issues."),
        ],
        [GITHUB],
        3000,
    )
    assert section is not None
    assert "### `read`\nRead a file." in section
    assert "tools.read(args: {" in section
    assert "## github\nGitHub MCP server" in section
    # Tools before namespaces; a namespace's tools after its heading.
    assert section.index("### `read`") < section.index("## github")
    assert section.index("## github") < section.index("### `mcp__github__list_issues`")
    # A tool without an output schema resolves to its text (Pi ``Promise<string>``).
    assert ") -> str\n```" in section
    assert section.startswith("Tools scripts can call (`tools.<name>(args)`):\n\n")


def test_lists_what_fits_the_budget_every_namespace_first_and_says_what_is_left_out():
    github = [tool(f"mcp__github__tool{i}", "x" * 200) for i in range(30)]
    section = codemode_section([tool("read", "Read a file."), *github], [GITHUB], 400)
    assert section is not None
    assert "### `read`" in section
    assert "## github (some tools not listed)" in section
    assert "tool29" not in section
    assert "## github (tools not listed)" in (
        codemode_section(github, [GITHUB], 10) or ""
    )
    assert codemode_section([], [GITHUB], 3000) is None


def test_tools_without_a_namespace_that_do_not_fit_point_to_search():
    section = codemode_section(
        [tool("read", "Read a file."), tool("write", "y" * 400)], [], 60
    )
    assert section is not None
    assert "Some tools are not listed: find them with `search_tools()`." in section
    assert "### `write`" not in section
    assert DEFAULT_CODEMODE_INLINE_BUDGET == 3000


def test_uses_the_longest_matching_namespace_prefix():
    git = CodemodeNamespace(name="git", prefix="mcp__git")
    section = codemode_section([tool("mcp__github__x", "x")], [git, GITHUB], 3000)
    assert section is not None
    assert "## github" in section
    assert "## git\n" not in section
    assert namespace_of("mcp__github__x", [git, GITHUB]) is GITHUB
    assert namespace_of("mcp__gitlab__x", [git, GITHUB]) is git
    assert namespace_of("read", [git, GITHUB]) is None
    # The first of two equally long prefixes wins.
    twin = CodemodeNamespace(name="twin", prefix="mcp__github__")
    assert namespace_of("mcp__github__x", [GITHUB, twin]) is GITHUB


def test_namespaces_sort_as_javascript_locale_compare():
    # ICU root order: case-insensitive first, punctuation before digits
    # before letters (code point order would put ``Zeta`` and ``a1`` first).
    names = ["Zeta", "alpha", "a1", "a_b", "Alpha"]
    spaces = [CodemodeNamespace(name=n, prefix=f"{n}__") for n in names]
    section = codemode_section([tool(f"{n}__t", "t") for n in names], spaces, 3000)
    assert section is not None
    order = sorted(names, key=lambda n: section.index(f"## {n}\n"))
    assert order == ["a_b", "a1", "alpha", "Alpha", "Zeta"]


def test_a_section_costs_utf16_code_units_four_to_a_token():
    # An astral character is two UTF-16 units, as Pi's ``section.length``.
    plain = tool("one", "a" * 40)
    astral = tool("one", "\U0001f600" * 40)
    plain_cost = -(-len(_section_of(plain)) // 4)
    assert "### `one`" in (codemode_section([plain], [], plain_cost) or "")
    assert "### `one`" not in (codemode_section([plain], [], plain_cost - 1) or "")
    budget = -(-len(_section_of(astral)) // 4)
    left_out = codemode_section([astral], [], budget)
    assert left_out is not None and "### `one`" not in left_out
    units = len(_section_of(astral).encode("utf-16-le")) // 2
    shown = codemode_section([astral], [], -(-units // 4))
    assert shown is not None and "### `one`" in shown


def _section_of(registered):
    return f"### `{registered.name}`\n{sample_of(registered).strip()}"


def test_section_tools_leave_out_internal_and_deferred_tools():
    read = tool("read", "Read a file.")
    issues = tool("mcp__github__list_issues", "List issues.", callers=("tools",))
    later = tool("mcp__github__get_issue", "Get an issue.", deferred=True)
    hidden = tool(f"{CODEMODE_INTERNAL_PREFIX}models_classify", "Classify.")
    assert section_tools([read, issues, later, hidden]) == (read, issues)
    section = codemode_section(section_tools([read, issues, later]), [GITHUB], 3000)
    assert section is not None
    assert "### `mcp__github__list_issues`" in section
    assert "mcp__github__get_issue" not in section


def test_declaration_and_sample():
    counter = tool("counter", "  Count things.  ", output=COUNT)
    assert declaration_of(counter) == {
        "name": "counter",
        "description": "  Count things.  ",
        "inputSchema": PATH,
        "outputSchema": COUNT,
    }
    assert declaration_of(tool("read", "Read."))["outputSchema"] == {"type": "string"}
    assert sample_of(counter) == render_tool_sample(
        "counter", "  Count things.  ", PATH, COUNT
    )
    assert sample_of(counter).startswith("Count things.\n\ncodemode tool declaration:")
    assert "tools.counter(args: {" in sample_of(counter)
    assert sample_of(counter).endswith('-> {"count": float}\n```')


def test_identifiers_are_pis_for_names_both_languages_allow():
    # Pi ``toCodemodeIdentifier`` keeps ASCII letters, digits, ``_`` (and
    # ``$``); pipy tool names hold only letters, digits and ``_``.
    for name, identifier in [
        ("mcp__docs__search", "mcp__docs__search"),
        ("read", "read"),
        ("2fa", "_fa"),
        ("ファイル", "____"),
    ]:
        assert to_codemode_identifier(name) == identifier
    # Python spelling: a keyword gets a trailing ``_`` (Pi keeps ``class``).
    assert to_codemode_identifier("class") == "class_"


# -- codemode.ts: the start record and discover() ------------------------------


def discovery_tools():
    return [
        tool("echo", "Echo the text back."),
        tool("mcp__github__list_issues", "List issues of a repository."),
    ]


def test_finds_tools_and_lists_them_in_all_tools():
    record = discovery_record(discovery_tools(), [GITHUB])
    found = discover(record, "search_tools", {"query": "issues"})
    assert [entry["name"] for entry in found] == ["mcp__github__list_issues"]
    assert (
        discover(record, "search_tools", {"query": "echo", "namespace": "github"}) == []
    )
    described = discover(record, "describe_tool", {"name": "echo"})
    assert isinstance(described, str) and "tools.echo(args:" in described
    assert discover(record, "describe_tool", {"name": "nope"}) is None
    assert discover(record, "describe_namespace", {"name": "github"}) == {
        "name": "github",
        "description": "GitHub MCP server",
        "tools": ["mcp__github__list_issues"],
    }
    assert "mcp__github__list_issues" in [e["name"] for e in all_tools(record)]


def test_the_record_holds_pis_fields():
    counter = tool("counter", "Count things.", output=COUNT)
    hidden = tool(f"{CODEMODE_INTERNAL_PREFIX}models_classify", "Classify.")
    issues = tool("mcp__github__list_issues", "List issues.")
    spaced = CodemodeNamespace(
        name="github", prefix="mcp__github__", instructions="Use owner/repo."
    )
    record = discovery_record([counter, hidden, issues], [spaced])
    assert record == {
        "tools": [
            {
                "name": "counter",
                "jsName": "counter",
                "description": sample_of(counter),
                "structured": True,
            },
            {
                "name": "pi_codemode__models_classify",
                "jsName": "pi_codemode__models_classify",
                "description": sample_of(hidden),
                "hidden": True,
            },
            {
                "name": "mcp__github__list_issues",
                "jsName": "mcp__github__list_issues",
                "description": sample_of(issues),
            },
        ],
        "namespaces": [
            {
                "name": "github",
                "instructions": "Use owner/repo.",
                "tools": ["mcp__github__list_issues"],
            }
        ],
    }
    # A canonical-codec value: it round-trips unchanged.
    assert decode_canonical(encode_canonical(record)) == record
    assert script_tools(record) == [record["tools"][0], record["tools"][2]]


def test_a_deferred_tool_is_in_the_record_and_all_tools():
    later = tool("later", "A deferred tool", deferred=True)
    record = discovery_record([tool("echo", "Echo."), later], [])
    assert all_tools(record) == [
        {"name": "echo", "description": sample_of(tool("echo", "Echo."))},
        {"name": "later", "description": sample_of(later)},
    ]


def test_hidden_tools_never_reach_all_tools_search_or_describe():
    classify = tool(f"{CODEMODE_INTERNAL_PREFIX}models_classify", "Classify text.")
    generate = tool(f"{CODEMODE_INTERNAL_PREFIX}models_generate_images", "Images.")
    internal = CodemodeNamespace(name="models", prefix=CODEMODE_INTERNAL_PREFIX)
    record = discovery_record([tool("echo", "Echo."), classify, generate], [internal])
    assert [entry["name"] for entry in all_tools(record)] == ["echo"]
    assert [entry["name"] for entry in script_tools(record)] == ["echo"]
    assert (
        discover(record, "search_tools", {"query": "classify generate images models"})
        == []
    )
    assert discover(record, "describe_tool", {"name": classify.name}) is None
    assert discover(record, "describe_namespace", {"name": "models"}) is None
    assert record["namespaces"] == []


def test_identifiers_name_tools_in_answers_and_describe_takes_either():
    keyword = tool("class", "A keyword name.")
    record = discovery_record([keyword], [])
    assert record["tools"][0]["jsName"] == "class_"
    assert discover(record, "search_tools", {"query": "keyword"}) == [
        {"name": "class_", "description": sample_of(keyword)}
    ]
    assert discover(record, "describe_tool", {"name": "class"}) == sample_of(keyword)
    assert discover(record, "describe_tool", {"name": "class_"}) == sample_of(keyword)
    # ALL_TOOLS keeps the first tool of an identifier two names share.
    first, second = tool("a_b", "First."), tool("a_b_", "Second.")
    shared = discovery_record([first, tool("class_", "Taken."), keyword, second], [])
    assert [e["name"] for e in all_tools(shared)] == ["a_b", "class_", "a_b_"]


def test_namespaces_match_by_name_or_identifier():
    dashed = CodemodeNamespace(name="dev-radius", prefix="mcp__dev_radius__")
    record = discovery_record([tool("mcp__dev_radius__search", "Search.")], [dashed])
    expected = {"name": "dev-radius", "tools": ["mcp__dev_radius__search"]}
    assert discover(record, "describe_namespace", {"name": "dev-radius"}) == expected
    assert discover(record, "describe_namespace", {"name": "dev_radius"}) == expected
    assert [
        e["name"]
        for e in discover(
            record, "search_tools", {"query": "search", "namespace": "dev_radius"}
        )
    ] == ["mcp__dev_radius__search"]
    # An empty namespace is a namespace no tool has (Pi: any string filters).
    assert discover(record, "search_tools", {"query": "search", "namespace": ""}) == []
    assert (
        len(discover(record, "search_tools", {"query": "search", "namespace": None}))
        == 1
    )


def test_search_limits_and_the_namespace_text():
    tools = [tool(f"find_{i}", f"Find things number {i}.") for i in range(10)]
    record = discovery_record(tools, [])
    assert len(discover(record, "search_tools", {"query": "find"})) == 8
    assert len(discover(record, "search_tools", {"query": "find", "limit": 3})) == 3
    assert len(discover(record, "search_tools", {"query": "find", "limit": 2.0})) == 2
    assert len(discover(record, "search_tools", {"query": "find", "limit": None})) == 8
    # The namespace's name and description are searched with the tool.
    spaced = discovery_record(discovery_tools(), [GITHUB])
    assert [
        e["name"] for e in discover(spaced, "search_tools", {"query": "github server"})
    ] == ["mcp__github__list_issues"]


@pytest.mark.parametrize(
    ("helper", "arguments", "message"),
    [
        ("search_tools", {}, "search_tools() expects a query string"),
        ("search_tools", {"query": 3}, "search_tools() expects a query string"),
        *[
            (
                "search_tools",
                {"query": "x", "limit": limit},
                "search_tools() limit must be a positive integer",
            )
            for limit in (0, -1, 1.5, True, "3", float("inf"))
        ],
        (
            "search_tools",
            {"query": "x", "namespace": 1},
            "search_tools() namespace must be a string",
        ),
        ("describe_tool", {}, "describe_tool() expects a tool name"),
        (
            "describe_namespace",
            {"name": 1},
            "describe_namespace() expects a namespace name",
        ),
        ("nope", {}, "Unknown global nope"),
    ],
)
def test_discovery_refuses_what_pi_throws_for(helper, arguments, message):
    record = discovery_record(discovery_tools(), [GITHUB])
    with pytest.raises(DiscoveryError) as raised:
        discover(record, helper, arguments)
    assert str(raised.value) == message


def test_discover_is_a_function_of_the_record_alone():
    tools = discovery_tools()
    record = discovery_record(tools, [GITHUB])
    before = json.dumps(record)
    answers = run_queries(record)
    # Building a record from another registry changes nothing of this one.
    discovery_record([tool("other", "Other.")], [])
    assert json.dumps(record) == before
    assert run_queries(json.loads(before)) == answers


# -- the record across a cut ----------------------------------------------------

START_DOC: Doc[Any] = define_doc(
    "test.codemode-discovery.start",
    1,
    "task",
    lambda: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)
QUERIES = [
    ("search_tools", {"query": "issues"}),
    ("search_tools", {"query": "echo"}),
    ("search_tools", {"query": "issue", "namespace": "github"}),
    ("search_tools", {"query": "pull requests"}),
    ("describe_tool", {"name": "echo"}),
    ("describe_tool", {"name": "fresh"}),
    ("describe_tool", {"name": "mcp__github__list_issues"}),
    ("describe_namespace", {"name": "github"}),
    ("describe_namespace", {"name": "tracker"}),
]


def run_queries(record):
    answers: list[Any] = [discover(record, *query) for query in QUERIES]
    answers.append(all_tools(record))
    return answers


def registry_for(version):
    """The host registry before (``a``) and after (``b``) the cut, with the
    fixture's namespaces."""
    if version == "a":
        tools = [
            tool("echo", "Echo the text back."),
            tool("mcp__github__list_issues", "List issues of a repository."),
            tool("mcp__github__get_issue", "Get one issue.", deferred=True),
            tool(f"{CODEMODE_INTERNAL_PREFIX}models_classify", "Classify text."),
            tool("model_only", "Only the model calls this.", callers=("model",)),
        ]
        namespaces = [GITHUB]
    else:
        tools = [
            # ``echo`` removed, ``fresh`` added, ``list_issues`` redeclared.
            tool("fresh", "Echo fresh text."),
            tool("mcp__github__list_issues", "Search pull requests."),
            tool("mcp__github__get_issue", "Get one issue.", deferred=True),
        ]
        namespaces = [
            CodemodeNamespace(
                name="github", description="GitHub Enterprise", prefix="mcp__github__"
            ),
            CodemodeNamespace(name="tracker", prefix="mcp__github__get"),
        ]
    registry: Registry[DurableTool] = Registry()
    registry.install(Extension("tools", tools=tuple(tools)))
    return registry, namespaces


def expected_record(version):
    registry, namespaces = registry_for(version)
    callable_tools = [
        t for _, t in registry.snapshot().tools() if t.callers != ("model",)
    ]
    return discovery_record(callable_tools, namespaces)


async def resolved(session, registry, conversation_id):
    """Pi ``api.agent()``: the committed agent against the current registry."""
    found = await session.asnapshot(AGENT_DOC, conversation_id=conversation_id)
    state = None if found is None else found.value.thaw()
    inputs = phase_snapshot(AgentSource(registry))
    return resolve_agent(state, inputs.registry, inputs.settings, lambda *_: None)


async def _abort(_row, runtime, _context):
    await runtime.commit(
        lambda _tx, _row: {"status": "terminal", "outcome": {"status": "aborted"}}
    )


def fixture_task(session, version, cut=lambda _when: None):
    """The stand-in for DE35's codemode tool: the start record is written
    once, in the task's first commit, and every answer comes from it."""
    registry, namespaces = registry_for(version)

    async def start(_row, runtime, _context):
        agent = await resolved(session, registry, runtime.conversation_id)
        record = discovery_record(agent.callable, namespaces)
        cut("before")
        stored: list[Any] = []

        async def first(tx, _current):
            doc = await tx.doc(START_DOC)
            if "start" not in doc:
                doc["start"] = record
            stored.append(doc.snapshot().thaw()["start"])

        await runtime.commit(first)
        cut("after")
        answers = run_queries(stored[0])
        await runtime.commit(
            lambda _tx, _row: {
                "status": "terminal",
                "outcome": {
                    "status": "completed",
                    "result": {"start": stored[0], "answers": answers},
                },
            }
        )

    return define_task(
        "test.codemode-discovery",
        1,
        lambda _: {"phase": "start"},
        {"start": start},
        _abort,
    )


def create_task(session, definition):
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    return session.commit(
        lambda tx: tx.create_task(
            definition, None, ownership={"kind": "conversation"}, conversation_id=cid
        )
    )


def fixture_task_id(session):
    storage = session._owner.storage
    rows = session.read_on_line(
        lambda: storage.scan_tasks(TaskQuery({"kind": "test.codemode-discovery"}), 10)
    )
    (row,) = rows.items
    return row.id


def finish(session, version, task_id):
    """Open a scheduler with the ``version`` registry and run the task to its end."""
    definition = fixture_task(session, version)
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    record = asyncio.run(asyncio.wait_for(scheduler.await_task(task_id), 10))
    state = record.to_tree()["state"]
    assert state["outcome"]["status"] == "completed"
    # The record the rerun read from its task document, and its answers.
    result = state["outcome"]["result"]
    return result["answers"], {"start": result["start"]}


def test_the_registries_differ_in_every_answer_the_cut_checks():
    a, b = run_queries(expected_record("a")), run_queries(expected_record("b"))
    assert [left == right for left, right in zip(a, b, strict=True)] == [False] * len(a)
    # Hidden, model-only and deferred tools as the record keeps them.
    names = [entry["name"] for entry in expected_record("a")["tools"]]
    assert names == [
        "echo",
        "mcp__github__list_issues",
        "mcp__github__get_issue",
        "pi_codemode__models_classify",
    ]


@pytest.mark.parametrize("when", ["before", "after"])
def test_memory_rerun_after_a_cut_answers_from_the_stored_record(when):
    storage = MemoryStorage()
    session = Session(storage)
    held: list[Any] = []

    def cut(at):
        if at == when:
            with storage._lock:
                # Published states do not change: this is the store as of the cut.
                held.append(storage._state)

    definition = fixture_task(session, "a", cut)
    task_id = create_task(session, definition)
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    asyncio.run(asyncio.wait_for(scheduler.await_task(task_id), 10))
    session.close(timeout=5)
    assert len(held) == 1

    reopened = MemoryStorage()
    reopened._state = held[0]
    session = Session(reopened)
    try:
        if when == "after":
            assert session.snapshot(START_DOC, task_id=task_id).value.thaw() == {
                "start": expected_record("a")
            }
        answers, stored = finish(session, "b", task_id)
    finally:
        session.close(timeout=5)
    version = "a" if when == "after" else "b"
    assert stored == {"start": expected_record(version)}
    assert answers == run_queries(expected_record(version))


CHILD = r"""
import asyncio, os, signal, sys, threading
sys.path.insert(0, sys.argv[1])
from test_durable_codemode_discovery import create_task, fixture_task
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
path, when = sys.argv[2:]
session = Session(open_sqlite_storage(path, mode="create"))

def cut(at):
    if at == when:
        os.kill(os.getpid(), signal.SIGKILL)
        # Stay here until the kernel delivers the signal.
        threading.Event().wait(30)
        raise AssertionError("SIGKILL was not delivered")

definition = fixture_task(session, "a", cut)
create_task(session, definition)
scheduler = TaskScheduler(session, [definition])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut did not stop the process")
"""


@pytest.mark.parametrize("when", ["before", "after"])
def test_sqlite_rerun_after_sigkill_answers_from_the_stored_record(tmp_path, when):
    path = tmp_path / "discovery.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(path), when],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    version = "a" if when == "after" else "b"
    # Reopen twice: the stored record is the same, and the reopen alone
    # writes nothing.
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            task_id = fixture_task_id(session)
            stored = session.snapshot(START_DOC, task_id=task_id)
            if when == "after":
                assert stored is not None
                assert stored.value.thaw() == {"start": expected_record("a")}
            else:
                assert stored is None or stored.value.thaw() == {}
        finally:
            session.close(timeout=5)
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        answers, stored = finish(session, "b", task_id)
    finally:
        session.close(timeout=5)
    assert stored == {"start": expected_record(version)}
    assert answers == run_queries(expected_record(version))
