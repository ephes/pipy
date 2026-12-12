"""DE44x: the last system-state edges of the ordinary durable routes.

1. A startup ``--fork`` whose child binds an agent (extension or MCP tools)
   of a branch with system messages (a native tree the ordinary loop wrote
   with its prompt sections and tool declarations, or a store that copied
   one) no longer refuses (DE44q limit 6): the child adopts the copied
   system state as a migrated store's seed does (``legacy_seed.adopted``),
   is marked ``history_agent`` and sends what the ordinary loop sends on
   the same fork; an imported declaration the child's catalog does not
   offer as declared refuses ``imported_history`` before any store exists.
2. Reverse of a migrated session that ran with extension or MCP tools on a
   branch written before system messages (DE44r limit 5): the store no
   longer moves the agent's first system row ahead of the imported
   history (Pi ``leadWithSystem``), it stays where its entry stands, as the
   ordinary loop keeps a later system message on such a branch and as a
   native record can hold it; so the export is proven and the ordinary
   loop continues the exported tree with the request the store sent.

The workspace is ``test_host_agent``'s (``greet`` and the MCP server
``srv``); the ordinary oracle is the ordinary SDK on a copy of the tree
(``test_migrated_system_state``). SQLite evidence from fresh processes:
SIGKILL during the fork's creation and during reverse leaves the previous
state.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import Wire
from test_migrated_system_state import (
    IDENTITY,
    durable_turn,
    killed_at,
    legacy_branch,
    migrate,
    new_tree,
    ordinary_request,
    ordinary_turn,
    store_rows,
    system_messages,
    wire_view,
    workspace_of,
)
from test_migrated_system_state import root as system_root  # noqa: F401
from test_ordinary_extension_catalog import ENV, profile, run, stores, use_wire
from test_ordinary_extension_catalog import root as extension_root  # noqa: F401
from test_ordinary_sdk import Recording, record_requests

from pipy_harness import sdk
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentUserMessage,
)
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.mcp.options import McpOptions
from pipy_harness.native.session_routes import read_route
from pipy_harness.native.session_tree import NativeSessionTree

TESTS = Path(__file__).parent


@pytest.fixture
def root(system_root):  # noqa: F811
    return system_root


def header_and_rows(store: Path, root: Path) -> tuple[dict, list[dict]]:
    from test_legacy_seed import stored

    return stored(store, workspace_of(root).resolve())


def fork_cli(root: Path, monkeypatch, source: Path, prompt: str):
    """``pipy -p --fork <source> <prompt>`` under the durable policy with
    the extension and the MCP server; the child store and its requests."""
    before = set(stores(root))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        use_wire(root, patch, ())
        seen = record_requests(patch)
        code, streams = run(patch, root, "-p", "--fork", str(source), prompt)
    created = [path for path in stores(root) if path not in before]
    return code, streams, created, seen


def reopened(root: Path, monkeypatch, store: Path, prompt: str):
    """The ordinary SDK under ``1`` answers ``prompt`` on ``store``."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        seen = record_requests(patch)
        with sdk.open_product_session(
            workspace=workspace_of(root),
            session_path=store,
            provider=profile(root, Wire()),
            mcp=McpOptions(),
        ) as session:
            session.submit(prompt)
    return seen


class MidRecording(Recording):
    """An ordinary provider that takes system messages mid-conversation:
    the ordinary loop sends it the transcript's anchors."""

    supports_mid_convo_system_messages = True


def ordinary_anchors(root: Path, path: Path, prompt: str, *, copy: bool = True):
    """The ordinary loop's request to such a provider for ``prompt`` on
    ``path`` (on a copy unless ``copy`` is false)."""
    import shutil

    target = path
    if copy:
        target = root / "anchors" / path.name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, target)
    provider = MidRecording()
    with sdk.open_product_session(
        workspace=workspace_of(root),
        session_path=target,
        provider=provider,
        mcp=McpOptions(),
    ) as session:
        session.submit(prompt)
    if copy:
        shutil.rmtree(target.parent)
    (request,) = provider.requests
    return request


# -- DE44q limit 6: a startup --fork with an agent adopts the system state -------


@pytest.mark.parametrize("changed", [False, True], ids=["same", "instructions"])
def test_a_startup_fork_with_an_agent_sends_the_ordinary_loop_s_request(
    root, monkeypatch, changed
):
    instructions = workspace_of(root) / "AGENTS.md"
    instructions.write_text("Prefer long answers.\n")
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    if changed:
        # The ordinary loop on the fork patches only ``project_context``.
        instructions.write_text("Prefer short answers.\n")
    imported = [m for m in system_messages(path) if m is not None]
    assert len(imported) == 1 and imported[0].tools_added
    expected, declared = ordinary_request(root, path, "next")
    frozen = path.read_bytes()

    code, streams, created, seen = fork_cli(root, monkeypatch, path, "next")
    assert code == 0, streams.stderr
    (child,) = created
    (sent,) = seen
    assert wire_view(sent) == wire_view(expected)
    value, rows = header_and_rows(child, root)
    assert value["history_agent"] is True
    patches = [
        decode_canonical(row["model"][0]) for row in rows if row["kind"] == "pi.system"
    ]
    assert patches == [m for m in declared if m is not None]
    assert [a.message for a in sent.system_messages] == [*imported, *patches]
    assert path.read_bytes() == frozen
    # Reopened twice: the child keeps the adopted state and writes no row.
    for _ in range(2):
        (again,) = reopened(root, monkeypatch, child, "again")
        assert again.system_prompt == sent.system_prompt
        assert again.available_tools == sent.available_tools
    _, after = header_and_rows(child, root)
    assert [r for r in after if r["kind"] == "pi.system"] == [
        r for r in rows if r["kind"] == "pi.system"
    ]


@pytest.mark.parametrize("source", ["child", "migrated"])
def test_a_startup_fork_of_a_store_with_an_agent_sends_the_parent_s_request(
    root, monkeypatch, source
):
    """A store that copied the tree's system messages (an agent-bound
    child of the tree, or the migrated store, seeded): the agent-bound
    startup ``--fork`` sends what the parent sends with the same agent."""
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    if source == "child":
        code, streams, (parent,), _ = fork_cli(root, monkeypatch, path, "first")
        assert code == 0, streams.stderr
    else:
        assert migrate(root, "stage") == 0
        assert migrate(root, "activate") == 0
        durable_turn(root, path, "first", monkeypatch)
        route = read_route(IDENTITY)
        assert route is not None
        parent = Path(route.path)

    code, streams, created, seen = fork_cli(root, monkeypatch, parent, "next")
    assert code == 0, streams.stderr
    (child,) = created
    (forked,) = seen
    (expected,) = reopened(root, monkeypatch, parent, "next")
    assert replace(forked, session_id=None) == replace(expected, session_id=None)
    assert header_and_rows(child, root)[0]["history_agent"] is True


@pytest.mark.parametrize("change", ["declared", "removed"])
def test_an_imported_declaration_the_child_s_catalog_does_not_offer_refuses(
    root, change
):
    """As a stage refuses ``imported_tools``: the agent cannot remove an
    imported declaration its binding does not authorize, and its request
    hides an imported removal of a tool its catalog does not offer, which
    the ordinary loop keeps (review round 1)."""
    from test_durable_migrate_cli import in_bucket

    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.product_values import IMPORTED_TOOLS
    from pipy_harness.native.durable.registry import Registry
    from pipy_harness.native.session_children import publish_startup
    from pipy_harness.native.session_selection import select_session, session_request

    gone = AgentToolDeclaration("gone", "Removed since", '{"type":"object"}')
    workspace = workspace_of(root)
    tree = NativeSessionTree.create(workspace, session_id=IDENTITY)
    if change == "declared":
        tree.append_message(AgentSystemMessage(tools_added=(gone,)))
    else:
        tree.append_message(AgentSystemMessage(sections=(("policy", "Be careful."),)))
        tree.append_message(AgentSystemMessage(tools_removed=("gone",)))
    tree.append_message(AgentUserMessage(ProductContent("hi")))
    tree.append_message(AgentAssistantMessage(ProductContent("hello")))
    assert tree.path is not None
    path = in_bucket(tree.path, workspace)
    tree.close_writer()
    child = select_session(workspace, session_request(fork=str(path)), durable=True)
    assert child.path is not None
    with pytest.raises(sdk.DurableProductError) as refused:
        publish_startup(
            child, profile(root, Wire()), "", None, {}, AgentSource(Registry())
        )
    assert refused.value.code == "imported_history"
    assert refused.value.reason == IMPORTED_TOOLS
    assert not child.path.exists()


FORK_CHILD = """
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_ordinary_extension_catalog import profile, run
from pipy_harness import headless_durable
from pipy_harness.native import session_discovery as discovery
import pytest
root, source, cut = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
headless_durable.headless_profile = lambda *_a, **_k: profile(root, Wire())
def stop():
    # The CLI's streams replace ``sys.stdout``: signal on the descriptor.
    os.write(1, b"ready\\n")
    threading.Event().wait(60)
    raise AssertionError("SIGKILL was not delivered")
rename = discovery.rename_no_replace
def publish(staged, final):
    if cut == 'before': stop()
    rename(staged, final)
    if cut == 'after': stop()
discovery.rename_no_replace = publish
with pytest.MonkeyPatch.context() as patch:
    run(patch, root, "-p", "--fork", source, "next")
raise AssertionError("the publication was not reached")
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_a_kill_during_an_agent_bound_fork_leaves_no_child_or_a_complete_one(
    root, monkeypatch, cut
):
    path = new_tree(root)
    ordinary_turn(root, path, "hello")
    frozen = path.read_bytes()
    process = subprocess.Popen(
        [sys.executable, "-c", FORK_CHILD, str(TESTS), str(root), str(path), cut],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, ENV: "1"},
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline() == "ready\n"
    finally:
        process.send_signal(signal.SIGKILL)
        process.wait(timeout=30)
    assert process.returncode == -signal.SIGKILL
    assert path.read_bytes() == frozen
    from pipy_harness.native.session_discovery import discover_sessions

    # A private stage left by the cut is not a session.
    created = [row.path for row in discover_sessions(path.parent) if row.path != path]
    if cut == "before":
        assert created == []
        return
    (child,) = created
    expected, _ = ordinary_request(root, path, "next")
    (sent,) = reopened(root, monkeypatch, child, "next")
    assert wire_view(sent) == wire_view(expected)
    assert header_and_rows(child, root)[0]["history_agent"] is True


# -- DE44r limit 5: reverse after extension use of a branch without system state --


def test_the_agent_s_first_row_stays_where_the_ordinary_loop_keeps_it(
    root, monkeypatch
):
    """On a branch written before system messages the store keeps its
    agent's first row after the imported history (no Pi lead), so a
    provider without mid-conversation system messages is sent the ordinary
    loop's request and one with them a later system message, as the
    ordinary loop sends it (after the turn's prompt: DE44r limit 2)."""
    path = legacy_branch(root)
    expected, declared = ordinary_request(root, path, "after")
    (first,) = [m for m in declared if m is not None]
    oracle = ordinary_anchors(root, path, "after")
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (sent,) = durable_turn(root, path, "after", monkeypatch)
    assert wire_view(sent) == wire_view(expected)
    ((position, message),) = [(a.position, a.message) for a in sent.system_messages]
    assert message == first
    assert position == 3
    assert [(a.position, a.message) for a in oracle.system_messages] == [(2, first)]


@pytest.mark.parametrize("calls", [False, True], ids=["answer", "tool_calls"])
def test_reverse_of_a_branch_without_system_state_continues_the_ordinary_loop(
    root, monkeypatch, calls
):
    from test_host_agent import greeted, server_calls
    from tool_support import CountedWire

    path = legacy_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    wire = CountedWire(root, ("greet", "mcp__srv__echo") if calls else ())
    sent = durable_turn(root, path, "after", monkeypatch, wire)
    if calls:
        assert len(sent) == 2 and greeted(root) == [{"x": 1}]
        assert [name for name, _ in server_calls(root)] == ["echo"]

    assert migrate(root, "reverse") == 0
    route = read_route(IDENTITY)
    assert route is not None and route.store == "jsonl"
    exported = path.read_bytes()
    assert exported.startswith(frozen) and exported != frozen
    # The agent's row is a native system message after the turn's prompt;
    # the ordinary loop continues with the store's last request and its
    # answer, and declares nothing new.
    before = len(system_messages(path))
    assert [m for m in system_messages(path) if m is not None] == [
        a.message for a in sent[-1].system_messages
    ]
    after = ordinary_anchors(root, path, "again", copy=False)
    assert [m for m in system_messages(path)[before:] if m is not None] == []
    last = wire_view(sent[-1])
    view = wire_view(after)
    assert view["prompt"] == last["prompt"] and view["tools"] == last["tools"]
    assert view["messages"][: len(last["messages"])] == last["messages"]
    assert len(view["messages"]) == len(last["messages"]) + 2
    # The anchors too (what a provider with mid-conversation system
    # messages is sent): the store's, in place.
    assert [(a.position, a.message) for a in after.system_messages] == [
        (a.position, a.message) for a in sent[-1].system_messages
    ]


def test_memory_and_sqlite_export_a_branch_without_system_state_alike(
    root, monkeypatch
):
    from test_legacy_reverse_export import memory_copy

    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.legacy_export import export_store

    path = legacy_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    durable_turn(root, path, "after", monkeypatch)
    route = read_route(IDENTITY)
    assert route is not None
    store = Path(route.path)
    workspace = workspace_of(root).resolve()
    assert [row["kind"] for row in store_rows(root)].count("pi.system") == 1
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
    assert from_sqlite.raw.startswith(frozen) and from_memory.raw.startswith(frozen)
    assert from_sqlite.entries == from_memory.entries == 3


@pytest.mark.parametrize("cut", ["after_export_rename", "before_reverse_route_rename"])
def test_process_death_during_reverse_of_a_branch_without_system_state(
    root, monkeypatch, cut
):
    path = legacy_branch(root)
    frozen = path.read_bytes()
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    durable_turn(root, path, "after", monkeypatch)
    killed_at(root, cut, "reverse")
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    assert path.read_bytes().startswith(frozen)
    assert migrate(root, "reverse") == 0
    route = read_route(IDENTITY)
    assert route is not None and route.store == "jsonl"
    exported = path.read_bytes()
    assert exported.startswith(frozen) and exported != frozen


def import_user_only(root: Path) -> Path:
    """A branch holding a single prompt, written before system messages."""
    tree = NativeSessionTree.create(workspace_of(root), session_id=IDENTITY)
    tree.append_message(AgentUserMessage(ProductContent("legacy question")))
    assert tree.path is not None
    path = tree.path
    tree.close_writer()
    return path


def test_children_keep_the_imported_order_of_their_parent(root, monkeypatch):
    """Review round 1: a migrated branch with only a prompt before the
    first durable turn keeps the agent's first row in place (no system
    message moves ahead of imported history); a clone, and a clone of the
    clone, copy that order and keep it, so they send the parent's request
    (before, Pi's user-only rule moved the row in the child and the proof
    refused ``not_supported``)."""
    path = import_user_only(root)
    assert migrate(root, "stage") == 0
    assert migrate(root, "activate") == 0
    (first,) = durable_turn(root, path, "after", monkeypatch)
    assert [a.position for a in first.system_messages] == [2]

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
        with lifetime(child.active.session_path) as session:
            grandchild = session.clone()
            assert grandchild.refusal is None
        with lifetime(path) as session:
            session.submit("next")
        parent = seen[-1]
        for store in (child.active.session_path, grandchild.active.session_path):
            with lifetime(store) as session:
                session.submit("next")
            assert replace(seen[-1], session_id=None) == replace(
                parent, session_id=None
            )
    assert [a.position for a in parent.system_messages] == [2]


def test_a_built_in_stage_refuses_an_unoffered_removal(root, capsys):
    """Review round 2: with only the built-in tools the reopen still binds
    the history agent (the branch carries system messages), whose request
    hides an imported removal of a tool it does not offer; so the default
    stage checks adoption too and refuses by name. ``--no-tools`` keeps
    its exception and stages."""
    from test_migrated_system_state import drop_tools

    drop_tools(root)
    tree = NativeSessionTree.create(workspace_of(root), session_id=IDENTITY)
    tree.append_message(AgentSystemMessage(sections=(("policy", "Be careful."),)))
    tree.append_message(AgentSystemMessage(tools_removed=("ghost",)))
    tree.append_message(AgentUserMessage(ProductContent("hi")))
    tree.append_message(AgentAssistantMessage(ProductContent("hello")))
    tree.close_writer()
    capsys.readouterr()
    assert migrate(root, "stage") == 1
    err = capsys.readouterr().err
    assert "imported_tools" in err and "'ghost'" in err
    assert read_route(IDENTITY) is None
    assert migrate(root, "stage", "--no-tools") == 0
