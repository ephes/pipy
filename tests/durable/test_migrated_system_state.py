"""DE44r: imported system state and the agent's system rows.

A native tree the ordinary loop wrote records its prompt sections and tool
declarations as system messages. Under ``PIPY_DURABLE_DEFAULT=1`` a session
migrated with extension or MCP tools continues with the ordinary catalog's
agent (DE44l), whose prompt sections are the ordinary sections by name
(``preamble``, ``tools``, ..., ``cwd`` and the ``<mcp_servers>`` section):

* staging such a branch no longer refuses; the seeded agent adopts the
  imported sections and declarations, so its first request is the one the
  ordinary loop sends on the same tree, and it writes no system row when
  nothing changed, as the ordinary loop declares nothing then;
* an imported declaration the bound catalog does not offer as declared
  refuses the stage by name (``imported_tools``) before any store exists;
* an open without extension or MCP tools continues with the agent, which
  removes the imported declarations the workspace no longer offers;
* reverse after extension and MCP use exports the agent's system rows as
  native system messages where their entries stand, and the ordinary loop
  continues the exported tree with the request the store sent and without
  declaring anything new; on a branch without system messages the store
  leads with the agent's first row, which no native record can, so
  reverse refuses there.

The workspace is ``test_host_agent``'s: a global extension ``greet`` and the
fake stdio MCP server ``srv``. The ordinary oracle is the ordinary SDK
(``PIPY_DURABLE_DEFAULT`` unset) on a copy of the same tree. SQLite evidence
from fresh processes: SIGKILL during stage, activation and reverse leaves
a complete route (the tree before the activation's route rename, the
store after it and during reverse).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from generation_support import Wire
from test_ordinary_extension_catalog import ENV, profile
from test_ordinary_extension_catalog import root as extension_root  # noqa: F401
from test_ordinary_sdk import Recording, record_requests
from tool_support import CountedWire

from pipy_harness import durable_cli, sdk
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentUserMessage,
)
from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.mcp.options import McpOptions
from pipy_harness.native.session_routes import read_route
from pipy_harness.native.session_tree import MessageEntry, NativeSessionTree

TESTS = Path(__file__).parent
IDENTITY = "de44r-session"


@pytest.fixture
def root(extension_root, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(extension_root / "state"))
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda *_a: profile(extension_root, Wire())
    )
    return extension_root


def workspace_of(root: Path) -> Path:
    return root / "work"


def new_tree(root: Path) -> Path:
    tree = NativeSessionTree.create(workspace_of(root), session_id=IDENTITY)
    assert tree.path is not None
    path = tree.path
    tree.close_writer()
    return path


def ordinary_turn(root: Path, path: Path, prompt: str) -> Recording:
    """The ordinary loop (the ordinary SDK under the legacy policy) answers
    ``prompt`` on the tree with the extension and the MCP server."""
    provider = Recording()
    with sdk.open_product_session(
        workspace=workspace_of(root),
        session_path=path,
        provider=provider,
        mcp=McpOptions(),
    ) as session:
        session.submit(prompt)
    return provider


def ordinary_request(root: Path, path: Path, prompt: str):
    """What the ordinary loop sends on a copy of ``path`` for ``prompt``,
    and the system messages it records for that turn."""
    copy = root / "oracle" / path.name
    copy.parent.mkdir(exist_ok=True)
    shutil.copyfile(path, copy)
    before = len(NativeSessionTree.open(copy, persist=False).entries)
    (request,) = ordinary_turn(root, copy, prompt).requests
    recorded = system_messages(copy)[before:]
    shutil.rmtree(copy.parent)
    return request, recorded


def system_messages(path: Path) -> list:
    """Every entry's system message, ``None`` for other entries."""
    tree = NativeSessionTree.open(path, persist=False)
    return [
        e.message
        if isinstance(e, MessageEntry) and isinstance(e.message, AgentSystemMessage)
        else None
        for e in tree.entries
    ]


def migrate(root: Path, action: str, *extra: str) -> int:
    argv = ["migrate", action, "--session", IDENTITY]
    argv += ["--workspace", str(workspace_of(root))]
    if action == "stage":
        argv += ["--provider", "openai", "--model", "gpt-test", *extra]
    return durable_cli.durable_main(argv)


def durable_turn(root: Path, path: Path, prompt: str, monkeypatch, wire=None):
    """The ordinary SDK under ``1`` answers ``prompt`` through the tree's
    path (the route selects the store); the requests the generation sent."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        seen = record_requests(patch)
        with sdk.open_product_session(
            workspace=workspace_of(root),
            session_path=path,
            provider=profile(root, wire or Wire()),
            mcp=McpOptions(),
        ) as session:
            session.submit(prompt)
    return seen


def wire_view(request) -> dict:
    """What a provider without mid-conversation system messages sends: the
    prompt, the messages and the declarations."""
    from pipy_harness.native.agent.messages import provider_replay_messages
    from pipy_harness.native.legacy_export import _native

    # Structured content (an MCP result's) is never sent; the native file
    # does not keep it (DE44l).
    return {
        "prompt": request.system_prompt,
        "messages": [
            encode_canonical(_native(m))
            for m in provider_replay_messages(request.messages)
        ],
        "tools": [tool_declaration(t) for t in request.available_tools],
    }


def store_rows(root: Path) -> list[dict]:
    from test_legacy_seed import stored

    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    _, rows = stored(Path(route.path), workspace_of(root).resolve())
    return rows


# -- DE44l limit 7: the seeded agent adopts the imported system state -------------


def test_a_branch_the_ordinary_loop_wrote_stages_with_its_tools_and_continues(
    root, monkeypatch
):
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    imported = [m for m in system_messages(path) if m is not None]
    assert len(imported) == 1 and imported[0].tools_added
    expected, declared = ordinary_request(root, path, "next")
    # The ordinary loop declares nothing new on its own tree.
    assert declared and all(m is None for m in declared)
    frozen = path.read_bytes()

    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "next", monkeypatch)
    assert wire_view(sent) == wire_view(expected)
    # The agent adopted the imported sections and declarations: no system
    # row of its own, the imported anchors alone.
    kinds = [row["kind"] for row in store_rows(root)]
    assert "pi.system" not in kinds
    assert [a.message for a in sent.system_messages] == imported
    assert path.read_bytes() == frozen


def test_a_changed_section_is_patched_by_name_as_the_ordinary_loop_does(
    root, monkeypatch
):
    instructions = workspace_of(root) / "AGENTS.md"
    instructions.write_text("Prefer long answers.\n")
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    # The project instructions changed after the branch was written: the
    # ordinary loop patches only its ``project_context`` section.
    instructions.write_text("Prefer short answers.\n")
    expected, declared = ordinary_request(root, path, "next")
    (patch,) = [m for m in declared if m is not None]
    assert [key for key, _ in patch.sections] == ["project_context"]
    assert not patch.tools_added and not patch.tools_removed

    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "next", monkeypatch)
    assert wire_view(sent) == wire_view(expected)
    rows = [row for row in store_rows(root) if row["kind"] == "pi.system"]
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    assert [decode_canonical(row["model"][0]) for row in rows] == [patch]


def test_an_imported_declaration_the_catalog_does_not_offer_refuses_the_stage(
    root, capsys
):
    gone = AgentToolDeclaration("gone", "Removed since", '{"type":"object"}')
    tree = NativeSessionTree.create(workspace_of(root), session_id=IDENTITY)
    tree.append_message(AgentSystemMessage(tools_added=(gone,)))
    tree.append_message(AgentUserMessage(ProductContent("hi")))
    tree.append_message(AgentAssistantMessage(ProductContent("hello")))
    assert tree.path is not None
    path = tree.path
    tree.close_writer()
    capsys.readouterr()
    assert migrate(root, "stage") == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("Durable migration refused: unsupported: imported_tools")
    assert "gone" in err
    assert not list(path.parent.glob("*.sqlite")) and read_route(IDENTITY) is None


# -- DE44l limit 3: reverse after extension and MCP use ---------------------------


def legacy_branch(root: Path) -> Path:
    """A branch written before system messages existed."""
    tree = NativeSessionTree.create(workspace_of(root), session_id=IDENTITY)
    tree.append_message(AgentUserMessage(ProductContent("legacy question")))
    tree.append_message(AgentAssistantMessage(ProductContent("legacy answer")))
    assert tree.path is not None
    path = tree.path
    tree.close_writer()
    return path


def ordinary_branch(root: Path) -> Path:
    """A branch the ordinary loop wrote with the extension and the server;
    the project instructions change after it, so the agent's first
    durable run writes a ``project_context`` patch row."""
    instructions = workspace_of(root) / "AGENTS.md"
    instructions.write_text("Prefer long answers.\n")
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    instructions.write_text("Prefer short answers.\n")
    return path


def drop_tools(root: Path) -> None:
    """Remove the global extension and the MCP server from the workspace."""
    config = root / "PIPY_CONFIG_HOME"
    (config / "extensions" / "greet.py").unlink()
    (config / "mcp.json").unlink()


def test_reverse_after_extension_and_mcp_calls_continues_the_ordinary_loop(
    root, monkeypatch
):
    from test_host_agent import greeted, server_calls

    path = ordinary_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    wire = CountedWire(root, ("greet", "mcp__srv__echo"))
    sent = durable_turn(root, path, "after", monkeypatch, wire)
    assert len(sent) == 2 and greeted(root) == [{"x": 1}]
    assert [name for name, _ in server_calls(root)] == ["echo"]

    assert migrate(root, "reverse") == 0
    route = read_route(IDENTITY)
    assert route is not None and route.store == "jsonl"
    exported = path.read_bytes()
    assert exported.startswith(frozen) and exported != frozen
    # The ordinary loop continues the exported tree with the request the
    # store sent last, followed by its answer and the new prompt, and
    # declares nothing new (the agent's rows carry the ordinary sections).
    before = len(system_messages(path))
    (after,) = ordinary_turn(root, path, "again").requests
    assert [m for m in system_messages(path)[before:] if m is not None] == []
    last = wire_view(sent[-1])
    view = wire_view(after)
    assert view["prompt"] == last["prompt"] and view["tools"] == last["tools"]
    assert view["messages"][: len(last["messages"])] == last["messages"]
    assert len(view["messages"]) == len(last["messages"]) + 2


def test_memory_and_sqlite_export_the_agents_rows_alike(root, monkeypatch):
    from test_legacy_reverse_export import memory_copy
    from test_legacy_seed import stored

    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.legacy_export import export_store

    path = ordinary_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    durable_turn(root, path, "after", monkeypatch)
    route = read_route(IDENTITY)
    assert route is not None
    store = Path(route.path)
    workspace = workspace_of(root).resolve()
    _, rows = stored(store, workspace)
    assert [row["kind"] for row in rows].count("pi.system") == 1
    storage = open_sqlite_storage(
        str(store), mode="open", schema_policy="validate_current"
    )
    try:
        from_sqlite = export_store(storage, header(storage, store, workspace), frozen)
    finally:
        storage.close()
    session, memory, value = memory_copy(store, workspace)
    try:
        from_memory = export_store(memory, value, frozen)
    finally:
        session.close(timeout=10)
    assert from_sqlite.entries == from_memory.entries == len(rows) - 1

    def messages(raw: bytes) -> list:
        tree = NativeSessionTree(
            header=NativeSessionTree.open(path, persist=False).header,
            path=None,
            persist=False,
        )
        from pipy_harness.native.session_tree import _decode_file_entries_strict

        _, entries = _decode_file_entries_strict(raw.decode())
        tree._load_entries(entries)
        return [repr(e.message) for e in tree.entries if isinstance(e, MessageEntry)]

    assert messages(from_sqlite.raw) == messages(from_memory.raw)
    system = [m for m in messages(from_sqlite.raw) if "AgentSystemMessage" in m]
    assert len(system) == 2 and "'project_context'" in system[-1]


def test_reverse_refuses_the_agents_leading_row_on_a_branch_without_system_state(
    root, monkeypatch, capsys
):
    """A branch written before system messages existed: the store leads its
    agent's first system row (Pi ``leadWithSystem``), which no native record
    can: a provider keeping later system messages in place would be sent
    another request, so reverse refuses and the store stays selected."""
    path = legacy_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "after", monkeypatch)
    assert sent.system_messages and sent.system_messages[0].position == 0
    capsys.readouterr()
    assert migrate(root, "reverse") == 1
    _, err = capsys.readouterr()
    assert "another request" in err
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    assert path.read_bytes() == frozen


@pytest.mark.parametrize("adopted", [True, False], ids=["after_run", "before_seed"])
def test_tools_removed_from_the_workspace_are_removed_by_the_agent(
    root, monkeypatch, adopted
):
    """An open without the extension and the server still continues with
    the agent when the history holds imported system messages, also after
    an adopting run that wrote no system row, or before the seed: it
    removes their imported declarations (as the ordinary loop does)."""
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    if adopted:
        durable_turn(root, path, "first", monkeypatch)
        assert "pi.system" not in [row["kind"] for row in store_rows(root)]
    drop_tools(root)
    (sent,) = durable_turn(root, path, "second", monkeypatch)
    names = [tool.name for tool in sent.available_tools]
    assert "greet" not in names and "mcp__srv__echo" not in names
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    (row,) = [row for row in store_rows(root) if row["kind"] == "pi.system"]
    removed = decode_canonical(row["model"][0]).tools_removed
    assert {"greet", "mcp__srv__echo"} <= set(removed)


def test_a_tool_the_branch_removed_and_the_catalog_offers_again(root, monkeypatch):
    """The branch declared ``greet`` and removed it; staged after it came
    back, the agent declares it again as the ordinary loop does."""
    extension = root / "PIPY_CONFIG_HOME" / "extensions" / "greet.py"
    source = extension.read_text()
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    extension.unlink()
    ordinary_turn(root, path, "without")
    (removal,) = [m for m in system_messages(path) if m is not None][1:]
    assert removal.tools_removed == ("greet",)
    extension.write_text(source)
    expected, _ = ordinary_request(root, path, "back")

    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "back", monkeypatch)
    assert wire_view(sent) == wire_view(expected)


@pytest.mark.parametrize("seeded", [False, True], ids=["draft", "seed_entry"])
def test_a_clone_adopts_what_its_parent_adopts(root, monkeypatch, seeded):
    """The branch of the previous test, whose replay lacks ``greet``: the
    parent's seed adopts the imported declarations (the agent declares
    ``greet`` again), so its clone's proof does too, before the seed is
    written and after, and the clone sends the parent's request."""
    from dataclasses import replace

    extension = root / "PIPY_CONFIG_HOME" / "extensions" / "greet.py"
    source = extension.read_text()
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    extension.unlink()
    ordinary_turn(root, path, "without")
    extension.write_text(source)
    expected, _ = ordinary_request(root, path, "back")
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    if seeded:
        durable_turn(root, path, "first", monkeypatch)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        seen = record_requests(patch)

        def lifetime(session_path: Path) -> sdk.ProductSession:
            return sdk.open_product_session(
                workspace=workspace_of(root),
                session_path=session_path,
                provider=profile(root, Wire()),
                mcp=McpOptions(),
            )

        with lifetime(path) as session:
            child = session.clone()
            assert child.refusal is None
        with lifetime(path) as session:
            session.submit("back")
        parent = seen[-1]
        with lifetime(child.active.session_path) as session:
            session.submit("back")
    if not seeded:
        assert wire_view(parent) == wire_view(expected)
    assert "greet" in [tool.name for tool in parent.available_tools]
    assert replace(seen[-1], session_id=None) == replace(parent, session_id=None)


def fork_entry(root: Path, text: str) -> str:
    """The store's fork point at the user message ``text``."""
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.session_children import fork_points

    route = read_route(IDENTITY)
    assert route is not None
    storage = open_sqlite_storage(
        route.path, mode="open", schema_policy="validate_current"
    )
    try:
        value = header(storage, Path(route.path), workspace_of(root).resolve())
        (key,) = [
            k for k, _, t in fork_points(storage, value["conversation"]) if t == text
        ]
    finally:
        storage.close()
    return str(key)


@pytest.mark.parametrize("child", ["clone", "rebound", "grandchild", "fork"])
def test_a_child_after_the_catalog_dropped_imported_tools(root, monkeypatch, child):
    """The imported branch declares ``greet`` and the MCP tool; an open
    without them rebinds the catalog, and the agent's next run removes
    them (its request hides them, ``project_history``). A child's proof
    hides them as well: a clone after that run (``clone``), right after
    the rebind (``rebound``), a clone of that clone (``grandchild``) and a
    fork before the removal (``fork``) are published, and a clone sends
    the parent's request."""
    from dataclasses import replace

    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    durable_turn(root, path, "first", monkeypatch)
    drop_tools(root)
    if child != "rebound":
        durable_turn(root, path, "second", monkeypatch)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        seen = record_requests(patch)

        def lifetime(session_path: Path) -> sdk.ProductSession:
            return sdk.open_product_session(
                workspace=workspace_of(root),
                session_path=session_path,
                provider=profile(root, Wire()),
            )

        entry = fork_entry(root, "first") if child == "fork" else None
        with lifetime(path) as session:
            if entry is not None:
                made = session.fork(entry)
            else:
                made = session.clone()
            assert made.refusal is None
        target = made.active.session_path
        if child == "grandchild":
            with lifetime(target) as session:
                made = session.clone()
                assert made.refusal is None
            target = made.active.session_path
        with lifetime(target) as session:
            session.submit("third")
        sent = seen[-1]
        if child != "fork":
            with lifetime(path) as session:
                session.submit("third")
            assert replace(seen[-1], session_id=None) == replace(sent, session_id=None)
    assert "greet" not in [tool.name for tool in sent.available_tools]
    assert "greet" in sent.hidden_tool_names


def test_reverse_after_tools_were_removed_from_the_store(root, monkeypatch, capsys):
    """An imported declaration a later catalog dropped: the agent's request
    hides it (``project_history``), the native tree would keep it and its
    removal, which a provider with native tool changes sends, so reverse
    refuses. With the tools back the declarations are authorized again
    and reverse completes."""
    config = root / "PIPY_CONFIG_HOME"
    saved = {
        name: (config / name).read_bytes()
        for name in ("extensions/greet.py", "mcp.json")
    }
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    durable_turn(root, path, "first", monkeypatch)
    drop_tools(root)
    durable_turn(root, path, "second", monkeypatch)
    capsys.readouterr()
    assert migrate(root, "reverse") == 1
    assert "another request" in capsys.readouterr().err
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    for name, data in saved.items():
        (config / name).write_bytes(data)
    durable_turn(root, path, "third", monkeypatch)
    assert migrate(root, "reverse") == 0
    route = read_route(IDENTITY)
    assert route is not None and route.store == "jsonl"
    before = len(system_messages(path))
    ordinary_turn(root, path, "again")
    assert [m for m in system_messages(path)[before:] if m is not None] == []


def test_reverse_refuses_a_removal_the_agents_request_hides(root, monkeypatch, capsys):
    """An imported removal of a tool the active history never declared:
    the agent's request hides it (``project_history``), the native tree
    keeps it for a provider with native tool changes, so reverse refuses."""
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    tree = NativeSessionTree.open(path)
    tree.append_message(AgentSystemMessage(tools_removed=("ghost",)))
    tree.close_writer()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "first", monkeypatch)
    assert "ghost" in sent.hidden_tool_names
    capsys.readouterr()
    assert migrate(root, "reverse") == 1
    assert "another request" in capsys.readouterr().err
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"


def test_an_imported_tool_name_is_escaped_in_the_refusal(root, capsys):
    gone = AgentToolDeclaration("gone\x1b[2J\nforged", "Gone", '{"type":"object"}')
    tree = NativeSessionTree.create(workspace_of(root), session_id=IDENTITY)
    tree.append_message(AgentSystemMessage(tools_added=(gone,)))
    tree.append_message(AgentUserMessage(ProductContent("hi")))
    tree.append_message(AgentAssistantMessage(ProductContent("hello")))
    tree.close_writer()
    capsys.readouterr()
    assert migrate(root, "stage") == 1
    _, err = capsys.readouterr()
    assert "\x1b" not in err and err.count("\n") == 1
    assert "'gone\\x1b[2J\\nforged'" in err


# -- process death during stage, activation and reverse ----------------------------

CHILD = """
import sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_ordinary_extension_catalog import profile
from pipy_harness import durable_cli
import pipy_harness.native.session_migration as migration
import pipy_harness.native.session_routes as routes
cut, root, argv = sys.argv[2], Path(sys.argv[3]), sys.argv[4:]
durable_cli.build_profile = lambda *_a: profile(root, Wire())
def hold(*args):
    print("ready", flush=True)
    threading.Event().wait(60)
    raise AssertionError("SIGKILL was not delivered")
def after(real):
    def run(*args):
        real(*args)
        hold()
    return run
if cut == "before_stage_publish":
    migration._publish = hold
elif cut == "after_stage_publish":
    migration._publish = after(migration._publish)
elif cut in ("before_route_rename", "before_reverse_route_rename"):
    routes._replace = hold
elif cut == "after_route_rename":
    routes._replace = after(routes._replace)
elif cut == "after_export_rename":
    migration._install_tree = after(migration._install_tree)
sys.exit(durable_cli.durable_main(["migrate", *argv]))
"""


def killed_at(root: Path, cut: str, action: str) -> None:
    argv = [action, "--session", IDENTITY, "--workspace", str(workspace_of(root))]
    if action == "stage":
        argv += ["--provider", "openai", "--model", "gpt-test"]
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(TESTS), cut, str(root), *argv],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "ready\n"
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL


@pytest.mark.parametrize(
    "cut",
    [
        "before_stage_publish",
        "after_stage_publish",
        "before_route_rename",
        "after_route_rename",
    ],
)
def test_process_death_during_stage_and_activation(root, monkeypatch, cut):
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    frozen = path.read_bytes()
    stage = cut.endswith("stage_publish")
    if not stage:
        assert migrate(root, "stage") == 0
    killed_at(root, cut, "stage" if stage else "activate")
    assert path.read_bytes() == frozen
    route = read_route(IDENTITY)
    if cut == "after_route_rename":
        assert route is not None and route.store == "sqlite"
    else:
        # The tree stays selected and the ordinary loop still writes it.
        assert route is None
        NativeSessionTree.open(path).close_writer()
        if cut == "before_stage_publish":
            assert migrate(root, "stage") == 0
        assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "next", monkeypatch)
    assert "pi.system" not in [row["kind"] for row in store_rows(root)]
    assert sent.system_messages


@pytest.mark.parametrize("cut", ["after_export_rename", "before_reverse_route_rename"])
def test_process_death_during_reverse_keeps_the_store_selected(root, monkeypatch, cut):
    path = ordinary_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    durable_turn(root, path, "after", monkeypatch)
    killed_at(root, cut, "reverse")
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    exported = path.read_bytes()
    assert exported.startswith(frozen)
    assert migrate(root, "reverse") == 0
    route = read_route(IDENTITY)
    assert route is not None and route.store == "jsonl"
    assert path.read_bytes().startswith(frozen) and path.read_bytes() != frozen


# -- the ordinary sections of a composed prompt -----------------------------------


@pytest.mark.parametrize(
    "template",
    [
        {},
        {"addendum": "Also this.", "project_context": "<x>\n</x>\n\n<tools>\nno"},
        {"custom_preamble": "Custom.\n\n<rules>\nnot a section"},
        {"custom_preamble": "Custom.", "resume": "Resumed."},
    ],
    ids=["default", "context", "custom", "resume"],
)
def test_a_composed_prompt_splits_into_the_ordinary_sections(template):
    from pipy_harness.native.system_prompt_sections import (
        SystemPromptTemplate,
        render_system_prompt,
    )
    from pipy_harness.ordinary_catalog import ordinary_sections

    sections = SystemPromptTemplate(cwd="/work", **template).sections(
        ("read", "bash", "edit")
    )
    prompt = render_system_prompt(sections)
    assert ordinary_sections(prompt) == sections


def test_a_prompt_the_ordinary_loop_did_not_compose_is_one_preamble():
    from pipy_harness.ordinary_catalog import ordinary_sections

    assert ordinary_sections("Plain.\n\n<cwd>\nunclosed") == (
        ("preamble", "Plain.\n\n<cwd>\nunclosed"),
    )
    assert ordinary_sections("") == ()
    # Out of the ordinary order: not a split the ordinary loop renders.
    assert ordinary_sections("P.\n\n<cwd>\n/w\n</cwd>\n\n<tools>\nt\n</tools>") == (
        ("preamble", "P.\n\n<cwd>\n/w\n</cwd>"),
        ("tools", "<tools>\nt\n</tools>"),
    )
