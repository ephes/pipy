"""DE34b: the durable ``tool_search`` tool and ``tool-search`` extension.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/tool-search/tool-search.ts`` and
``test/tool-search.test.ts``: a model-only, replay-safe tool searches the
agent's deferred tools with the DE34a ranker, answers with a fixed text and
``details.loaded`` and loads the matches with ``add_tools``, which the
round's settlement appends to the conversation's ``modelTools`` (``add``),
so the next request appends their declarations. Pi's six cases run over
Memory and SQLite; a reopened SQLite session offers the loaded tools; a
SIGKILL right after the search result's commit does not search again and
loads once; a SIGKILL after the intent, before the result, reruns the
replay-safe search, which loads the same tools once.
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
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from generation_support import definition, seed
from test_tool_boundaries import isolated

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import (
    AGENT_DOC,
    AgentChange,
    ListEdit,
    ModelRef,
    configure,
)
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, TaskQuery
from pipy_harness.native.durable.tool_conversations import DurableToolApi
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    builtin_registrations,
    define_tool_task,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.durable.tool_search import (
    DEFAULT_TOOL_SEARCH_LIMIT,
    EMPTY_QUERY,
    IMPLEMENTATION,
    INVALID_LIMIT,
    REVISION,
    TOOL_SEARCH_DESCRIPTION,
    TOOL_SEARCH_EXTENSION,
    TOOL_SEARCH_TOOL,
    ToolSearchTool,
    search_text,
    tool_search_extension,
    tool_search_registration,
)
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

NO_RETRY = GenerationRetry(False, 0, 0)
# Pi ``obj({ number: opt(num({ description: "Issue number" })) })``.
ISSUE_SCHEMA = {
    "type": "object",
    "properties": {"number": {"type": "number", "description": "Issue number"}},
    "additionalProperties": False,
}
GROW = ToolDefinition(
    "grow",
    "grow",
    {"type": "object", "properties": {}, "additionalProperties": False},
    schema_mode="foreign",
)
DONE: tuple[str, dict[str, Any]] | None = None
FRESH = "fresh"


def counter(root: Path, name: str) -> Path:
    return Path(root) / f"{name}.runs"


def count(root: Path, name: str) -> int:
    path = counter(root, name)
    return len(path.read_text().splitlines()) if path.exists() else 0


def note(root: Path, name: str) -> None:
    with open(counter(root, name), "a") as out:
        out.write("run\n")


class Fixed:
    """Pi's fixture tool: answers ``<name> ran``; counts its runs."""

    def __init__(self, root, name, description, schema=None, add_tools=()):
        self.root, self.add_tools = Path(root), add_tools
        self.definition = ToolDefinition(
            name,
            description,
            ISSUE_SCHEMA if schema is None else schema,
            schema_mode="foreign",
        )

    def invoke(self, request, context):
        note(self.root, self.definition.name)
        return ToolExecutionResult(
            request.tool_request_id,
            "" if self.add_tools else f"{self.definition.name} ran",
            provider_correlation_id=request.provider_correlation_id,
            add_tools=self.add_tools,
        )


class CountedSearch(ToolSearchTool):
    """The module's tool, counting its runs in a file."""

    def __init__(self, root):
        self.root = Path(root)

    def invoke(self, request, context):
        note(self.root, "tool_search")
        return super().invoke(request, context)


def registry_tool(port, deferred=False) -> DurableTool:
    name = port.definition.name
    registration = ToolRegistration(port, "fixture." + name, "1", "safe")
    return executable_tool(registration, deferred=deferred)


def issue_tool(root) -> DurableTool:
    return registry_tool(
        Fixed(root, "github_get_issue", "Get a GitHub issue by number"), True
    )


def search_extension(root) -> Extension[DurableTool]:
    """The module's extension, its tool counting runs."""
    (tool,) = tool_search_extension().tools
    registration = replace(tool.registration, port=CountedSearch(root))
    return Extension(
        TOOL_SEARCH_EXTENSION,
        tools=(executable_tool(registration, callers=tool.callers),),
    )


def registry(root, *, grow=False) -> Registry[DurableTool]:
    """``alpha``, the deferred ``github_get_issue`` and
    ``github_list_repos``, then ``omega``, and ``tool_search`` last (each
    tool in its own extension, as Pi's ``addTool``)."""
    value: Registry[DurableTool] = Registry()
    tools = [
        registry_tool(Fixed(root, "alpha", "Alpha tool")),
        issue_tool(root),
        registry_tool(
            Fixed(root, "github_list_repos", "List the repositories of a user"),
            True,
        ),
        registry_tool(Fixed(root, "omega", "Omega tool")),
    ]
    for tool in tools:
        value.install(Extension(f"tool:{tool.name}", tools=(tool,)))
    value.install(search_extension(root))
    if grow:
        port = Fixed(
            root,
            "grow",
            "grow",
            GROW.input_schema,
            ("github_get_issue", "alpha", "ghost"),
        )
        value.install(Extension("tool:grow", tools=(registry_tool(port),)))
    return value


# -- the faux provider ------------------------------------------------------------


def call(name, arguments=None, call_id="c1"):
    return (name, {} if arguments is None else arguments, call_id)


class Script:
    """Pi's faux responses, chosen by the number of assistant messages in the
    request (stateless, so a reopened process continues the same script);
    records each request's offered tool names in a file."""

    def __init__(self, root, responses):
        self.root, self.responses = Path(root), list(responses)

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        names = [tool["function"]["name"] for tool in body.get("tools", [])]
        with open(self.root / "requests.jsonl", "a") as out:
            out.write(json.dumps(names) + "\n")
        index = sum(1 for m in body["messages"] if m["role"] == "assistant")
        response = self.responses[index] if index < len(self.responses) else None
        # A new context after a reset answers its input without tools.
        if any(m["role"] == "user" and m["content"] == FRESH for m in body["messages"]):
            response = None
        message: dict[str, Any] = {"content": "done" if response is None else ""}
        if response is not None:
            name, arguments, call_id = response
            message["tool_calls"] = [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            ]
        return JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": message,
                        "finish_reason": "stop" if response is None else "tool_calls",
                    }
                ],
                "usage": {
                    "prompt_tokens": 2,
                    "completion_tokens": 1,
                    "total_tokens": 3,
                },
            },
        )


def requests(root) -> list[list[str]]:
    path = Path(root) / "requests.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


# -- the host ----------------------------------------------------------------------


def authorized(value: Registry[DurableTool]) -> tuple[ToolDefinition, ...]:
    """The seed authorizes every registry tool (DE21c); the agent narrows."""
    return tuple(tool.definition for _, tool in value.snapshot().tools())


class Host:
    """One session, its scheduler bound to the registry's agent source and a
    generation answering from ``responses``."""

    def __init__(self, session, root, responses, value=None):
        self.session, self.root = session, Path(root)
        self.registry = registry(root) if value is None else value
        self.source = AgentSource(self.registry)
        self.generation = definition(
            root, Script(root, responses), agent=self.source, retry=NO_RETRY
        )
        self.tool = define_tool_task({}, workspace_root=root)
        self.seed = snapshot_provider_request(
            replace(
                seed(root).request,
                system_prompt="",
                available_tools=authorized(self.registry),
            )
        )
        self.conversations = Conversations(session)
        self.scheduler: TaskScheduler | None = None

    def open(self) -> TaskScheduler:
        if self.scheduler is None:
            self.scheduler = TaskScheduler(
                self.session, [self.generation, self.tool], agent=self.source
            )
            self.conversations.attach(self.scheduler)
            self.scheduler.open()
            self.scheduler.resume()
        return self.scheduler

    def create(self) -> int:
        cid = self.session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        self.session.commit(
            lambda tx: configure(
                tx, cid, AgentChange(model=ModelRef("openai", "gpt-test"))
            )
        )
        return cid

    def submit(self, cid: int, text: str = "go") -> int:
        """A user entry and a generation answering it; waits for its end."""
        snapshot = self.seed

        def change(tx):
            tx.append_entry(cid, message_entry(AgentUserMessage(ProductContent(text))))
            return tx.create_task(
                self.generation,
                encode_canonical(snapshot),
                ownership={"kind": "conversation"},
                conversation_id=cid,
            )

        task = self.session.commit(change)
        scheduler = self.open()
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 30))
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed", tree
        return task

    def offered(self, cid: int) -> list[str]:
        self.open()
        conversation = self.conversations.conversation(cid)
        assert conversation is not None
        return [tool.name for tool in conversation.agent().tools]

    def deferred(self, cid: int) -> list[str]:
        conversation = self.conversations.conversation(cid)
        assert conversation is not None
        return [tool.name for tool in conversation.agent().deferred]

    def callable(self, cid: int) -> list[str]:
        conversation = self.conversations.conversation(cid)
        assert conversation is not None
        return [tool.name for tool in conversation.agent().callable]


def model_tools(session, cid) -> Any:
    found = session.snapshot(AGENT_DOC, conversation_id=cid)
    return None if found is None else found.value.thaw().get("modelTools")


def entries(session, cid) -> list[dict[str, Any]]:
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": cid}), 200)
    ).items
    return [e.to_tree() for e in sorted(found, key=lambda e: e.id)]


def system_messages(rows) -> list[Any]:
    return [decode_canonical(r["model"][0]) for r in rows if r["kind"] == "pi.system"]


def added(message) -> list[str]:
    return [declaration.name for declaration in message.tools_added]


def tool_results(rows) -> list[Any]:
    return [
        decode_canonical(r["model"][0]) for r in rows if r["kind"] == "pi.tool-result"
    ]


def texts(rows) -> list[str]:
    return [result.content.value for result in tool_results(rows)]


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="session")
def session_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


# -- the tool -----------------------------------------------------------------------


def test_the_tool_is_pis_and_opt_in():
    """Pi ``createToolSearchTool``: fixed description, the open schema, the
    model-only replay-safe registration; nothing installs it by default."""
    assert "tool_search" not in builtin_registrations()
    extension = tool_search_extension()
    assert extension.name == TOOL_SEARCH_EXTENSION == "tool-search"
    (tool,) = extension.tools
    assert tool.definition == TOOL_SEARCH_TOOL
    assert tool.callers == ("model",) and tool.deferred is False
    registration = tool.registration
    assert (registration.implementation, registration.revision) == (
        IMPLEMENTATION,
        REVISION,
    )
    assert registration.replay == "safe"
    assert tool_search_registration().revision == REVISION
    assert DEFAULT_TOOL_SEARCH_LIMIT == 8
    assert TOOL_SEARCH_DESCRIPTION == (
        "# Tool discovery\n\nSearches over deferred tool metadata with BM25 and "
        "exposes matching tools for the next model call.\n\nSome of the tools, "
        "such as tools of MCP servers, may not have been provided to you upfront, "
        "and you should use this tool (`tool_search`) to search for the required "
        "tools. For MCP tool discovery, always use `tool_search`."
    )
    # Pi's ``obj({...}, {open: true})`` as JSON: no additionalProperties.
    assert TOOL_SEARCH_TOOL.input_schema == {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search query for deferred tools.",
            },
            "limit": {
                "type": "number",
                "description": "Maximum number of tools to return. Defaults to 8.",
            },
        },
        "required": ["query"],
    }


def test_the_search_text_is_the_description_and_the_schema_text():
    """Pi ``searchText``: the description, then every property name and
    description, recursively through properties, items and variants; blank
    parts dropped; the name is not in it."""
    schema = {
        "type": "object",
        "description": "  ",
        "properties": {
            "repo": {"type": "string", "description": "Repository"},
            "labels": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string", "description": "Label"}},
                },
            },
            "filter": {
                "anyOf": [
                    {"type": "string", "description": "Text"},
                    {"type": "object", "properties": {"since": {}}},
                ],
                "oneOf": [{"description": "One"}],
                "allOf": [{"description": "All"}],
            },
        },
    }
    tool = ToolDefinition("x_tool", "Find issues", schema, schema_mode="foreign")
    assert search_text(tool) == (
        "Find issues repo Repository labels name Label filter Text since One All"
    )


def _referring(properties, definitions):
    schema = {"type": "object", "properties": properties, "$defs": definitions}
    return search_text(
        ToolDefinition("t", "Inspect records", schema, schema_mode="foreign")
    )


def test_the_search_text_follows_local_references():
    """Pi ranking.test.ts "schema references in the search text" (#11803)."""
    ref = "#/$defs/"
    mode = {"mode": {"type": "string", "description": "reconciliation"}}
    assert (
        _referring(
            {"options": {"$ref": ref + "options"}},
            {"options": {"type": "object", "properties": mode}},
        )
        == "Inspect records options mode reconciliation"
    )
    assert (
        _referring(
            {"range": {"$ref": ref + "date~1range"}},
            {"date/range": {"description": "fiscal period"}},
        )
        == "Inspect records range fiscal period"
    )
    # Recursive and shared definitions are read once.
    children = {"children": {"type": "array", "items": {"$ref": ref + "node"}}}
    assert (
        _referring(
            {
                "root": {"$ref": ref + "node"},
                "other": {"$ref": ref + "node"},
                "self": {"$ref": "#"},
            },
            {"node": {"description": "tree node", "properties": children}},
        )
        == "Inspect records root tree node children other self"
    )
    # Unreferenced definitions, remote and missing references add nothing.
    assert (
        _referring(
            {
                "remote": {"$ref": "https://example.com/schema.json#/$defs/x"},
                "missing": {"$ref": ref + "missing"},
                "malformed": {"$ref": ref + "%E0%A4%A"},
            },
            {"unused": {"description": "reconciliation"}},
        )
        == "Inspect records remote missing malformed"
    )


# -- Pi tool-search.test.ts --------------------------------------------------------


def test_offers_a_deferred_tool_only_once_tool_search_loads_it(session, tmp_path):
    """Pi "offers a deferred tool only once tool_search loads it, by
    appending its declaration"."""
    host = Host(
        session,
        tmp_path,
        [
            call("tool_search", {"query": "github issue", "limit": 1}),
            call("github_get_issue", {"number": 42}, "c2"),
            DONE,
        ],
    )
    cid = host.create()
    assert host.offered(cid) == ["alpha", "omega", "tool_search"]
    assert host.deferred(cid) == ["github_get_issue", "github_list_repos"]
    # Deferred tools stay callable by other tools, such as code mode scripts.
    assert "github_get_issue" in host.callable(cid)
    host.submit(cid)
    rows = entries(session, cid)
    search, issue = texts(rows)
    assert search == (
        "Loaded 1 tool. They are available from your next call:\n"
        "- github_get_issue: Get a GitHub issue by number"
    )
    assert issue == "github_get_issue ran"
    assert tool_results(rows)[0].details == {"loaded": ["github_get_issue"]}
    assert model_tools(session, cid) == {"add": ["github_get_issue"]}
    assert host.offered(cid) == ["alpha", "omega", "tool_search", "github_get_issue"]
    # A later search sees only the tools not loaded yet.
    assert host.deferred(cid) == ["github_list_repos"]
    # The load appended the declaration: no tool was removed and declared
    # again, so the cached prefix holds.
    baseline, load = system_messages(rows)
    assert added(baseline) == ["alpha", "omega", "tool_search"]
    assert added(load) == ["github_get_issue"]
    assert load.tools_removed == ()
    assert requests(tmp_path) == [
        ["alpha", "omega", "tool_search"],
        ["alpha", "omega", "tool_search", "github_get_issue"],
        ["alpha", "omega", "tool_search", "github_get_issue"],
    ]
    assert count(tmp_path, "tool_search") == 1


def test_appends_each_loaded_tool_in_load_order(session, tmp_path):
    """Pi "appends each loaded tool in load order, not registry order"."""
    host = Host(
        session,
        tmp_path,
        [
            call("tool_search", {"query": "repositories", "limit": 1}),
            call("tool_search", {"query": "issue", "limit": 1}, "c2"),
            DONE,
        ],
    )
    cid = host.create()
    host.submit(cid)
    assert host.offered(cid) == [
        "alpha",
        "omega",
        "tool_search",
        "github_list_repos",
        "github_get_issue",
    ]
    loads = system_messages(entries(session, cid))[1:]
    assert [added(message) for message in loads] == [
        ["github_list_repos"],
        ["github_get_issue"],
    ]
    assert all(message.tools_removed == () for message in loads)


def test_records_loads_by_name(session, tmp_path):
    """Pi "records loads by name: unknown and non-deferred names change
    nothing, remove wins, and a load lifts it"."""
    host = Host(
        session,
        tmp_path,
        [call("grow"), DONE, call("grow", call_id="c2"), DONE],
        registry(tmp_path, grow=True),
    )
    cid = host.create()
    host.submit(cid)
    loaded = {"add": ["github_get_issue", "alpha", "ghost"]}
    assert model_tools(session, cid) == loaded
    assert host.offered(cid) == [
        "alpha",
        "omega",
        "tool_search",
        "grow",
        "github_get_issue",
    ]
    # A name in both remove and add is not offered.
    conversation = host.conversations.conversation(cid)
    assert conversation is not None
    conversation.configure(
        AgentChange(
            model_tools=ListEdit(remove=["github_get_issue"], add=["github_get_issue"])
        )
    )
    assert "github_get_issue" not in host.offered(cid)
    # Loading it again drops it from remove.
    host.submit(cid, "again")
    assert model_tools(session, cid) == loaded
    assert "github_get_issue" in host.offered(cid)


def test_keeps_a_loaded_tool_when_its_extension_is_gone_for_a_while(session, tmp_path):
    """Pi "keeps a loaded tool when its extension is gone for a while, and
    appends to an explicit array"."""
    host = Host(
        session,
        tmp_path,
        [
            call("tool_search", {"query": "github issue", "limit": 1}),
            DONE,
            call("tool_search", {"query": "repositories", "limit": 1}, "c2"),
            DONE,
        ],
    )
    cid = host.create()
    host.submit(cid)
    # The server goes away: its extension is installed again without the tool.
    host.registry.install(Extension("tool:github_get_issue"))
    assert "github_get_issue" not in host.offered(cid)
    host.registry.install(
        Extension("tool:github_get_issue", tools=(issue_tool(tmp_path),))
    )
    assert "github_get_issue" in host.offered(cid)
    # With an explicit array, a load appends to it as before.
    conversation = host.conversations.conversation(cid)
    assert conversation is not None
    conversation.configure(AgentChange(model_tools=["alpha", "tool_search"]))
    host.submit(cid, "more")
    assert model_tools(session, cid) == ["alpha", "tool_search", "github_list_repos"]


def test_keeps_loaded_tools_per_branch_and_in_the_baseline_after_a_reset(
    session, tmp_path
):
    """Pi "keeps loaded tools per branch and in the baseline after a
    reset"."""
    host = Host(
        session,
        tmp_path,
        [call("tool_search", {"query": "github issue", "limit": 1}), DONE],
    )
    cid = host.create()
    host.submit(cid)
    rows = entries(session, cid)
    root = host.conversations.conversation(cid)
    assert root is not None
    before = root.fork(rows[0]["id"], {"kind": "ownerless"})
    after = root.fork(rows[-1]["id"], {"kind": "ownerless"})
    assert "github_get_issue" not in host.offered(before.id)
    assert "github_get_issue" in host.offered(after.id)
    root.reset()
    host.submit(cid, FRESH)
    baseline = system_messages(entries(session, cid))[-1]
    assert added(baseline) == [
        "alpha",
        "omega",
        "tool_search",
        "github_get_issue",
    ]


def test_finds_nothing_for_an_unrelated_query_and_loads_nothing(session, tmp_path):
    """Pi "finds nothing for an unrelated query and loads nothing"."""
    host = Host(
        session, tmp_path, [call("tool_search", {"query": "weather forecast"}), DONE]
    )
    cid = host.create()
    host.submit(cid)
    rows = entries(session, cid)
    assert texts(rows) == ["No matching tools found."]
    assert tool_results(rows)[0].details == {"loaded": []}
    assert model_tools(session, cid) is None


# -- errors, limits, callers ---------------------------------------------------------


def harness_error(message):
    return f"<harness>\n[error (tool_error)] {message}\n</harness>"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"query": "  \n"}, EMPTY_QUERY),
        ({"query": "issue", "limit": 0}, INVALID_LIMIT),
        ({"query": "issue", "limit": -2}, INVALID_LIMIT),
        ({"query": "issue", "limit": 1.5}, INVALID_LIMIT),
    ],
    ids=["empty-query", "zero", "negative", "fraction"],
)
def test_an_invalid_query_or_limit_is_an_error_that_loads_nothing(
    session, tmp_path, arguments, message
):
    """Pi throws ``query must not be empty`` / ``limit must be a positive
    integer``; its Harness stores an error result without output and with a
    ``tool_error`` diagnostic. Native returns that result (decision 11)."""
    host = Host(session, tmp_path, [call("tool_search", arguments), DONE])
    cid = host.create()
    host.submit(cid)
    rows = entries(session, cid)
    (result,) = tool_results(rows)
    assert result.is_error
    assert result.content.value == harness_error(message)
    assert model_tools(session, cid) is None
    assert host.offered(cid) == ["alpha", "omega", "tool_search"]


def test_a_whole_number_limit_and_extra_arguments_are_accepted(session, tmp_path):
    """JSON ``2.0`` is the integer 2 (``Number.isInteger``); the schema is
    open, so an extra argument is allowed."""
    host = Host(
        session,
        tmp_path,
        [call("tool_search", {"query": "github", "limit": 2.0, "extra": 1}), DONE],
    )
    cid = host.create()
    host.submit(cid)
    (result,) = tool_results(entries(session, cid))
    assert result.details == {"loaded": ["github_get_issue", "github_list_repos"]}
    assert result.content.value.startswith("Loaded 2 tools.")


# -- reopen and process death --------------------------------------------------------


def test_a_reopened_session_offers_the_loaded_tools(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    responses = [call("tool_search", {"query": "github issue", "limit": 1}), DONE]
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        host = Host(session, tmp_path, responses)
        cid = host.create()
        host.submit(cid)
        rows = entries(session, cid)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        host = Host(reopened, tmp_path, responses)
        assert entries(reopened, cid) == rows
        assert model_tools(reopened, cid) == {"add": ["github_get_issue"]}
        assert host.offered(cid) == [
            "alpha",
            "omega",
            "tool_search",
            "github_get_issue",
        ]
        assert host.deferred(cid) == ["github_list_repos"]
    finally:
        reopened.close(timeout=10)


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, cut = Path(sys.argv[2]), sys.argv[3]
from test_durable_tool_search import Host, RESPONSES
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def at(connection):
    if cut == "result":
        for (raw,) in connection.execute("SELECT record FROM entries"):
            if sqlite._decode(raw)["kind"] == "pi.tool-result":
                die()
    else:
        for (raw,) in connection.execute("SELECT record FROM tasks"):
            row = sqlite._decode(raw)
            phase = row["state"].get("checkpoint", {}).get("phase")
            if row["kind"] == "pi.tool" and phase == "execute":
                die()

sqlite._after_commit = at
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = Host(session, root, RESPONSES)
host.submit(host.create())
raise AssertionError("the cut was not reached")
"""

RESPONSES = [
    call("tool_search", {"query": "github issue", "limit": 1}),
    call("github_get_issue", {"number": 42}, "c2"),
    DONE,
]


def tool_rows(session) -> list[dict[str, Any]]:
    def read():
        page = session._owner.storage.scan_tasks(TaskQuery({"kind": TOOL_NAME}), 50)
        return [row.to_tree() for row in page.items]

    return session.read_on_line(read)


def cut_conversation(session) -> int:
    def read():
        page = session._owner.storage.scan_tasks(
            TaskQuery({"kind": "pi.generation"}), 50
        )
        (row,) = page.items
        return row.to_tree()["conversationId"]

    return session.read_on_line(read)


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        cid = cut_conversation(session)
        rows = entries(session, cid)
        return (
            cid,
            [r["kind"] for r in rows],
            texts(rows),
            model_tools(session, cid),
            [r["state"]["status"] for r in tool_rows(session)],
        )
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("cut", ["result", "intent"])
def test_a_sigkill_during_the_search_loads_the_tools_once(tmp_path, monkeypatch, cut):
    """``result``: a SIGKILL right after the search result's commit; the
    resumed run does not search again and loads the tool once. ``intent``:
    a SIGKILL after the intent, before the result; the replay-safe search
    runs again and loads the same tool once."""
    isolated(monkeypatch, tmp_path)
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path), cut],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child
    path = tmp_path / "session.sqlite"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    first = read_cut(path)
    assert read_cut(path) == first
    cid, kinds, results, loaded, statuses = first
    assert loaded is None
    # The result entry commits with the tool task's end.
    assert statuses == ["terminal" if cut == "result" else "running"]
    if cut == "result":
        assert count(tmp_path, "tool_search") == 1
        assert kinds[-1] == "pi.tool-result"
        assert results == [
            "Loaded 1 tool. They are available from your next call:\n"
            "- github_get_issue: Get a GitHub issue by number"
        ]
    else:
        assert count(tmp_path, "tool_search") == 0
        assert results == []
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        host = Host(session, tmp_path, RESPONSES)
        scheduler = host.open()
        generation = next(
            r.id for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation), 30))
        assert record.to_tree()["state"]["outcome"]["status"] == "completed"
        rows = entries(session, cid)
        assert model_tools(session, cid) == {"add": ["github_get_issue"]}
        assert [added(m) for m in system_messages(rows)] == [
            ["alpha", "omega", "tool_search"],
            ["github_get_issue"],
        ]
        assert texts(rows)[1] == "github_get_issue ran"
        assert host.offered(cid) == [
            "alpha",
            "omega",
            "tool_search",
            "github_get_issue",
        ]
    finally:
        session.close(timeout=10)
    assert count(tmp_path, "tool_search") == 1
    assert count(tmp_path, "github_get_issue") == 1
    assert requests(tmp_path)[-2:] == [
        ["alpha", "omega", "tool_search", "github_get_issue"],
        ["alpha", "omega", "tool_search", "github_get_issue"],
    ]


def test_the_tool_api_gives_the_phase_agent_while_the_call_runs():
    """Pi ``api.agent``: the agent the tool phase resolved; it rejects
    without an agent source and once the call ended, as every operation."""
    agent = object()
    api = DurableToolApi(None, None, "c1", lambda _value: None, None, agent)  # type: ignore[arg-type]
    assert api.agent() is agent
    api.end()
    with pytest.raises(RuntimeError, match="has settled"):
        api.agent()
    bare = DurableToolApi(None, None, "c2", lambda _value: None)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="without an agent"):
        bare.agent()
