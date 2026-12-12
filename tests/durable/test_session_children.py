"""Ordinary session children carry context, never the source's admissions."""

import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from test_ordinary_sdk import profile, texts
from test_session_selection import born, bucket_of, isolated, workspace_of  # noqa: F401

from pipy_harness import sdk
from pipy_harness.native.session_discovery import discover_sessions


def opened(path, workspace):
    return sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(workspace, Wire()),
        tools={},
    )


def test_memory_clone_keeps_the_ephemeral_source(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPY_DURABLE_DEFAULT", "1")
    with sdk.create_product_session(
        workspace=tmp_path, provider=profile(tmp_path, Wire()), tools={}
    ) as session:
        session.submit("first")
        assert session.clone().refusal == "ephemeral_source"
        assert texts(session.snapshot().messages) == ["first", "done"]
    assert not list(tmp_path.rglob("*.sqlite"))


def test_clone_fork_and_switch_keep_independent_history(tmp_path):
    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    with opened(source, workspace) as session:
        session.submit("first")
        child = session.clone()
        assert (
            child.active.session_path != source
            and child.previous.session_path == source
        )
        inherited = session.snapshot()
        assert texts(inherited.messages) == ["first", "done"]
        assert inherited.user_turn_count == 0
        session.submit("second")
        fork = session.fork(child.active.leaf_id)
        assert fork.active.session_path != child.active.session_path
        assert texts(session.snapshot().messages) == ["first", "done"]
        session.switch_session(source)
        assert texts(session.snapshot().messages) == ["first", "done"]
        fresh = session.new_session()
        assert fresh.active.session_path.parent == source.parent
        assert session.snapshot().messages == ()
    with opened(child.active.session_path, workspace) as session:
        assert texts(session.snapshot().messages) == ["first", "done", "second", "done"]


def test_picker_mutations_refuse_a_writer_then_rename_and_delete(tmp_path):
    from pipy_harness.native.session_picker_actions import edit_candidate

    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    (row,) = discover_sessions(bucket_of(workspace))
    with opened(source, workspace):
        for name in ("renamed", None):
            with pytest.raises(ValueError):
                edit_candidate(row, name)
    edit_candidate(row, "renamed")
    (renamed,) = discover_sessions(bucket_of(workspace))
    assert renamed.name == "renamed" and renamed.path == source
    edit_candidate(renamed, None)
    assert not source.exists() and not discover_sessions(bucket_of(workspace))
    with pytest.raises(ValueError):
        edit_candidate(row, "late")


def parent_state(path):
    if path.suffix == ".jsonl":
        return path.read_bytes()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return tuple(db.iterdump())


@pytest.mark.parametrize("cut", ["before", "after", "lost_ack"])
@pytest.mark.parametrize("kind", ["sqlite", "jsonl"])
def test_child_publish_sigkill(tmp_path, cut, kind):
    from pipy_harness.native.agent import (
        AgentAssistantMessage,
        AgentUserMessage,
        ProductContent,
    )
    from pipy_harness.native.session_tree import NativeSessionTree

    workspace = workspace_of(tmp_path)
    if kind == "sqlite":
        source = born(tmp_path, workspace, "parent")
        with opened(source, workspace) as session:
            session.submit("first")
    else:
        tree = NativeSessionTree.create(
            workspace, session_dir=bucket_of(workspace), session_id="parent"
        )
        from pipy_harness.native.repl_state import NativeModelSelection
        from pipy_harness.native.session_settings import record_session_start

        record_session_start(tree, NativeModelSelection("fixture", "old-model"), "low")
        tree.append_message(AgentUserMessage(ProductContent("first")))
        tree.append_message(AgentAssistantMessage(ProductContent("done")))
        source = tree.path
        tree.close_writer()
    before = parent_state(source)
    program = """
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_session_children import opened, texts
from pipy_harness.native import session_discovery as discovery
source, workspace = map(Path, sys.argv[2:4])
cut = sys.argv[4]
def stop():
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise RuntimeError("signal not delivered")
rename = discovery.rename_no_replace
def publish(staged, final):
    if cut == 'before': stop()
    rename(staged, final)
    if cut == 'after': stop()
if cut == 'verify' and source.suffix == '.jsonl':
    from pipy_harness.native.session_tree import NativeSessionTree, MessageEntry
    tree = NativeSessionTree.open(source)
    assert texts([row.message for row in tree.get_branch() if isinstance(row, MessageEntry)]) == ['first', 'done']
    tree.close_writer()
elif cut == 'verify':
    with opened(source, workspace) as session:
        assert texts(session.snapshot().messages) == ['first', 'done']
else:
    discovery.rename_no_replace = publish
    if source.suffix == '.sqlite':
        with opened(source, workspace) as session:
            session.clone()
    else:
        from test_session_children import profile, Wire
        from pipy_harness.native.session_selection import select_session, session_request
        from pipy_harness.native.session_children import publish_startup
        child = select_session(workspace, session_request(fork=str(source)), durable=True)
        publish_startup(child, profile(workspace, Wire()), "system", None, {})
    if cut != 'lost_ack': raise AssertionError('publish hook was not reached')
    stop()
"""

    def process(path, phase):
        return subprocess.run(
            [
                sys.executable,
                "-c",
                program,
                str(Path(__file__).parent),
                str(path),
                str(workspace),
                phase,
            ],
            timeout=30,
            check=False,
            env=os.environ.copy(),
        ).returncode

    assert process(source, cut) == -signal.SIGKILL
    rows = discover_sessions(bucket_of(workspace))
    assert parent_state(source) == before
    assert len(rows) == (1 if cut == "before" else 2)
    for row in rows:
        for _ in range(2):
            assert process(row.path, "verify") == 0


def test_stale_picker_cannot_delete_a_session_renamed_by_another_picker(tmp_path):
    from pipy_harness.native.session_picker_actions import edit_candidate

    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    (row,) = discover_sessions(bucket_of(workspace))
    edit_candidate(row, "new name")
    with pytest.raises(ValueError):
        edit_candidate(row, None)
    assert source.exists()


def test_name_on_reopen_is_visible_to_discovery(tmp_path):
    import asyncio

    from pipy_harness.durable_product_api import open_durable_product_session
    from pipy_harness.ordinary_session_transition import name_product

    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")

    async def rename():
        session = await open_durable_product_session(source, workspace=workspace)
        try:
            await name_product(session, "new name")
        finally:
            await session.close()

    asyncio.run(rename())
    (row,) = discover_sessions(bucket_of(workspace))
    assert row.name == "new name"


def test_picker_edit_in_another_process_refuses_the_active_writer(tmp_path):
    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    program = """
import sys
from pathlib import Path
from pipy_harness.native.session_discovery import discover_sessions
from pipy_harness.native.session_picker_actions import edit_candidate
row, = discover_sessions(Path(sys.argv[1]))
for name in ("renamed", None):
    try:
        edit_candidate(row, name)
    except ValueError:
        pass
    else:
        raise AssertionError("edited an owned session")
"""
    with opened(source, workspace) as session:
        subprocess.run(
            [sys.executable, "-c", program, str(source.parent)], check=True, timeout=15
        )
        assert texts(session.submit("still here").messages) == ["still here", "done"]
    (row,) = discover_sessions(source.parent)
    assert row.name is None


def test_picker_refuses_same_id_replacement(tmp_path):
    import shutil

    from pipy_harness.native.session_picker_actions import edit_candidate

    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    (row,) = discover_sessions(source.parent)
    backup = source.rename(source.with_name(".previous"))
    shutil.copy2(backup, source)
    with pytest.raises(ValueError):
        edit_candidate(row, None)
    with opened(source, workspace) as session:
        assert session.snapshot().messages == ()


# -- DE44i tools and stops on children ----------------------------------------

BUILTINS = sorted(["bash", "edit", "find", "grep", "ls", "read", "write"])


def stops_of(path, workspace):
    from pipy_harness.durable_viewer import open_durable_viewer
    from pipy_harness.native.durable.tool_stops import stored

    with open_durable_viewer(path, workspace=workspace) as viewer:
        return viewer._stable(lambda: stored(viewer._storage))


def offered(call):
    return sorted(t["function"]["name"] for t in call[1]["body"].get("tools", ()))


@pytest.mark.parametrize(
    ("tools", "stops"),
    [
        (None, "ordinary"),
        (None, {"budget": 7, "malformed": 2}),
        # A store created before DE44i: no tools and no stops.
        ({}, None),
    ],
)
def test_children_bind_the_tools_and_copy_the_tool_stops(tmp_path, tools, stops):
    from pipy_harness.native.durable.tool_stops import (
        MALFORMED_LIMIT,
        ORDINARY_BUDGET,
        TOOL_STOPS,
    )
    from pipy_harness.native.session_discovery import create_session_store

    ordinary = {"budget": ORDINARY_BUDGET, "malformed": MALFORMED_LIMIT}
    workspace = workspace_of(tmp_path)

    def initialize(tx):
        if isinstance(stops, dict):
            tx.doc(TOOL_STOPS).update(stops)

    source = create_session_store(
        bucket_of(workspace),
        "parent",
        workspace=workspace,
        profile=profile(tmp_path, Wire()),
        tools=tools,
        tool_stops=stops == "ordinary",
        initialize=initialize,
    )
    parent = stops_of(source, workspace)
    assert parent == (ordinary if stops == "ordinary" else stops)
    wire = Wire()
    with sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=profile(workspace, wire),
        tools=tools,
    ) as session:
        session.submit("first")
        clone = session.clone()
        assert clone.refusal is None
        fork = session.fork(clone.active.leaf_id)
        fresh = session.new_session()
        session.submit("in the new sibling")
    expected = BUILTINS if tools is None else []
    assert {tuple(offered(call)) for call in wire.calls} == {tuple(expected)}
    # A fork or clone copies its parent's stops; a parent without them and
    # a new sibling get the ordinary ones.
    copied = ordinary if parent is None else parent
    assert stops_of(clone.active.session_path, workspace) == copied
    assert stops_of(fork.active.session_path, workspace) == copied
    assert stops_of(fresh.active.session_path, workspace) == ordinary
    # Every child opens on the ordinary binding with the same tools.
    for child in (clone, fork):
        with sdk.open_product_session(
            workspace=workspace,
            session_path=child.active.session_path,
            provider=profile(workspace, Wire()),
            tools=tools,
        ) as reopened:
            assert texts(reopened.snapshot().messages) == ["first", "done"]


def test_a_switch_to_a_store_with_other_tools_takes_the_session_s(tmp_path):
    """DE44p: as Pi's switch, which keeps the agent's tools, the other
    ordinary store opens with this session's catalog and offers it from its
    next run on (before DE44p the switch refused ``incompatible``)."""
    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    from pipy_harness.native.session_discovery import create_session_store

    other = create_session_store(
        bucket_of(workspace),
        "other",
        workspace=workspace,
        profile=profile(tmp_path, Wire()),
        tools=None,
        tool_stops=True,
    )
    wire = Wire()
    with sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=profile(workspace, wire),
        tools={},
    ) as session:
        session.submit("first")
        session.switch_session(other)
        assert texts(session.submit("second").messages) == ["second", "done"]
    assert len(wire.calls) == 2
    assert not wire.calls[-1][1]["body"].get("tools")


def test_a_failed_source_close_still_rebinds_the_view(tmp_path, monkeypatch):
    """The replacement is installed before the source closes: a failed
    close is one diagnostic and the transition completes (DE44a2 rebase
    reviews 1 and 2)."""
    from pipy_harness import durable_product_api

    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    original = durable_product_api.DurableProductSession.close
    armed = []

    async def close(self):
        await original(self)
        if armed:
            armed.clear()
            raise durable_product_api.DurableProductError("unavailable")

    monkeypatch.setattr(durable_product_api.DurableProductSession, "close", close)
    lines = []
    with sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=profile(workspace, Wire()),
        tools={},
        diagnostic_sink=lines.append,
    ) as session:
        session.submit("first")
        session.clone()
        assert texts(session.snapshot().messages) == ["first", "done"]
        armed.append(True)
        fresh = session.new_session()
        assert fresh.status == "completed"
        assert lines == ["pipy: the previous session did not close cleanly\n"]
        assert session.snapshot().messages == ()
        assert texts(session.submit("fresh").messages) == ["fresh", "done"]


def test_a_raising_diagnostic_sink_keeps_the_completed_transition(
    tmp_path, monkeypatch
):
    """The caller's sink failing on the close diagnostic does not turn the
    completed transition into an error (DE44a2 rebase review 3)."""
    from pipy_harness import durable_product_api

    workspace = workspace_of(tmp_path)
    source = born(tmp_path, workspace, "parent")
    original = durable_product_api.DurableProductSession.close
    armed = []

    async def close(self):
        await original(self)
        if armed:
            armed.clear()
            raise durable_product_api.DurableProductError("unavailable")

    def sink(_line):
        raise OSError("sink closed")

    monkeypatch.setattr(durable_product_api.DurableProductSession, "close", close)
    with sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=profile(workspace, Wire()),
        tools={},
        diagnostic_sink=sink,
    ) as session:
        session.submit("first")
        armed.append(True)
        assert session.new_session().status == "completed"
        assert session.snapshot().messages == ()
