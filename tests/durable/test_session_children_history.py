"""DE44q: children of every ordinary history, and RPC ``get_tree``.

A child of an ordinary session (fork, clone, startup ``--fork``) starts with
its parent's context at the fork point, as a Pi durable 1.5.0 fork does
(``harness-context.test.ts``: "reads the context as of an earlier entry, as
a fork at that entry starts", "synthesizes missing tool results after a
fork"): tool calls with their results, a compaction's summary and the
entries it keeps, a migrated store's imported history with its summary, an
agent's prompt-section rows. Its first request is the parent's request for
the same input. A JSONL source's labels are display state of that file and
are not copied. No task, receipt, usage or queued input is copied. RPC
``get_tree`` and ``get_entries`` answer Pi's session-tree shape over the
listed messages. Memory, SQLite and reopened SQLite; SIGKILL during a
child's creation leaves no child or a complete one.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from compaction_task_support import MANUAL
from generation_support import Wire
from test_ordinary_sdk import profile
from test_ordinary_tool_stops import GOOD, Script, registry
from test_session_selection import (  # noqa: F401
    bucket_of,
    isolated,
    migrated_source,
    workspace_of,
)
from tool_support import counts, database

from pipy_harness import sdk
from pipy_harness.native.session_discovery import (
    create_session_store,
    discover_sessions,
)

SUPPORT = str(Path(__file__).parent)


def roles(messages):
    return [type(m).__name__ for m in messages]


def sent(wire, index=-1):
    """The messages of one provider request, the system message included."""
    return wire.calls[index][1]["body"]["messages"]


def keyed_parent(root: Path, workspace: Path, sid: str = "parent") -> Path:
    database(root)
    return create_session_store(
        bucket_of(workspace),
        sid,
        workspace=workspace,
        profile=profile(root, Wire()),
        tools=registry(root),
        tool_stops=True,
    )


def opened_keyed(root: Path, workspace: Path, path: Path, wire) -> sdk.ProductSession:
    return sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(root, wire),
        tools=registry(root),
    )


TOOL_ROUND = [
    "AgentUserMessage",
    "AgentAssistantMessage",
    "AgentToolResultMessage",
    "AgentAssistantMessage",
]


@pytest.mark.parametrize("operation", ["clone", "fork"])
def test_a_child_carries_a_tool_round_and_sends_the_parent_s_request(
    tmp_path, operation
):
    workspace = workspace_of(tmp_path)
    source = keyed_parent(tmp_path, workspace)
    wire = Script([("keyed", GOOD)])
    with opened_keyed(tmp_path, workspace, source, wire) as session:
        assert roles(session.submit("first").messages) == TOOL_ROUND
        if operation == "clone":
            child = session.clone()
        else:
            # The leaf: the whole branch, the settled round included.
            child = session.fork(session.clone().active.leaf_id)
        assert child.refusal is None
        assert roles(session.snapshot().messages) == TOOL_ROUND
        session.submit("next")
        from_child = sent(wire)
        session.switch_session(source)
        session.submit("next")
        assert sent(wire) == from_child
    # The tool ran once, in the parent; a child copies its result only.
    assert counts(tmp_path)["calls"] == 1
    for _ in range(2):
        with opened_keyed(tmp_path, workspace, child.active.session_path, Wire()) as s:
            assert roles(s.snapshot().messages) == TOOL_ROUND + TOOL_ROUND[:1] + [
                "AgentAssistantMessage"
            ]


def test_a_child_after_compaction_sends_the_summary_and_the_kept_entries(tmp_path):
    workspace = workspace_of(tmp_path)
    source = create_session_store(
        bucket_of(workspace),
        "parent",
        workspace=workspace,
        profile=profile(tmp_path, Wire()),
        tools={},
    )
    wire = Wire()
    with sdk.open_durable_sync_session(
        source,
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools={},
        settings=sdk.HarnessSettings(compaction=MANUAL),
    ) as writer:
        for index in range(3):
            writer.submit(f"W{index} " + "x" * 400)
            assert writer.resume().status == "terminal"
        assert writer.compact().status == "completed"
    with sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=profile(tmp_path, wire),
        tools={},
    ) as session:
        assert session.clone().refusal is None
        session.submit("next")
        from_child = sent(wire)
        session.switch_session(source)
        session.submit("next")
        assert sent(wire) == from_child
    # The summary replaced the oldest turn in both requests.
    assert "W0" not in json.dumps(from_child)


def test_children_of_a_migrated_store_carry_its_imported_history(tmp_path):
    """Before its seed is written (the draft) and after (the seed entry):
    the imported branch, its compaction summary in the system prompt, and
    the store's own later turns."""
    from test_legacy_activation import staged_and_validated

    from pipy_harness.native.session_migration import activate_staged_session

    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)

    def lifetime(path, wire):
        return sdk.open_product_session(
            workspace=workspace,
            session_path=path,
            provider=profile(tmp_path, wire),
            tools={},
        )

    children = []
    for turn in ("next", "again"):
        with lifetime(source, Wire()) as session:
            imported = roles(session.snapshot().messages)
            child = session.clone()
            assert child.refusal is None
            assert roles(session.snapshot().messages) == imported
            children.append(child.active.session_path)
        parent_wire, child_wire = Wire(), Wire()
        with lifetime(source, parent_wire) as session:
            session.submit(turn)
        with lifetime(children[-1], child_wire) as session:
            session.submit(turn)
        assert sent(child_wire) == sent(parent_wire)
    # The imported compaction summary rides the system prompt.
    assert sent(child_wire)[0]["role"] == "system"
    assert "checkpoint cut" in sent(child_wire)[0]["content"]


@pytest.mark.parametrize("seeded", [False, True], ids=["draft", "seed_entry"])
def test_a_clone_of_an_agent_adopting_store_sends_the_ordinary_loop_s_request(
    tmp_path, monkeypatch, seeded
):
    """The DE41 tree's imported system message (no sections) and its
    compaction summary: the migrated store continues with the ordinary
    binding's agent (DE44r), whose first request is the one the ordinary
    loop sends on the same tree (the imported prompt, the agent's sections,
    the summary). A clone binds the agent as well and sends the same
    request, before the seed is written and after."""
    from test_legacy_staging import legacy_source, stage
    from test_migrated_system_state import wire_view
    from test_ordinary_sdk import Recording, record_requests

    from pipy_harness.native.session_migration import (
        activate_staged_session,
        validate_staged_session,
    )

    source, workspace = legacy_source(tmp_path)
    oracle = tmp_path / "oracle" / source.name
    oracle.parent.mkdir()
    oracle.write_bytes(source.read_bytes())
    ordinary = Recording()
    with sdk.open_product_session(
        workspace=workspace, session_path=oracle, provider=ordinary, tools={}
    ) as session:
        session.submit("next")
    (expected,) = ordinary.requests
    assert expected.system_prompt.startswith("saved prompt\n\nYou are an expert")
    assert expected.system_prompt.endswith("\n\ncheckpoint cut")

    staged = stage(tmp_path, source, workspace)
    validate_staged_session(source, staged.path, workspace=workspace)
    activate_staged_session(source, staged.path, workspace=workspace)
    seen = record_requests(monkeypatch)

    def lifetime(path):
        return sdk.open_product_session(
            workspace=workspace,
            session_path=path,
            provider=profile(tmp_path, Wire()),
            tools={},
        )

    if seeded:
        with lifetime(source) as session:
            session.submit("first")
    with lifetime(source) as session:
        child = session.clone()
        assert child.refusal is None
    with lifetime(source) as session:
        session.submit("next")
    parent = seen[-1]
    if not seeded:
        assert wire_view(parent) == wire_view(expected)
    with lifetime(child.active.session_path) as session:
        session.submit("next")
    # The same request, but for the session (Pi's prompt-cache affinity).
    assert replace(seen[-1], session_id=None) == replace(parent, session_id=None)
    assert any(anchor.message.sections for anchor in parent.system_messages)


@pytest.mark.parametrize("handoff", [None, "carry on"])
def test_a_child_keeps_its_parent_s_agent_without_copied_system_messages(
    tmp_path, monkeypatch, handoff
):
    """A reset (or a handoff) drops the system rows from the context, but
    the parent still continues with the history agent: its clone binds it
    too (the binding is stored with the child, also across a reopen), so
    both send the agent's full sections again."""
    from test_legacy_activation import staged_and_validated
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.session_migration import activate_staged_session

    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)
    seen = record_requests(monkeypatch)

    def lifetime(path):
        return sdk.open_product_session(
            workspace=workspace,
            session_path=path,
            provider=profile(tmp_path, Wire()),
            tools={},
        )

    with lifetime(source) as session:
        session.submit("first")
        session._sync.reset(handoff)
        child = session.clone()
        assert child.refusal is None
    with lifetime(source) as session:
        session.submit("next")
    parent = seen[-1]
    with lifetime(child.active.session_path) as session:
        session.submit("next")
    assert replace(seen[-1], session_id=None) == replace(parent, session_id=None)
    assert any(anchor.message.sections for anchor in parent.system_messages)


def test_a_startup_fork_of_an_unseeded_store_proves_with_the_history_agent(
    tmp_path, monkeypatch
):
    """The DE41 tree migrated with the built-in tools: its imported system
    message declares none, so only the history agent's adopted authority
    proves its seed. A startup ``--fork`` of the store, whose ordinary open
    binds that agent, proves it so as well and sends the parent's
    messages and tools."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.session_children import publish_startup
    from pipy_harness.native.session_migration import (
        activate_staged_session,
        stage_legacy_session,
        validate_staged_session,
    )
    from pipy_harness.native.session_selection import select_session, session_request

    workspace = workspace_of(tmp_path)
    source = migrated_source(tmp_path, workspace)
    store = tmp_path / "stores" / "migrated.sqlite"
    store.parent.mkdir(mode=0o700)
    stage_legacy_session(
        source, store, workspace=workspace, profile=profile(tmp_path, Wire())
    )
    validate_staged_session(source, store, workspace=workspace)
    activate_staged_session(source, store, workspace=workspace)
    child = select_session(workspace, session_request(fork=str(store)), durable=True)
    publish_startup(child, profile(tmp_path, Wire()), "", None, None)
    assert child.path is not None
    seen = record_requests(monkeypatch)
    for path in (store, child.path):
        with sdk.open_product_session(
            workspace=workspace, session_path=path, provider=profile(tmp_path, Wire())
        ) as session:
            session.submit("next")
    parent, forked = seen
    assert [t.name for t in parent.available_tools] == [
        t.name for t in forked.available_tools
    ]
    assert "read" in [t.name for t in parent.available_tools]
    assert forked.messages == parent.messages


def test_a_startup_fork_of_a_tree_proves_with_the_history_agent(tmp_path, monkeypatch):
    """DE44x: the DE41 tree with the built-in tools: its imported system
    message declares none, so only the history agent's adopted authority
    proves the copy, as for the store migrated from it. The child binds
    that agent at its open and sends what the migrated store sends."""
    from test_legacy_seed import stored
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.session_children import publish_startup
    from pipy_harness.native.session_migration import (
        activate_staged_session,
        stage_legacy_session,
        validate_staged_session,
    )
    from pipy_harness.native.session_selection import select_session, session_request

    workspace = workspace_of(tmp_path)
    source = migrated_source(tmp_path, workspace)
    child = select_session(workspace, session_request(fork=str(source)), durable=True)
    publish_startup(child, profile(tmp_path, Wire()), "", None, None)
    assert child.path is not None
    assert stored(child.path, workspace.resolve())[0]["history_agent"] is True
    store = tmp_path / "stores" / "migrated.sqlite"
    store.parent.mkdir(mode=0o700)
    stage_legacy_session(
        source, store, workspace=workspace, profile=profile(tmp_path, Wire())
    )
    validate_staged_session(source, store, workspace=workspace)
    activate_staged_session(source, store, workspace=workspace)
    seen = record_requests(monkeypatch)
    for path in (source, child.path):
        with sdk.open_product_session(
            workspace=workspace, session_path=path, provider=profile(tmp_path, Wire())
        ) as session:
            session.submit("next")
    migrated, forked = seen
    assert forked.available_tools == migrated.available_tools
    assert forked.messages == migrated.messages
    assert forked.system_messages == migrated.system_messages


def test_a_startup_fork_of_a_tree_with_compaction_and_a_label(tmp_path):
    """The DE41 fixture tree's active branch: a compaction, a custom
    message and a label. The child sends what the store migrated from the
    same tree sends; the label is not copied."""
    from test_legacy_activation import staged_and_validated

    from pipy_harness.native.session_children import publish_startup
    from pipy_harness.native.session_migration import activate_staged_session
    from pipy_harness.native.session_selection import select_session, session_request

    workspace = workspace_of(tmp_path)
    tree = migrated_source(tmp_path, workspace)
    child = select_session(workspace, session_request(fork=str(tree)), durable=True)
    publish_startup(child, profile(tmp_path, Wire()), "", None, {})
    assert child.path is not None
    forked = Wire()
    with sdk.open_product_session(
        workspace=workspace,
        session_path=child.path,
        provider=profile(tmp_path, forked),
        tools={},
    ) as session:
        session.submit("next")

    source, other, staged = staged_and_validated(tmp_path / "migrated")
    activate_staged_session(source, staged.path, workspace=other)
    migrated = Wire()
    with sdk.open_product_session(
        workspace=other,
        session_path=source,
        provider=profile(tmp_path, migrated),
        tools={},
    ) as session:
        session.submit("next")
    assert sent(forked)[1:] == sent(migrated)[1:]
    assert "checkpoint cut" in sent(forked)[0]["content"]
    assert "other branch result" not in json.dumps(sent(forked))


@pytest.mark.parametrize("source", ["jsonl", "sqlite"])
@pytest.mark.parametrize("sections", [True, False])
def test_a_startup_fork_with_an_agent_adopts_a_tree_s_system_messages(
    tmp_path, sections, source
):
    """DE44x (lifting DE44q limit 6): a startup ``--fork`` that binds an
    agent adopts a branch's system messages, from the JSONL tree or from a
    store that copied it without an agent, as a migrated store's seed does,
    and marks the child ``history_agent``; without them it forks unmarked."""
    from test_durable_migrate_cli import in_bucket
    from test_legacy_seed import tree_with

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentSystemMessage,
        AgentUserMessage,
    )
    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.registry import Registry
    from pipy_harness.native.session_children import publish_startup
    from pipy_harness.native.session_selection import select_session, session_request

    system = (AgentSystemMessage(sections=(("policy", "Be careful."),)),)
    tree, workspace = tree_with(
        tmp_path,
        *(system if sections else ()),
        AgentUserMessage(ProductContent("hi")),
        AgentAssistantMessage(ProductContent("hello")),
    )
    tree = in_bucket(tree, workspace)
    if source == "sqlite":
        # A child without an agent carries the tree's system rows.
        plain = select_session(workspace, session_request(fork=str(tree)), durable=True)
        publish_startup(plain, profile(tmp_path, Wire()), "", None, {})
        assert plain.path is not None
        tree = plain.path
    child = select_session(workspace, session_request(fork=str(tree)), durable=True)
    agent = AgentSource(Registry())

    def fork() -> None:
        publish_startup(child, profile(tmp_path, Wire()), "", None, {}, agent)

    assert child.path is not None
    fork()
    from test_legacy_seed import stored

    value, _rows = stored(child.path, workspace.resolve())
    assert value.get("history_agent", False) is sections


def test_a_child_whose_request_would_differ_is_not_published(tmp_path, monkeypatch):
    """The proof runs in the creation transaction: a failed one refuses
    ``not_supported``, publishes nothing and keeps the source bound."""
    from pipy_harness.native import legacy_seed

    workspace = workspace_of(tmp_path)
    source = keyed_parent(tmp_path, workspace)
    with opened_keyed(tmp_path, workspace, source, Script([("keyed", GOOD)])) as s:
        s.submit("first")
        monkeypatch.setattr(legacy_seed, "same_request", lambda *_args: False)
        with pytest.raises(sdk.DurableProductError) as refused:
            s.clone()
        assert refused.value.code == "not_supported"
        assert roles(s.snapshot().messages) == TOOL_ROUND
    assert [row.path for row in discover_sessions(bucket_of(workspace))] == [source]
    # No staged child is left beside the parent's own files.
    assert all(p.name.startswith(source.name) for p in source.parent.iterdir())


# -- SIGKILL during a child's creation ---------------------------------------

PROGRAM = """
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_session_children_history import opened_keyed, roles
from pipy_harness.native import session_discovery as discovery
root, path, workspace = map(Path, sys.argv[2:5])
cut, expected = sys.argv[5], sys.argv[6].split(",")
def stop():
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise RuntimeError("signal not delivered")
rename = discovery.rename_no_replace
def publish(staged, final):
    if cut == 'before': stop()
    rename(staged, final)
    if cut == 'after': stop()
with opened_keyed(root, workspace, path, Wire()) as session:
    if cut == 'verify':
        assert roles(session.snapshot().messages) == expected, roles(session.snapshot().messages)
        sys.exit(0)
    discovery.rename_no_replace = publish
    session.clone()
    if cut != 'lost_ack': raise AssertionError('publish hook was not reached')
    stop()
"""


@pytest.mark.parametrize("cut", ["before", "after", "lost_ack"])
def test_a_kill_during_a_child_s_creation_leaves_no_child_or_a_complete_one(
    tmp_path, cut
):
    workspace = workspace_of(tmp_path)
    source = keyed_parent(tmp_path, workspace)
    with opened_keyed(tmp_path, workspace, source, Script([("keyed", GOOD)])) as s:
        assert roles(s.submit("first").messages) == TOOL_ROUND

    def process(path, phase):
        return subprocess.run(
            [
                sys.executable,
                "-c",
                PROGRAM,
                SUPPORT,
                str(tmp_path),
                str(path),
                str(workspace),
                phase,
                ",".join(TOOL_ROUND),
            ],
            timeout=60,
            check=False,
            env=os.environ.copy(),
        ).returncode

    assert process(source, cut) == -signal.SIGKILL
    rows = discover_sessions(bucket_of(workspace))
    assert len(rows) == (1 if cut == "before" else 2)
    for row in rows:
        for _ in range(2):
            assert process(row.path, "verify") == 0
