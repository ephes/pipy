"""DE44k: a migrated session carries the ordinary loop's tool stops.

DE44i binds the built-in tools on the ordinary durable routes and stores
the ordinary loop's stops (``pipy.tool-stops``) in every store the
ordinary binding creates; an ordinary route opens a store with tools only
when it holds them. ``pipy durable migrate`` (DE41/DE44b) writes the same
document, with the same values, in the stage's one creation commit, which
activation selects unchanged; so an ordinary route continues a migrated
session with tools, every opener counts the same way, and reversal and a
second activation keep the one document with the store. Migration is
SQLite only (DE41); Memory is covered by the document the ordinary Memory
binding writes, which the stage's must equal.
"""

from __future__ import annotations

import asyncio
import json
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from test_legacy_staging import isolated  # noqa: F401 - autouse isolation fixture
from test_ordinary_tool_stops import (
    BAD,
    GOOD,
    Script,
    exhausted,
    profile,
    registry,
    results,
)
from tool_support import counts, database

from pipy_harness import sdk
from pipy_harness.durable_product_api import create_memory_product_session
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.durable import tool_stops
from pipy_harness.native.durable.legacy_import import IMPORT
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.session_discovery import create_session_store
from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    activate_staged_session,
    reverse_migration,
    stage_legacy_session,
    validate_staged_session,
)
from pipy_harness.native.session_routes import read_route
from pipy_harness.native.session_tree import NativeSessionTree

ORDINARY = {"budget": tool_stops.ORDINARY_BUDGET, "malformed": 3}
IDENTITY = "de44k-legacy"


@pytest.fixture(autouse=True)
def ordinary_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPY_DURABLE_DEFAULT", "1")
    database(tmp_path)


@pytest.fixture
def budget(monkeypatch):
    monkeypatch.setattr(tool_stops, "ORDINARY_BUDGET", 3)
    return 3


def legacy_source(tmp_path: Path) -> tuple[Path, Path]:
    """A native tree of one plain turn (no tool calls: its imported system
    prompt declares no tools against the stage's)."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (tmp_path / "stores").mkdir(mode=0o700)
    tree = NativeSessionTree.create(
        workspace, session_dir=tmp_path / "sessions", session_id=IDENTITY
    )
    try:
        tree.append_message(AgentUserMessage(ProductContent("legacy question")))
        tree.append_message(AgentAssistantMessage(ProductContent("legacy answer")))
        assert tree.path is not None
        return tree.path, workspace.resolve()
    finally:
        tree.close_writer()


def staged(tmp_path, tools=None):
    """A validated stage of a native tree with ``tools``."""
    source, workspace = legacy_source(tmp_path)
    stage = stage_legacy_session(
        source,
        tmp_path / "stores" / "migrated.sqlite",
        workspace=workspace,
        profile=profile(tmp_path, Script()),
        tools=registry(tmp_path) if tools is None else tools,
    )
    validate_staged_session(source, stage.path, workspace=workspace)
    return source, workspace, stage.path


def migrated(tmp_path, tools=None):
    source, workspace, path = staged(tmp_path, tools)
    activate_staged_session(source, path, workspace=workspace)
    return source, workspace, path


def stops(path: Path):
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        return tool_stops.stored(storage)
    finally:
        storage.close()


def documents(path: Path, kind: str) -> list[int]:
    """The commit sequence of every row of ``kind``, retired ones too."""
    with closing(sqlite3.connect(path)) as db:
        return [
            seq
            for (seq,) in db.execute(
                "SELECT created_at FROM documents WHERE kind = ?", (json.dumps(kind),)
            )
        ]


def ordinary(tmp_path, source, workspace, wire):
    """The ordinary SDK under the durable policy, by the frozen tree's path
    (its route selects the store), with the stage's tools."""
    return sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=profile(tmp_path, wire),
        tools=registry(tmp_path),
    )


def test_the_stage_stores_the_ordinary_stops_in_its_creation_commit(tmp_path):
    """The same document, with the same values, as the ordinary binding
    writes on SQLite and on Memory; committed with the import record."""
    _source, workspace, path = staged(tmp_path, tools={})
    assert stops(path) == ORDINARY
    (imported,) = documents(path, IMPORT.kind)
    assert documents(path, tool_stops.TOOL_STOPS.kind) == [imported]

    born = create_session_store(
        tmp_path / "bucket",
        "born",
        workspace=workspace,
        profile=profile(tmp_path, Script()),
        tools={},
        tool_stops=True,
    )
    assert stops(born) == stops(path)

    async def memory():
        product = await create_memory_product_session(
            workspace=workspace,
            profile=profile(tmp_path, Script()),
            tools={},
            tool_stops=True,
        )
        try:
            return tool_stops.stored(product._session._owner.storage)
        finally:
            await product.close()

    assert asyncio.run(asyncio.wait_for(memory(), 30)) == stops(path)


def test_the_ordinary_route_runs_tools_on_a_migrated_session(tmp_path, budget):
    """The ordinary SDK continues a migrated session with its tools under
    the stored budget; the explicit SDK reopening it counts the same way."""
    source, workspace, path = migrated(tmp_path)
    wire = Script((("keyed", GOOD),) * 4, ())
    with ordinary(tmp_path, source, workspace, wire) as session:
        result = session.submit("four calls")
    assert result.provider_failure is None
    assert results(result)[-4:] == ["actual fixture output"] * 3 + [exhausted(3)]
    assert counts(tmp_path)["calls"] == 3
    # Reopened by the explicit SDK: the stored stops apply there too.
    again = Script((("keyed", GOOD),) * 4, ())
    with sdk.open_durable_sync_session(
        path,
        workspace=workspace,
        profile=profile(tmp_path, again),
        tools=registry(tmp_path),
    ) as reopened:
        reopened.submit("four more")
        resumed = reopened.resume()
    assert resumed.inspection.outcome == "completed"
    assert counts(tmp_path)["calls"] == 6


def test_the_malformed_stop_ends_a_migrated_run(tmp_path):
    source, workspace, _path = migrated(tmp_path)
    wire = Script(*[(("keyed", BAD),)] * 3, ())
    with ordinary(tmp_path, source, workspace, wire) as session:
        result = session.submit("broken calls")
    assert result.provider_failure is not None
    assert "(tool_malformed)" in result.provider_failure.message.value
    assert len(wire.calls) == 3


ACTIVATE = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from pipy_harness.native.session_migration import activate_staged_session
source, path, workspace = (Path(a) for a in sys.argv[2:5])
activate_staged_session(source, path, workspace=workspace)
print("activated", flush=True)
# The cut: killed here, before any opener runs a tool.
sys.stdin.read()
raise AssertionError("required kill barrier absent")
"""


def test_a_cut_between_activation_and_the_first_tool_call(tmp_path, budget):
    """SIGKILL right after activation: the store a reopened ordinary route
    finds holds the stops, and the first tool round counts against them."""
    source, workspace, path = staged(tmp_path)
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            ACTIVATE,
            str(Path(__file__).parent),
            str(source),
            str(path),
            str(workspace),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "activated\n"
        child.send_signal(signal.SIGKILL)
        assert child.wait(timeout=30) == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=30)
        for stream in (child.stdin, child.stdout):
            if stream is not None:
                stream.close()
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    assert stops(path) == {"budget": 3, "malformed": 3}
    wire = Script((("keyed", GOOD),) * 4, ())
    with ordinary(tmp_path, source, workspace, wire) as session:
        result = session.submit("first tools")
    assert results(result)[-4:] == ["actual fixture output"] * 3 + [exhausted(3)]
    assert counts(tmp_path)["calls"] == 3


def test_reversal_and_a_second_activation_leave_one_binding(tmp_path):
    """Reverse an unchanged migrated store and activate it again: the one
    document stays with the store's binding (no second copy, nothing on
    the tree). Reverse after a tool round exports it to the tree, which the
    native writer continues; the retained store keeps its document."""
    source, workspace, path = migrated(tmp_path)
    frozen = source.read_bytes()
    assert reverse_migration(source, path, workspace=workspace).store == "jsonl"
    assert source.read_bytes() == frozen
    assert activate_staged_session(source, path, workspace=workspace).generation == 3
    assert len(documents(path, tool_stops.TOOL_STOPS.kind)) == 1
    wire = Script((("keyed", GOOD),), ())
    with ordinary(tmp_path, source, workspace, wire) as session:
        result = session.submit("one call")
    assert results(result)[-1:] == ["actual fixture output"]
    route = reverse_migration(source, path, workspace=workspace)
    assert (route.store, route.generation) == ("jsonl", 4)
    assert b"pipy.tool-stops" not in source.read_bytes()
    exported = [
        json.loads(line)["message"]["role"]
        for line in source.read_bytes().splitlines()[len(frozen.splitlines()) :]
    ]
    assert exported == ["user", "assistant", "tool", "assistant"]
    NativeSessionTree.open(source).close_writer()
    assert stops(path) == ORDINARY
    assert len(documents(path, tool_stops.TOOL_STOPS.kind)) == 1


def test_a_stage_with_an_invalid_stops_value_refuses(tmp_path, monkeypatch):
    """Only a valid value passes validation: anything else is damage."""
    from pipy_harness.native import session_migration

    def broken(tx):
        tx.doc(tool_stops.TOOL_STOPS).update({"budget": 0, "malformed": 3})

    monkeypatch.setattr(session_migration, "write_ordinary", broken)
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        staged(tmp_path)
