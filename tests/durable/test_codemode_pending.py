"""B37: scripts call tools that may still arrive (Pi 1.12, pending namespaces).

Pi 1.12.0 (145f6b3a) ``codemode.test.ts`` ("waits for a pending namespace's
tool", "fails a call to a namespace still connecting"), codemode
``sandbox.test.ts``, ``deterministic.test.ts`` and ``discovery.test.ts``.
"""

import asyncio
import dataclasses
import json
import threading

import pytest
from report_routes import report_routes_reset  # noqa: F401 - autouse
from test_codemode_park import MINUTE, ParkHost, Rig
from test_durable_codemode_tool import (
    CodemodeToolOptions,
    Echo,
    codemode_extension,
    needs_runtime,
    observed_fixture,  # noqa: F401 - the module's seam
    runtime_paths,
    tool_of,
)
from test_tool_boundaries import isolated
from test_tool_hooks import tool_hooks

from pipy_harness.native.codemode import prelude
from pipy_harness.native.codemode.declarations import pending_namespace_of
from pipy_harness.native.durable.codemode_api import (
    PENDING_NOTE,
    answer_api,
    codemode_section,
    script_catalog,
)
from pipy_harness.native.durable.codemode_discovery import CodemodeNamespace
from pipy_harness.native.durable.generation_tasks import nested_tool_input
from pipy_harness.native.durable.pending_tools import pending_namespaces
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import _Tool
from pipy_harness.native.durable.tool_recovery import committed

# -- the guest's ``tools`` ----------------------------------------------------------


def guest(pending=("mcp__docs", "mcp__docs__deep")):
    sent = []

    def run(name, args):
        sent.append((name, args))
        return name

    names = ("mcp__radius__members_list", "mcp__docs__list")
    return (
        prelude.Tools({n: n for n in names}, names, run, run, False, pending),
        sent,
    )


def test_a_pending_namespaces_tools_are_called_by_name_in_any_spelling():
    tools, sent = guest()
    assert [
        tools.mcp__docs__search({"q": 1}),
        tools.mcp__docs.search({"q": 2}),
        tools.mcp.docs.search({"q": 3}),
        # The namespace's name, the rest as written: the host matches it.
        tools.MCP.Docs.Search({"q": 4}),
        tools.MCP__Docs__Search({"q": 5}),
        # A tool already there wins, also spelled otherwise.
        tools.mcp.docs.List(),
        tools.MCP.Radius.members_list(),
        # The longest pending namespace, and names below a pending tool's.
        tools.mcp.docs.deep.x({"q": 6}),
        tools.mcp.docs.a.b({"q": 7}),
        tools["mcp"]["docs"]["search"].submit(q=8),
    ] == [
        *["mcp__docs__search"] * 3,
        *["mcp__docs__Search"] * 2,
        "mcp__docs__list",
        "mcp__radius__members_list",
        "mcp__docs__deep__x",
        "mcp__docs__a__b",
        "mcp__docs__search",
    ]
    assert [args for _, args in sent if args] == [{"q": n} for n in range(1, 9)]
    assert "mcp__docs__search" not in tools and "search" not in tools.mcp.docs
    assert tools.mcp__docs__deep({}) == "mcp__docs__deep"


def test_names_beside_a_pending_namespace_do_not_exist():
    tools, _ = guest(("mcp__docs", "other__deep"))
    with pytest.raises(TypeError, match="tools.other is a namespace, not a tool"):
        tools.other({})
    with pytest.raises(AttributeError, match="tools.other.shallow does not exist"):
        tools.other.shallow  # noqa: B018
    with pytest.raises(KeyError, match="tools.other.shallow does not exist"):
        tools.other["shallow"]
    with pytest.raises(AttributeError, match="tools.mcp__other__search does not exist"):
        tools.mcp__other__search  # noqa: B018
    with pytest.raises(AttributeError, match="tools.mcp__docs__search does not exist"):
        guest(())[0].mcp__docs__search  # noqa: B018


def test_the_longest_namespace_holds_a_name():
    names = ["mcp__docs", "mcp__docs__deep"]
    assert pending_namespace_of("mcp__docs__a", names) == "mcp__docs"
    assert pending_namespace_of("mcp__docs__deep__a", names) == "mcp__docs__deep"
    assert pending_namespace_of("mcp__docs", names) is None
    assert pending_namespace_of("mcp__docsy__a", names) is None


# -- the listing --------------------------------------------------------------------


def test_a_connecting_namespace_is_marked(tmp_path):
    listed = (tool_of(Echo(tmp_path, "mcp__docs__search")),)
    described = (
        CodemodeNamespace("blender", "mcp__blender__", "Blender"),
        CodemodeNamespace("docs", "mcp__docs__"),
    )
    pending = ("mcp__blender", "mcp__docs", "new")
    catalog = script_catalog(listed, described, pending)
    connecting = [n.name for n in catalog.namespaces if catalog.connecting(n)]
    # Pending with a tool already there: not marked. One nobody describes is
    # listed under its own name.
    assert connecting == ["blender", "new"]
    section = codemode_section(listed, catalog.namespaces, connecting=connecting)
    assert f"- blender ({PENDING_NOTE}): Blender" in section
    assert f"- new ({PENDING_NOTE})" in section and "\n- docs" in section
    assert answer_api(catalog, ["blender"]) == f"# blender ({PENDING_NOTE})"
    look = "look again in a later script, or call a tool by name"
    assert answer_api(catalog, [{"query": "echo"}]).endswith(
        f"# not searched, still connecting: blender, new; {look}"
    )


def test_an_extension_names_its_pending_namespaces():
    both = (
        Extension("a", pending_namespaces=("docs", "blender")),
        Extension("b", pending_namespaces=("docs",)),
    )
    assert pending_namespaces(both) == ("blender", "docs")
    for bad in (["docs"], ("",), (1,)):
        with pytest.raises(TypeError, match="pending_namespaces"):
            Registry().install(Extension("a", pending_namespaces=bad))


def test_the_input_keeps_a_namespace_its_name_is_under():
    made = {"id": "a/b", "name": "docs__x", "arguments": {}}
    value = {
        "kind": "nested",
        "parent": 3,
        "parentCallId": "a",
        "key": "b",
        "call": made,
    }
    assert nested_tool_input(value) == value
    assert nested_tool_input({**value, "namespace": "docs"})["namespace"] == "docs"
    for namespace in ("", None, "doc", "docs__x"):
        with pytest.raises(ValueError):
            nested_tool_input({**value, "namespace": namespace})


# -- the calls ----------------------------------------------------------------------


class LateRig(Rig):
    """The park tests' rig with the pending namespace ``docs``."""

    def hosted(self) -> ParkHost:
        self.seen: list[str] = []
        value: Registry = Registry()
        value.install(Extension("tools", tools=(tool_of(Echo(self.root)),)))
        value.install(Extension("docs", pending_namespaces=("docs",)))
        value.install(tool_hooks("names", beforeTool=self.note))
        value.install(
            codemode_extension(CodemodeToolOptions(paths=runtime_paths(self.root)))
        )
        return ParkHost(self.session, self.root, self.responses, value)

    def note(self, made, *_rest):
        if made.name != "codemode":
            self.seen.append(made.name)

    def docs(self, *names: str, pending: bool = True) -> None:
        """The namespace's extension anew, with these tools."""
        self.host.registry.install(
            Extension(
                "docs",
                tools=tuple(tool_of(Echo(self.root, name)) for name in names),
                pending_namespaces=("docs",) if pending else (),
            )
        )


@pytest.fixture(name="late")
def late_fixture(tmp_path, monkeypatch, observed):
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    rig = LateRig(tmp_path, open_sqlite_storage(path, mode="create"))
    yield rig
    rig.held.set()
    rig.session.close(timeout=10)


LATE = """\
def attempt(run):
    try:
        return run()
    except ToolError as error:
        return str(error)
"""


@needs_runtime
def test_a_script_waits_for_a_tool_and_learns_of_one_that_never_comes(late):
    # Spelled differently: it resolves once the tool is there.
    late.start(
        LATE + 'text([tools.Docs.Search({"v": "a"}),'
        " attempt(lambda: tools.docs__missing({}))])"
    )
    row = late.parked("c1")
    waiting = late.child("c1")
    assert waiting["input"]["call"]["name"] == "docs__Search"
    assert waiting["input"]["namespace"] == "docs"
    assert waiting["state"]["until"] <= waiting["startedAt"] + MINUTE + 1000
    assert row["state"].get("until") is None and late.seen == []
    late.docs("docs__search")
    late.parked("c2")
    late.docs("docs__search", pending=False)
    missing = (
        "Tool docs__missing is not available: docs has no such tool. "
        "Its tools: docs__search"
    )
    assert json.loads(late.output()) == ["echo a", missing]
    # Hooks see the call under the tool's name.
    assert late.seen == ["docs__search"]


@needs_runtime
def test_a_waiting_call_goes_on_in_the_next_process(late):
    late.start('text(tools.docs.Search({"v": "a"}))')
    late.parked("c1")
    until = late.child("c1")["state"]["until"]
    late.reopen()
    late.parked("c1")
    assert late.child("c1")["state"]["until"] == until
    late.docs("docs__search", "docs__other")
    assert late.output() == "echo a"


@needs_runtime
def test_a_namespace_still_connecting_after_a_minute_fails_the_call(late):
    late.start(LATE + "text(attempt(lambda: tools.docs.render({})))")
    late.parked("c1")
    late.host.offset += 61_000
    # Any registry change wakes the call to look again.
    late.host.registry.install(tool_hooks("other", beforeTool=lambda *_: None))
    assert late.output() == (
        "Tool docs__render is not available: docs is still connecting after a minute"
    )


@needs_runtime
def test_a_namespace_that_brings_no_tools_fails_the_call(late):
    late.start(LATE + "text(attempt(lambda: tools.docs.render({})))")
    late.parked("c1")
    late.docs(pending=False)
    assert late.output() == "Tool docs__render is not available: docs has no tools"


class Counted(Echo):
    """A tool with an output schema, whose value is not its text."""

    def __init__(self, root) -> None:
        super().__init__(root, "docs__count")
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
        self.definition = dataclasses.replace(self.definition, output_schema=schema)

    def invoke(self, request, context):
        result = super().invoke(request, context)
        return dataclasses.replace(result, structured_content={"n": 7})


class Named(Echo):
    """A tool that says what it acted on."""

    def subject(self, arguments, _outcome):
        return {"path": arguments["v"]}


@needs_runtime
def test_a_late_tools_subject_is_found_under_another_spelling(late):
    late.start('text(tools.docs.write_file({"v": "a.txt"}))')
    late.parked("c1")
    late.host.registry.install(
        Extension("docs", tools=(tool_of(Named(late.root, "docs__writeFile")),))
    )
    assert late.output() == "echo a.txt"
    (call,) = late.result().details["calls"]
    assert (call["name"], call["subject"]) == ("docs__write_file", {"path": "a.txt"})


@needs_runtime
def test_a_finished_late_call_reads_before_it_settles(late, monkeypatch):
    """Between its receipt and its settlement only the receipt names the tool
    of a call the script spelled otherwise."""
    reached, goes_on = threading.Event(), threading.Event()
    real = _Tool.settle

    async def settle(self, record, runtime, context):
        if record["input"].get("key") == "c1":
            reached.set()
            await asyncio.to_thread(goes_on.wait, 240)
        await real(self, record, runtime, context)

    monkeypatch.setattr(_Tool, "settle", settle)
    late.start('text(tools.docs.Search({"v": "a"}))')
    late.parked("c1")
    late.docs("docs__search")
    assert reached.wait(240)
    try:
        row = late.child("c1")
        assert row["state"]["checkpoint"]["phase"] == "settle"
        current = late.host.tool.support.to_tree()
        found = committed(late.session._owner.storage, row, current)
        assert found.disposition == "settle"
    finally:
        goes_on.set()
    assert late.output() == "echo a"


@needs_runtime
def test_a_late_tool_with_an_output_schema_answers_with_its_value(late):
    """Live and from the journal: the second call makes the script run again."""
    late.start(
        'n = tools.docs.count({"v": "a"})["n"]\ntext([n, tools.docs.search({"v": n})])'
    )
    late.parked("c1")
    counted = (tool_of(Counted(late.root)),)
    late.host.registry.install(
        Extension("docs", tools=counted, pending_namespaces=("docs",))
    )
    late.parked("c2")
    search = tool_of(Echo(late.root, "docs__search"))
    late.host.registry.install(Extension("docs", tools=(*counted, search)))
    assert json.loads(late.output()) == [7, "echo 7"]
