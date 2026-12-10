"""DE44j: a migrated session's imported history on every ordinary view.

DE44f paints a migrated store's imported native branch (DE41) in the
terminal from ``imported_history()``. The same read-only history now leads
RPC ``get_messages`` (and ``get_state.messageCount``,
``get_last_assistant_text``), the ordinary SDK's snapshot messages, the
read-only RPC viewer and the read-only terminal viewer, before the first
admission (the proven seed draft) and after it (the seed entry). Nothing is
seeded or written by a read. JSON and print show no earlier history (as Pi
and the ordinary executor). A born store and Memory show no imported rows.
"""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from generation_support import Wire
from test_legacy_seed import (
    OPEN,
    TREES,
    answer,
    migrate,
    profile,
    rich_tree,
    stored,
    tree_with,
)
from test_legacy_staging import isolated  # noqa: F401 - autouse isolation fixture
from test_tui_transcript import Terminal

from pipy_harness.durable_rpc import DurableRpcServer
from pipy_harness.durable_rpc_viewer import DurableRpcViewer
from pipy_harness.durable_tui_viewer import DurableViewerTerminal
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentSystemMessage,
    AgentUserMessage,
)
from pipy_harness.native.automation.durable_args import DurableCommand
from pipy_harness.native.automation.serialize import serialize_message
from pipy_harness.native.extension_chrome_state import ExtensionChromeState
from pipy_harness.native.legacy_seed import transcript
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.product_api import create_product_session, open_product_session
from pipy_harness.sdk import create_durable_product_session, open_durable_viewer

SUPPORT = Path(__file__).parent
READS = [
    {"id": "m", "type": "get_messages"},
    {"id": "s", "type": "get_state"},
    {"id": "t", "type": "get_last_assistant_text"},
]


def expected(source: Path) -> list[Any]:
    """The imported branch as DE44f paints it: the ordinary coding
    projection with its system messages at their anchors."""
    context = NativeSessionTree.open(source, persist=False).build_coding_context()
    return transcript(context)


def responses(out: bytes) -> dict[str, dict]:
    records = [json.loads(line) for line in out.splitlines()]
    return {r["id"]: r for r in records if r.get("type") == "response"}


def serve(path: Path, workspace: Path) -> dict[str, dict]:
    """The writer RPC over the store, answering the reads, then EOF."""

    async def open_product():
        from pipy_harness.sdk import open_durable_product_session

        return await open_durable_product_session(
            path, workspace=workspace, profile=profile(path.parent, Wire()), tools={}
        )

    out, err = io.BytesIO(), io.StringIO()
    server = DurableRpcServer(
        open_product,
        store=path,
        workspace=workspace,
        stdin=io.StringIO("".join(json.dumps(r) + "\n" for r in READS)),
        stdout_buffer=out,
        error_stream=err,
    )
    assert server.run() == 0, err.getvalue()
    return responses(out.getvalue())


def view(path: Path, workspace: Path) -> dict[str, dict]:
    """The read-only RPC viewer over the store, answering the reads."""
    out, err = io.BytesIO(), io.StringIO()
    server = DurableRpcViewer(
        path,
        workspace,
        stdin=io.StringIO("".join(json.dumps(r) + "\n" for r in READS)),
        stdout_buffer=out,
        error_stream=err,
    )
    assert server.run() == 0, err.getvalue()
    return responses(out.getvalue())


def last_text(messages: list[Any]) -> str | None:
    for message in reversed(messages):
        if type(message) is AgentAssistantMessage and message.content.value:
            return message.content.value
    return None


def assert_reads(answered: dict[str, dict], imported: list[Any], after: int) -> None:
    """The imported rows lead, then ``after`` committed rows."""
    listed = answered["m"]["data"]["messages"]
    assert listed[: len(imported)] == [serialize_message(m) for m in imported]
    assert len(listed) == len(imported) + after
    assert answered["s"]["data"]["messageCount"] == len(listed)
    if after:
        assert [m["role"] for m in listed[len(imported) :]] == ["user", "assistant"]
        assert listed[len(imported)]["content"][0]["text"] == "next"
    else:
        assert answered["t"]["data"] == {"text": last_text(imported)}


@pytest.mark.parametrize("shape", sorted(TREES))
def test_rpc_lists_the_imported_branch_before_and_after_seeding(tmp_path, shape):
    source, workspace = TREES[shape](tmp_path)
    path = migrate(tmp_path, source, workspace)
    imported = expected(source)
    # The fixture tree's compaction checkpoint is listed as a system
    # message, as the ordinary ``get_messages`` lists it.
    assert any(type(m) is AgentSystemMessage for m in imported) == (shape == "fixture")
    before = stored(path, workspace)
    # Before the first admission: the proven draft, nothing written.
    assert_reads(serve(path, workspace), imported, 0)
    assert_reads(view(path, workspace), imported, 0)
    assert stored(path, workspace) == before
    # After it: the seed entry, then the committed rows.
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "next"), 30))
    assert "legacy_seed" in stored(path, workspace)[0]
    assert_reads(serve(path, workspace), imported, 2)
    assert_reads(view(path, workspace), imported, 2)


def test_the_viewer_reads_the_imported_history_without_writing(tmp_path):
    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    imported = expected(source)
    before = stored(path, workspace)
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert list(viewer.imported_history()) == imported
        assert list(viewer.imported_history()) == imported
    finally:
        viewer.close()
    assert stored(path, workspace) == before
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "next"), 30))
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert list(viewer.imported_history()) == imported
    finally:
        viewer.close()


def test_the_viewer_shows_no_draft_once_the_route_left_the_store(tmp_path):
    """Reversed before any admission: the route selects the tree again, so
    the store is not the session and the passive viewer proves no draft
    (the writer refuses the store)."""
    from pipy_harness.native.session_migration import reverse_migration

    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    assert reverse_migration(source, path, workspace=workspace).store == "jsonl"
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert viewer.imported_history() == ()
    finally:
        viewer.close()


FORK = """
import asyncio, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_legacy_seed import profile
from pipy_harness.sdk import open_durable_product_session
path, workspace, entry = Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
async def run():
    async with await open_durable_product_session(
        path, workspace=workspace, profile=profile(path.parent, Wire()), tools={}
    ) as product:
        print(await product.fork(entry))
asyncio.run(run())
"""


def test_the_viewer_reads_the_seed_from_its_own_conversation(tmp_path):
    """A writer in another process rebinds the store to a fork that does not
    see the seed (forked at a display entry committed before it); a viewer
    opened before keeps its conversation, for its rows and its imported
    branch alike."""
    from pipy_harness.durable_rpc import BASH_EXECUTION_KIND
    from pipy_harness.sdk import open_durable_product_session

    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    imported = expected(source)

    async def record_then_answer() -> int:
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
        ) as product:
            record = {"command": "ls", "output": "", "exitCode": 0}
            entry: int = await product.commit(
                lambda tx: tx.append_entry(BASH_EXECUTION_KIND, record)
            )
            await product.submit("next")
            await product.resume()
            return entry

    entry = asyncio.run(asyncio.wait_for(record_then_answer(), 30))
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert list(viewer.imported_history()) == imported
        forked = subprocess.run(
            [sys.executable, "-c", FORK, str(SUPPORT), str(path), str(workspace)]
            + [str(entry)],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert int(forked.stdout) != viewer.conversation_id
        assert list(viewer.imported_history()) == imported
    finally:
        viewer.close()


def test_an_unusable_lock_directory_shows_no_draft(tmp_path, monkeypatch):
    """The route cannot be read (a relative lock directory): the passive
    viewer shows no imported rows instead of failing its reads."""
    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", "relative/locks")
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert viewer.imported_history() == ()
    finally:
        viewer.close()
    answered = view(path, workspace)
    assert answered["m"]["data"]["messages"] == []
    assert answered["t"]["data"] == {"text": None}


def test_an_unreadable_import_record_shows_no_draft(tmp_path, monkeypatch):
    """Any failure reading the import record (a malformed revision raises
    the storage's own error) leaves the committed view readable."""
    from pipy_harness.native.durable import legacy_import

    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)

    def malformed(storage):
        raise RuntimeError("malformed import record")

    monkeypatch.setattr(legacy_import, "import_record", malformed)
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert viewer.imported_history() == ()
        assert viewer.completed().messages == ()
    finally:
        viewer.close()


def test_history_that_cannot_be_seeded_shows_no_imported_rows(tmp_path):
    source, workspace = tree_with(tmp_path, *OPEN)
    path = migrate(tmp_path, source, workspace)
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert viewer.imported_history() == ()
    finally:
        viewer.close()
    assert serve(path, workspace)["m"]["data"]["messages"] == []
    assert view(path, workspace)["m"]["data"]["messages"] == []


def test_the_viewer_terminal_paints_the_imported_branch_once(tmp_path):
    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "next"), 30))
    terminal = Terminal(tmp_path)
    ui = SimpleNamespace(
        components=SimpleNamespace(
            transcript=terminal.transcript,
            chrome=SimpleNamespace(record=ExtensionChromeState()),
            screen=SimpleNamespace(render_inputs=terminal.inputs),
        )
    )
    command = DurableCommand(
        "tui",
        path,
        workspace,
        None,
        None,
        None,
        False,
        "text",
        None,
        False,
        None,
        None,
        None,
        read_only=True,
    )
    session = DurableViewerTerminal(command, ui)  # type: ignore[arg-type]
    try:
        session.connect()
    finally:
        session.disconnect()
    rows = terminal.rows()
    texts = [text for _, text in rows]
    # The imported branch (its last answer ``ready``) is painted once,
    # above the committed prompt.
    assert texts.count("ready") == 1
    assert texts.count("and now?") == 1
    assert texts.index("ready") < texts.index("next")
    assert "abandoned side" not in texts


def test_the_sdk_snapshot_starts_with_the_imported_coding_history(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PIPY_DURABLE_DEFAULT", "1")
    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    coding = [m for m in expected(source) if type(m) is not AgentSystemMessage]
    with open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, Wire()),
        tools={},
        load_context_files=False,
    ) as session:
        assert type(session).__name__ == "DurableBackedProductSession"
        snapshot = session.snapshot()
        assert list(snapshot.messages) == coding
        # Each result holds its own copy: a caller changing an imported tool
        # result's details changes no later snapshot.
        (result,) = [m for m in snapshot.messages if getattr(m, "details", None)]
        result.details["format"] = "changed"
        later = session.snapshot().messages
        assert [getattr(m, "details", None) for m in later] == [
            getattr(m, "details", None) for m in coding
        ]
        assert repr(list(later)) == repr(coding)
        # Counters and usage count this store's committed rows only, as an
        # ordinary reopen counts its own lifetime only.
        assert snapshot.user_turn_count == 0
        assert snapshot.usage.input_tokens == 0
        result = session.submit("next")
        assert list(result.messages[: len(coding)]) == coding
        tail = result.messages[len(coding) :]
        assert [type(m) for m in tail] == [AgentUserMessage, AgentAssistantMessage]
        assert result.user_turn_count == 1
    assert list(session.snapshot().messages[: len(coding)]) == coding


def test_born_and_memory_sessions_show_no_imported_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPY_DURABLE_DEFAULT", "1")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = tmp_path / "born.sqlite"

    async def create():
        product = await create_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
        )
        await product.close()

    asyncio.run(asyncio.wait_for(create(), 30))
    assert serve(path, workspace)["m"]["data"]["messages"] == []
    viewer = open_durable_viewer(path, workspace=workspace)
    try:
        assert viewer.imported_history() == ()
    finally:
        viewer.close()
    with create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, Wire()),
        tools={},
        load_context_files=False,
    ) as session:
        assert type(session).__name__ == "DurableBackedProductSession"
        assert session.snapshot().messages == ()
