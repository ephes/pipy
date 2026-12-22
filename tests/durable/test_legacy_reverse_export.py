"""DE41 reverse migration after new durable writes: export them to the tree.

A migrated store that answered prompts after its seed is reselected only
through a validated export: the frozen tree's bytes followed by one native
message record per new durable entry, proven to send the request the store
would send, written over the tree in one rename and selected by the next
route generation.
"""

import asyncio
import hashlib
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from test_legacy_seed import IDENTITY as SEEDED
from test_legacy_seed import (
    answer,
    base_prompt,
    migrate,
    ordinary_request,
    rich_tree,
    stored,
    tree_with,
)
from test_legacy_staging import (  # noqa: F401 - autouse isolation fixture
    isolated,
    legacy_source,
)
from test_legacy_validation import commit

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.legacy_export import (
    EXPORT_ID_PREFIX,
    LIVE,
    LOSSY,
    UNREPRESENTABLE,
    ExportRefused,
    export_store,
    frozen_history,
)
from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    activate_staged_session,
    reverse_migration,
)
from pipy_harness.native.session_routes import SessionMigrated, read_route
from pipy_harness.native.session_tree import MessageEntry, NativeSessionTree
from pipy_harness.native.session_tree_commands import delete_native_session
from pipy_harness.native.session_writer_fence import LegacyWriterBusy
from pipy_harness.sdk import DurableProductError, open_durable_product_session


def fixture_tree(tmp_path):
    return legacy_source(tmp_path)


TREES = {"rich": rich_tree, "fixture": fixture_tree}


def prompted(tmp_path, shape="rich", prompts=("first", "second")):
    """Migrate a tree and answer ``prompts`` on the store; return the facts."""
    source, workspace = TREES[shape](tmp_path)
    frozen = source.read_bytes()
    expected = ordinary_request(tmp_path, source, prompts[0])
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    wires = []
    for prompt in prompts:
        wire = Wire()
        asyncio.run(asyncio.wait_for(answer(path, workspace, wire, prompt), 30))
        wires.append(wire)
    return source, workspace, path, frozen, expected, wires


def identity_of(source: Path) -> str:
    return NativeSessionTree.open(source, persist=False).header.id


def assert_exported(source, path, workspace, frozen, generation=2):
    route = read_route(identity_of(source))
    assert route is not None and route.store == "jsonl"
    assert route.path == str(source.resolve()) and route.generation == generation
    raw = source.read_bytes()
    assert route.sha256 == hashlib.sha256(raw).hexdigest()
    # The frozen bytes are kept exactly; only new records follow them.
    assert raw.startswith(frozen) and raw != frozen
    # The store is no longer a product session and older handles cannot
    # reselect it.
    with pytest.raises(DurableProductError, match="staged_import"):
        asyncio.run(
            asyncio.wait_for(
                open_durable_product_session(path, workspace=workspace, tools={}),
                15,
            )
        )
    return route


def ordinary_on(source: Path, prompt: str) -> dict:
    """The body the ordinary loop sends on the selected tree itself."""
    import io

    from pipy_harness.native.coding.session import CodingSession
    from pipy_harness.native.providers.openai_completions import (
        OpenAIChatCompletionsProvider,
    )

    wire = Wire()
    tree = NativeSessionTree.open(source)
    try:
        CodingSession(
            provider=OpenAIChatCompletionsProvider(
                model_id="gpt-test", api_key="fixture-key", http_client=wire
            ),
            native_session=tree,
        ).run(
            workspace_root=Path(tree.header.cwd),
            input_stream=io.StringIO(prompt + "\n/exit\n"),
            output_stream=io.StringIO(),
            error_stream=io.StringIO(),
        )
    finally:
        tree.close_writer()
    assert len(wire.calls) == 1
    return wire.calls[0][1]["body"]


def exported_messages(source: Path, frozen: bytes):
    """The entries after the frozen ones, in append order."""
    tree = NativeSessionTree.open(source, persist=False)
    return tree.entries[len(frozen.splitlines()) - 1 :]


@pytest.mark.parametrize("shape", sorted(TREES))
def test_reverse_exports_new_writes_and_the_tree_sends_the_same_request(
    tmp_path, shape
):
    source, workspace, path, frozen, expected, wires = prompted(tmp_path, shape)
    _, rows = stored(path, workspace)
    route = reverse_migration(source, path, workspace=workspace)
    assert assert_exported(source, path, workspace, frozen) == route
    # One native message per durable entry after the seed, chained after the
    # frozen leaf, addressable by the durable entry ID.
    tail = exported_messages(source, frozen)
    assert [e.id for e in tail] == [f"{EXPORT_ID_PREFIX}{r['id']}" for r in rows[1:]]
    assert all(type(e) is MessageEntry for e in tail)
    tree = NativeSessionTree.open(source, persist=False)
    leaf = tree.entries[len(frozen.splitlines()) - 2].id
    assert tail[0].parent_id == leaf
    assert [e.parent_id for e in tail[1:]] == [e.id for e in tail[:-1]]
    assert [getattr(e.message.content, "value", None) for e in tail] == [
        "first",
        "done",
        "second",
        "done",
    ]
    # The ordinary loop on the exported tree sends what the store sent,
    # followed by the last answer and the new prompt.
    after = ordinary_on(source, "third")
    sent = wires[1].calls[0][1]["body"]["messages"]
    assert after["messages"][:-2] == sent
    assert [m["content"] for m in after["messages"][-2:]] == ["done", "third"]
    assert sent[: len(expected["messages"]) - 1] == expected["messages"][:-1]
    # The tree is a native writer again (``ordinary_on`` appended to it), and
    # repeating the rollback returns the same record.
    assert reverse_migration(source, path, workspace=workspace) == route
    # The old store cannot be activated again: it holds execution state and
    # the tree changed since it was staged.
    with pytest.raises(LegacyMigrationError, match="execution state|source changed"):
        activate_staged_session(source, path, workspace=workspace)
    assert read_route(identity_of(source)) == route


def test_reverse_without_new_writes_keeps_the_frozen_bytes(tmp_path):
    # The guarded path still applies before the first durable write.
    source, workspace = rich_tree(tmp_path)
    frozen = source.read_bytes()
    path = migrate(tmp_path, source, workspace)
    route = reverse_migration(source, path, workspace=workspace)
    assert route.store == "jsonl" and source.read_bytes() == frozen


def memory_copy(path: Path, workspace: Path):
    """The same header, import and entries in a MemoryStorage store."""
    from pipy_harness.native.durable.legacy_import import read_import, write_import
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    value, rows = stored(path, workspace)
    raw = open_sqlite_storage(str(path), mode="open", schema_policy="validate_current")
    try:
        record, lines = read_import(raw)
    finally:
        raw.close()
    memory = MemoryStorage()
    session = Session(memory)

    def copy(tx):
        cid = tx.create_conversation({"kind": "ownerless"}).id
        record_value = {k: v for k, v in record.items() if k != "count"}
        write_import(tx, record_value, lines)
        ids = [
            tx.append_entry(
                cid,
                # Task provenance needs its task; only the seed keeps data.
                {
                    k: v
                    for k, v in row.items()
                    if k in ("kind", "model") or (k == "data" and row is rows[0])
                },
            ).id
            for row in rows
        ]
        return {**value, "conversation": cid, "legacy_seed": ids[0]}

    # The product header's run bookkeeping is not copied; the export reads
    # only the conversation, its seed and the import.
    return session, memory, session.commit(copy)


def test_memory_and_sqlite_export_the_same_history(tmp_path):
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, path, frozen, _expected, _wires = prompted(tmp_path)
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        value = header(storage, path, workspace.resolve())
        assert frozen_history(storage) == frozen
        from_sqlite = export_store(storage, value, frozen)
    finally:
        storage.close()
    session, memory, value = memory_copy(path, workspace)
    try:
        assert frozen_history(memory) == frozen
        from_memory = export_store(memory, value, frozen)
    finally:
        session.close(timeout=10)
    assert from_sqlite.entries == from_memory.entries == 4

    def shape(raw):
        import json

        records = [
            json.loads(line) for line in raw.splitlines()[len(frozen.splitlines()) :]
        ]
        return [
            {k: v for k, v in r.items() if k not in ("id", "parentId", "timestamp")}
            for r in records
        ]

    assert from_sqlite.raw.startswith(frozen) and from_memory.raw.startswith(frozen)
    assert shape(from_sqlite.raw) == shape(from_memory.raw)


def answer_thinking(path: Path, workspace: Path, wire: Wire, prompt: str) -> None:
    """Answer ``prompt`` with a reasoning model at a requested level."""
    from dataclasses import replace

    from test_legacy_seed import IMAGE_SPEC

    from pipy_harness.sdk import DurableProviderProfile

    profile = DurableProviderProfile(
        replace(IMAGE_SPEC, reasoning=True),
        auth_path=path.parent / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        thinking="medium",
    )

    async def run() -> None:
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile, tools={}
        ) as product:
            await product.submit(prompt)
            assert (await product.resume()).completed is not None

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_requested_thinking_level_is_exported_losslessly(tmp_path):
    """A reasoning model's answer records the level its request asked for
    (U50, Pi ``thinkingLevel``). The native record keeps it, so the export
    proves on Memory and SQLite and the tree holds it (found by the DE44g
    live rehearsal: every live answer carried a level and reverse refused)."""
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    source, workspace = rich_tree(tmp_path)
    frozen = source.read_bytes()
    expected = ordinary_request(tmp_path, source, "first")
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    answer_thinking(path, workspace, Wire(), "first")
    _, rows = stored(path, workspace)
    levels = [
        decode_canonical(row["model"][0]).thinking_level
        for row in rows
        if row["kind"] == "pi.assistant"
    ]
    assert levels == ["medium"]
    session, memory, value = memory_copy(path, workspace)
    try:
        from_memory = export_store(memory, value, frozen)
    finally:
        session.close(timeout=10)
    assert b'"thinkingLevel": "medium"' in from_memory.raw
    reverse_migration(source, path, workspace=workspace)
    assert_exported(source, path, workspace, frozen)
    (exported,) = [
        e.message
        for e in exported_messages(source, frozen)
        if isinstance(e.message, AgentAssistantMessage)
    ]
    assert exported.thinking_level == "medium"


def test_live_task_refuses_and_keeps_the_route(tmp_path):
    from test_legacy_seed import KILL

    source, workspace = rich_tree(tmp_path)
    frozen = source.read_bytes()
    path = migrate(tmp_path, source, workspace)
    # Killed right after the first admission commit: its generation is live.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            KILL,
            str(Path(__file__).parent),
            str(path),
            str(workspace),
            "after",
        ],
        timeout=30,
        env=os.environ,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    route = read_route(SEEDED)
    with pytest.raises(LegacyMigrationError, match="new writes") as refused:
        reverse_migration(source, path, workspace=workspace)
    assert LIVE in str(refused.value)
    assert read_route(SEEDED) == route and source.read_bytes() == frozen


@pytest.mark.parametrize(
    "draft",
    [
        {"kind": "app.note", "data": {"x": 1}},
        {"kind": "reset", "head": "self"},
        {
            "kind": "pi.user",
            "model": [encode_canonical(AgentUserMessage(ProductContent("x")))],
            "data": {"extra": True},
        },
        {
            "kind": "pi.user",
            "model": [encode_canonical(AgentAssistantMessage(ProductContent("x")))],
        },
    ],
    ids=["application", "head", "extra-data", "wrong-kind"],
)
def test_entry_without_a_native_form_refuses(tmp_path, draft):
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, path, workspace.resolve())["conversation"]
    finally:
        storage.close()
    commit(path, lambda tx: tx.append_entry(cid, draft))
    route = read_route(SEEDED)
    with pytest.raises(LegacyMigrationError, match="new writes") as refused:
        reverse_migration(source, path, workspace=workspace)
    assert UNREPRESENTABLE in str(refused.value)
    assert read_route(SEEDED) == route and source.read_bytes() == frozen


def test_a_user_message_with_images_has_no_native_form(tmp_path):
    """DE44n: the native session file stores a user message's text only, so
    a durable RPC input with images refuses reverse migration."""
    from pipy_harness.native.agent.content import ImageContent
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, path, workspace.resolve())["conversation"]
    finally:
        storage.close()
    message = AgentUserMessage(
        ProductContent("look"), (ImageContent("iVBORw0KGgo=", "image/png"),)
    )
    draft = {"kind": "pi.user", "model": [encode_canonical(message)]}
    commit(path, lambda tx: tx.append_entry(cid, draft))
    route = read_route(SEEDED)
    with pytest.raises(LegacyMigrationError, match="new writes") as refused:
        reverse_migration(source, path, workspace=workspace)
    assert LOSSY in str(refused.value)
    assert read_route(SEEDED) == route and source.read_bytes() == frozen


def test_export_refusal_carries_its_reason():
    error = ExportRefused(LIVE)
    assert error.reason == LIVE and str(error) == LIVE


def test_tree_changed_outside_the_fence_refuses(tmp_path):
    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    route = read_route(SEEDED)
    # Only a writer outside the fence (an older binary) can append now.
    with source.open("a") as handle:
        handle.write(
            '{"type":"session_info","id":"late","parentId":null,'
            '"timestamp":"2026-01-01T00:00:00Z","name":"late"}\n'
        )
    with pytest.raises(LegacyMigrationError, match="frozen native session changed"):
        reverse_migration(source, path, workspace=workspace)
    assert read_route(SEEDED) == route


def test_stale_snapshot_is_never_reselected(tmp_path):
    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    # A stale picker's copy and a hard link both keep the frozen bytes.
    copy = source.with_name("stale-copy.jsonl")
    copy.write_bytes(frozen)
    link = source.with_name("stale-link.jsonl")
    os.link(source, link)
    reverse_migration(source, path, workspace=workspace)
    assert link.read_bytes() == frozen
    for stale in (copy, link):
        with pytest.raises(SessionMigrated, match="another tree"):
            NativeSessionTree.open(stale)
        deleted, message = delete_native_session(stale, expected_id=SEEDED)
        assert not deleted and "another tree" in message
    with pytest.raises(LegacyMigrationError, match="another tree"):
        reverse_migration(copy, path, workspace=workspace)


PROCESS = """
import sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pipy_harness.native.session_migration as migration
import pipy_harness.native.session_routes as routes
cut, source, store, workspace = sys.argv[2], *map(Path, sys.argv[3:6])
def hold(*args):
    print("ready", flush=True)
    threading.Event().wait(120)
    raise AssertionError("SIGKILL was not delivered")
def after(real):
    def run(*args):
        real(*args)
        hold()
    return run
if cut == "before_replace":
    migration._install_tree = hold
elif cut == "after_replace":
    migration._install_tree = after(migration._install_tree)
elif cut == "route_replace":
    routes._replace = hold
else:
    migration.publish_route = after(migration.publish_route)
migration.reverse_migration(source, store, workspace=workspace)
"""

CUTS = ["before_replace", "after_replace", "route_replace", "after_publish"]


@pytest.mark.parametrize("cut", CUTS)
def test_races_and_process_death_at_every_export_cut(tmp_path, cut):
    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    route = read_route(SEEDED)
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            PROCESS,
            str(Path(__file__).parent),
            cut,
            str(source),
            str(path),
            str(workspace),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "ready\n"
        # An open writer, a second migrator and a stale picker all race the
        # rollback and are refused while it holds both sides.
        with pytest.raises(LegacyWriterBusy):
            NativeSessionTree.open(source)
        with pytest.raises(LegacyWriterBusy):
            reverse_migration(source, path, workspace=workspace)
        with pytest.raises(LegacyWriterBusy):
            activate_staged_session(source, path, workspace=workspace)
        deleted, _ = delete_native_session(source, expected_id=SEEDED)
        assert not deleted and source.exists()
        with pytest.raises(DurableProductError, match="store_guard_held|busy"):
            asyncio.run(
                asyncio.wait_for(
                    open_durable_product_session(path, workspace=workspace, tools={}),
                    15,
                )
            )
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    if cut in ("route_replace", "after_publish") and read_route(SEEDED) != route:
        # The record was replaced before death: the export is selected.
        selected = assert_exported(source, path, workspace, frozen)
    else:
        # The store is still the writer; the tree is frozen or holds an
        # export nothing selects, and no native writer is admitted.
        assert read_route(SEEDED) == route
        if cut == "before_replace":
            assert source.read_bytes() == frozen
        else:
            assert source.read_bytes().startswith(frozen)
        with pytest.raises(SessionMigrated):
            NativeSessionTree.open(source)
        # The store keeps taking writes; a later rollback exports them too.
        wire = Wire()
        asyncio.run(asyncio.wait_for(answer(path, workspace, wire, "later"), 30))
        selected = reverse_migration(source, path, workspace=workspace)
        assert assert_exported(source, path, workspace, frozen) == selected
        tail = exported_messages(source, frozen)
        assert [getattr(e.message.content, "value", None) for e in tail] == [
            "one",
            "done",
            "later",
            "done",
        ]
    assert reverse_migration(source, path, workspace=workspace) == selected
    assert not list(source.parent.glob(".pipy-export-*")) or cut == "before_replace"
    NativeSessionTree.open(source).close_writer()


def test_unanswered_open_call_tail_is_refused(tmp_path):
    """A store whose history the ordinary loop would send differently (an
    assistant tool call with no result) is refused, not exported lossy."""
    from pipy_harness.native.agent.messages import AgentToolCall
    from pipy_harness.native.durable.generation import message_entry
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace = tree_with(
        tmp_path,
        AgentUserMessage(ProductContent("hi")),
        AgentAssistantMessage(ProductContent("hello")),
    )
    frozen = source.read_bytes()
    path = migrate(tmp_path, source, workspace)
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "go"), 30))
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, path, workspace.resolve())["conversation"]
    finally:
        storage.close()
    call = AgentAssistantMessage(
        ProductContent(""), (AgentToolCall("call-9", "bash", ProductContent("{}")),)
    )
    commit(path, lambda tx: tx.append_entry(cid, message_entry(call)))
    with pytest.raises(LegacyMigrationError, match="new writes"):
        reverse_migration(source, path, workspace=workspace)
    assert source.read_bytes() == frozen


def test_host_document_refuses(tmp_path):
    """A host commit's ``host.<name>`` document (DE43e) has no native form;
    rollback refuses rather than leave it behind in a store nothing opens."""
    from pipy_harness.durable_product_host import _host_document
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.legacy_export import HOST_STATE

    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, path, workspace.resolve())["conversation"]
    finally:
        storage.close()
    commit(
        path,
        lambda tx: tx.doc(_host_document("notes"), conversation_id=cid).update(
            {"kept": True}
        ),
    )
    route = read_route(SEEDED)
    with pytest.raises(LegacyMigrationError, match="new writes") as refused:
        reverse_migration(source, path, workspace=workspace)
    assert HOST_STATE in str(refused.value)
    assert read_route(SEEDED) == route and source.read_bytes() == frozen


def test_a_tool_result_exports_without_its_structured_content(tmp_path):
    """Pi keeps ``structuredContent`` on the tool result and leaves it out of
    the message it stores; the native record has no field for it. Every MCP
    result carries one (DE44l: the ordinary routes bind MCP tools), so the
    export writes the result without it, as the ordinary session file holds
    it, and proves the rest on Memory and SQLite (found by DE44l's
    rehearsal: reverse refused after an MCP call)."""
    from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
    from pipy_harness.native.agent.messages import (
        AgentToolCall,
        AgentToolResultMessage,
    )
    from pipy_harness.native.durable.generation import message_entry
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, path, frozen, _e, _w = prompted(tmp_path, prompts=("one",))
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, path, workspace.resolve())["conversation"]
    finally:
        storage.close()
    call = AgentAssistantMessage(
        ProductContent(""),
        (AgentToolCall("call-9", "mcp__srv__echo", ProductContent('{"x": 2}')),),
    )
    result = AgentToolResultMessage(
        "pipy-tool-9",
        "mcp__srv__echo",
        ProductContent('{"x": 2}'),
        "call-9",
        details={"server": "srv", "tool": "echo"},
        structured_content={"content": [{"type": "text", "text": '{"x": 2}'}]},
    )
    commit(
        path,
        lambda tx: [
            tx.append_entry(cid, message_entry(call)),
            tx.append_entry(cid, message_entry(result)),
            tx.append_entry(
                cid, message_entry(AgentAssistantMessage(ProductContent("done")))
            ),
        ],
    )
    session, memory, value = memory_copy(path, workspace)
    try:
        from_memory = export_store(memory, value, frozen)
    finally:
        session.close(timeout=10)
    assert b"structured" not in from_memory.raw
    reverse_migration(source, path, workspace=workspace)
    assert_exported(source, path, workspace, frozen)
    assert b"structured" not in source.read_bytes()
    (exported,) = [
        e.message
        for e in exported_messages(source, frozen)
        if isinstance(e.message, AgentToolResultMessage)
    ]
    assert exported.structured_content is NO_STRUCTURED_CONTENT
    assert exported.details == {"server": "srv", "tool": "echo"}
    assert exported.content.value == '{"x": 2}'


def test_an_input_s_reference_text_is_sent_and_never_exported(tmp_path):
    """DE44t: an input admitted with ``@path`` provider text (the ordinary
    routes' excerpts) sends it in its run; the reverse export writes the
    typed text, as the ordinary session file stores it, and refuses
    nothing for the record of the finished run."""
    from test_legacy_seed import profile

    source, workspace = rich_tree(tmp_path)
    frozen = source.read_bytes()
    expected = ordinary_request(tmp_path, source, "read @notes.txt")
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    wire = Wire()
    excerpt = "read @notes.txt\n\nSECRET-EXCERPT"

    async def referenced() -> None:
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile(path.parent, wire), tools={}
        ) as product:
            await product.submit("read @notes.txt", provider_text=excerpt)
            assert (await product.resume()).completed is not None

    asyncio.run(asyncio.wait_for(referenced(), 30))
    (call,) = wire.calls
    users = [m for m in call[1]["body"]["messages"] if m["role"] == "user"]
    assert users[-1]["content"] == excerpt
    reverse_migration(source, path, workspace=workspace)
    tail = exported_messages(source, frozen)
    assert [getattr(e.message.content, "value", None) for e in tail] == [
        "read @notes.txt",
        "done",
    ]
    assert b"SECRET-EXCERPT" not in source.read_bytes()
