"""DE41 seeding: a migrated store's imported history becomes its model context.

The provider request after the first prompt on a migrated store must be the
one the ordinary loop sends for the same JSONL tree. Both sides run through
the same OpenAI Chat Completions adapter against a recording wire, so the
comparison is of the bodies a provider would receive.
"""

import asyncio
import io
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import SPEC, Wire
from test_legacy_staging import (  # noqa: F401 - autouse isolation fixture
    isolated,
    legacy_source,
)

from pipy_harness.durable_sync_api import open_durable_sync_session
from pipy_harness.native.agent.content import (
    ImageContent,
    ProductContent,
    TextContent,
    ThinkingContent,
)
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessageUsage,
    AgentStopReason,
    AgentSystemMessage,
    AgentToolCall,
    AgentToolDeclaration,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.coding.session import CodingSession
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.inspection_read import entries
from pipy_harness.native.durable.legacy_import import SEED_KIND
from pipy_harness.native.legacy_seed import OPEN_CALL, TOOLS
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.providers.openai_completions import (
    OpenAIChatCompletionsProvider,
)
from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    activate_staged_session,
    reverse_migration,
    stage_legacy_session,
    validate_staged_session,
)
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.sdk import (
    DurableProductError,
    DurableProviderProfile,
    open_durable_product_session,
)

IDENTITY = "de41-seed"
PIXEL = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGOQiDoBAAHIATuDM0D1"
    "AAAAAElFTkSuQmCC"
)


# The ordinary side's provider has no catalog row, so it takes images
# (``model_takes_images``); the durable model must take them too for the
# requests to agree.
IMAGE_SPEC = replace(SPEC, input=("text", "image"))


def profile(tmp_path, wire):
    return DurableProviderProfile(
        IMAGE_SPEC,
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def rich_tree(tmp_path: Path) -> tuple[Path, Path]:
    """An active branch with every shape the ordinary projection sends:
    signed thinking and tool calls, a signed tool result with an image,
    turn metadata, a compaction summary, a custom record and message, an
    aborted answer, a branch summary and a label."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tree = NativeSessionTree.create(
        workspace, session_dir=tmp_path / "sessions", session_id=IDENTITY
    )
    try:
        tree.append_model_change("openai", "gpt-test")
        tree.append_thinking_level_change("high")
        tree.append_message(AgentUserMessage(ProductContent("dropped by the cut")))
        tree.append_message(AgentAssistantMessage(ProductContent("dropped answer")))
        kept = tree.append_message(AgentUserMessage(ProductContent("look at it")))
        call = AgentToolCall(
            "call-1", "read", ProductContent('{ "path": "pixel" }'), "thought-sig"
        )
        tree.append_message(
            AgentAssistantMessage.from_blocks(
                (
                    ThinkingContent("reasoning", "thinking-sig"),
                    TextContent("reading", "text-sig"),
                    call,
                ),
                provider="openai",
                model="gpt-test",
                api="openai-completions",
                usage=AgentMessageUsage(input=7, output=3, total_tokens=10),
            )
        )
        tree.append_message(
            AgentToolResultMessage(
                "pipy-tool-1",
                "read",
                ProductContent("pixel"),
                "call-1",
                details={"format": "png"},
                blocks=(
                    TextContent("pixel", "result-sig"),
                    ImageContent(PIXEL, "image/png"),
                ),
            )
        )
        tree.append_message(AgentAssistantMessage(ProductContent("it is a pixel")))
        tree.append_compaction(
            summary="earlier: a pixel was read",
            first_kept_entry_id=kept.id,
            tokens_before=40,
        )
        tree.append_custom("extension-state", {"nested": [False, None, 1]})
        notice = tree.append_custom_message(
            "notice", "custom visible", details={"empty": []}
        )
        tree.append_message(
            AgentAssistantMessage(
                ProductContent("partial"), stop_reason=AgentStopReason.ABORTED
            )
        )
        tree.append_message(AgentUserMessage(ProductContent("abandoned side")))
        tree.branch_with_summary(notice.id, "the side path was abandoned")
        tree.append_message(AgentUserMessage(ProductContent("and now?")))
        tree.append_message(AgentAssistantMessage(ProductContent("ready")))
        tree.append_label_change(kept.id, "kept turn")
        assert tree.path is not None
        source = tree.path
    finally:
        tree.close_writer()
    (tmp_path / "stores").mkdir(mode=0o700, exist_ok=True)
    return source, workspace


def fixture_tree(tmp_path: Path) -> tuple[Path, Path]:
    """The DE41 fixture: a compaction checkpoint system message and summary,
    a custom message and an inactive branch with tools and an image."""
    return legacy_source(tmp_path)


TREES = {"rich": rich_tree, "fixture": fixture_tree}


def ordinary_request(tmp_path: Path, source: Path, prompt: str) -> dict:
    """The body the ordinary loop sends after reopening a copy of the tree."""
    copy = tmp_path / "ordinary" / source.name
    copy.parent.mkdir()
    shutil.copyfile(source, copy)
    wire = Wire()
    tree = NativeSessionTree.open(copy)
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
    shutil.rmtree(copy.parent)
    assert len(wire.calls) == 1
    return wire.calls[0][1]["body"]


def base_prompt(source: Path, body: dict) -> str:
    """The ordinary prompt without the transcript's summary suffix."""
    context = NativeSessionTree.open(source, persist=False).build_coding_context()
    system = body["messages"][0]["content"]
    if context.prior_summary is not None:
        suffix = "\n\n" + context.prior_summary
        assert system.endswith(suffix)
        system = system[: -len(suffix)]
    return system


def migrate(tmp_path, source, workspace, prompt: str = ""):
    """Stage with a template carrying ``prompt``, validate and activate."""
    destination = tmp_path / "stores" / "migrated.sqlite"
    template = snapshot_provider_request(
        ProviderRequest(prompt, "", "openai", "gpt-test", workspace.resolve())
    )
    staged = stage_legacy_session(
        source,
        destination,
        workspace=workspace,
        profile=profile(tmp_path, Wire()),
        tools={},
        request_template=template,
    )
    validate_staged_session(source, staged.path, workspace=workspace)
    activate_staged_session(source, staged.path, workspace=workspace)
    return staged.path


def stored(path: Path, workspace: Path):
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        value = header(storage, path, workspace.resolve())
        rows = entries(storage, value["conversation"])
        return value, [rows[key].to_tree() for key in sorted(rows)]
    finally:
        storage.close()


async def answer(path, workspace, wire, prompt):
    async with await open_durable_product_session(
        path, workspace=workspace, profile=profile(path.parent, wire), tools={}
    ) as product:
        await product.submit(prompt)
        result = await product.resume()
        assert result.completed is not None


@pytest.mark.parametrize("shape", sorted(TREES))
def test_first_prompt_sends_the_ordinary_request(tmp_path, shape):
    source, workspace = TREES[shape](tmp_path)
    expected = ordinary_request(tmp_path, source, "next question")
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    wire = Wire()
    asyncio.run(asyncio.wait_for(answer(path, workspace, wire, "next question"), 30))
    assert len(wire.calls) == 1
    assert wire.calls[0][1]["body"]["messages"] == expected["messages"]
    # The seed holds the ordinary projection losslessly, turn metadata,
    # details and signatures included, and is written once.
    value, rows = stored(path, workspace)
    seeds = [row for row in rows if row["kind"] == SEED_KIND]
    assert len(seeds) == 1 and rows[0] is seeds[0]
    assert value["legacy_seed"] == seeds[0]["id"]
    context = NativeSessionTree.open(source, persist=False).build_coding_context()
    decoded = [decode_canonical(item) for item in seeds[0]["model"]]
    projected = [m for m in decoded if type(m) is not AgentSystemMessage]
    assert repr(projected) == repr(list(context.messages))
    assert seeds[0]["data"].get("summary") == context.prior_summary
    # A second prompt keeps the imported context and the summary.
    second = Wire()
    asyncio.run(asyncio.wait_for(answer(path, workspace, second, "again"), 30))
    sent = second.calls[0][1]["body"]["messages"]
    assert sent[: len(expected["messages"])] == expected["messages"]
    assert [m["content"] for m in sent[len(expected["messages"]) :]] == [
        "done",
        "again",
    ]
    _, after = stored(path, workspace)
    assert [row["kind"] for row in after].count(SEED_KIND) == 1
    # Durable writes exist: rollback exports them after the frozen bytes
    # (test_legacy_reverse_export.py covers the export).
    frozen = source.read_bytes()
    assert reverse_migration(source, path, workspace=workspace).store == "jsonl"
    assert source.read_bytes().startswith(frozen) and source.read_bytes() != frozen


def test_sync_sdk_seeds_the_same_context(tmp_path):
    source, workspace = rich_tree(tmp_path)
    expected = ordinary_request(tmp_path, source, "from sync")
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    wire = Wire()
    with open_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
    ) as product:
        product.submit("from sync")
        assert product.resume().completed is not None
    assert wire.calls[0][1]["body"]["messages"] == expected["messages"]


def tree_with(tmp_path: Path, *messages) -> tuple[Path, Path]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tree = NativeSessionTree.create(
        workspace, session_dir=tmp_path / "sessions", session_id=IDENTITY
    )
    try:
        for message in messages:
            tree.append_message(message)
        assert tree.path is not None
        source = tree.path
    finally:
        tree.close_writer()
    (tmp_path / "stores").mkdir(mode=0o700, exist_ok=True)
    return source, workspace


OPEN = (
    AgentUserMessage(ProductContent("run it")),
    AgentAssistantMessage(
        ProductContent(""),
        (AgentToolCall("call-1", "bash", ProductContent("{}")),),
    ),
)
FOREIGN_TOOLS = (
    AgentSystemMessage(
        tools_added=(
            AgentToolDeclaration("bash", "Run a command", '{"type": "object"}'),
        )
    ),
    AgentUserMessage(ProductContent("hello")),
)


@pytest.mark.parametrize(
    ("messages", "reason"), [(OPEN, OPEN_CALL), (FOREIGN_TOOLS, TOOLS)]
)
def test_unrepresentable_history_refuses_with_its_reason(tmp_path, messages, reason):
    source, workspace = tree_with(tmp_path, *messages)
    path = migrate(tmp_path, source, workspace)
    wire = Wire()

    async def scenario():
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
        ) as product:
            with pytest.raises(DurableProductError) as refused:
                await product.submit("hello")
            assert refused.value.code == "imported_history"
            assert refused.value.reason == reason
            assert reason in str(refused.value)
            with pytest.raises(DurableProductError, match="imported_history"):
                await product.resume()

    asyncio.run(asyncio.wait_for(scenario(), 15))
    assert not wire.calls
    _, rows = stored(path, workspace)
    assert rows == []
    # Nothing was written, so the guarded reverse migration still applies.
    assert reverse_migration(source, path, workspace=workspace).store == "jsonl"


def test_unrepresentable_history_takes_no_model_or_setting(tmp_path):
    """DE44zk: the product names the refusal at the open, and ``configure``
    refuses a model or a setting before any write, so the store stays
    reversible; the route's start still binds (nothing is stored)."""
    source, workspace = tree_with(tmp_path, *OPEN)
    path = migrate(tmp_path, source, workspace)
    wire = Wire()

    async def scenario():
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
        ) as product:
            assert product.imported_refusal == OPEN_CALL
            for options in (
                {"thinking": "low"},
                {"auto_retry": False},
                {"profile": profile(tmp_path, wire)},
            ):
                with pytest.raises(DurableProductError) as refused:
                    await product.configure(**options)
                assert refused.value.code == "imported_history"
                assert refused.value.reason == OPEN_CALL
            await product.configure(system_prompt="start", tool_budget=3)

    asyncio.run(asyncio.wait_for(scenario(), 15))
    assert not wire.calls
    _, rows = stored(path, workspace)
    assert rows == []
    assert reverse_migration(source, path, workspace=workspace).store == "jsonl"


KILL = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_legacy_seed import profile
from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import open_durable_product_session
path, workspace, cut = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
async def run():
    product = await open_durable_product_session(
        path, workspace=workspace, profile=profile(path.parent, Wire()), tools={}
    )
    def stop(db):
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + cut + "_commit", stop)
    await product.submit("first", request_id="key")
asyncio.run(run())
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_the_first_commit_after_activation(tmp_path, cut):
    source, workspace = rich_tree(tmp_path)
    expected = ordinary_request(tmp_path, source, "first")
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            KILL,
            str(Path(__file__).parent),
            str(path),
            str(workspace),
            cut,
        ],
        timeout=30,
        env=os.environ,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        # The seed, the input and its generation commit together or not at all.
        assert db.execute("SELECT count(*) FROM entries").fetchone() == (
            2 * int(cut == "after"),
        )
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (
            int(cut == "after"),
        )
    if cut == "before":
        # Nothing committed since activation: reverse migration still applies
        # and activating again selects the same unchanged copy.
        assert reverse_migration(source, path, workspace=workspace).store == "jsonl"
        activate_staged_session(source, path, workspace=workspace)
    else:
        with pytest.raises(LegacyMigrationError, match="new writes"):
            reverse_migration(source, path, workspace=workspace)
    for attempt in range(2):
        wire = Wire()

        async def replay():
            async with await open_durable_product_session(
                path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
            ) as product:
                await product.submit("retried", request_id="key")
                if attempt == 0:
                    await product.resume()

        asyncio.run(asyncio.wait_for(replay(), 30))
        if attempt == 0:
            # The killed admission's input when it was stored, else the retry.
            first = expected["messages"][:-1] + [
                {"role": "user", "content": "first" if cut == "after" else "retried"}
            ]
            assert wire.calls[0][1]["body"]["messages"] == first
        else:
            assert not wire.calls
        _, rows = stored(path, workspace)
        assert [row["kind"] for row in rows].count(SEED_KIND) == 1
        assert rows[0]["kind"] == SEED_KIND


@pytest.mark.parametrize("reset", [False, True], ids=["seeded", "reset"])
def test_generation_sends_an_active_seed_with_its_summary(tmp_path, reset, monkeypatch):
    """Memory and SQLite: the seed's messages and summary reach the request
    exactly as ``context_request`` proves them; a head marker past the seed
    ends both, like a new compaction ends the old summary."""
    from test_context_generation import run, saved_request

    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import context_request, message_entry
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.records import EntryRecord
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    imported = [
        AgentSystemMessage(ProductContent("saved prompt")),
        AgentUserMessage(ProductContent("kept")),
        AgentAssistantMessage(ProductContent("answer")),
    ]
    seed_draft = {
        "kind": SEED_KIND,
        "model": [encode_canonical(m) for m in imported],
        "data": {"summary": "the earlier turns"},
    }
    tail = [AgentUserMessage(ProductContent("next"))]
    drafts = [seed_draft, *tail]
    if reset:
        drafts.append({"kind": "reset", "head": "self"})
        drafts.append(AgentUserMessage(ProductContent("after reset")))
    for backend in ("memory", "sqlite"):
        store = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(tmp_path / f"{backend}.sqlite"), mode="create")
        )
        session = Session(store)
        try:
            _wire, observed = run(session, tmp_path / backend, drafts)
        finally:
            session.close(timeout=10)
        request = saved_request(observed)
        if reset:
            assert request.system_prompt == "system"
            assert [m.content.value for m in request.messages] == ["after reset"]
            continue
        assert request.system_prompt == "saved prompt\n\nthe earlier turns"
        assert list(request.messages) == [*imported[1:], *tail]
        records = tuple(
            EntryRecord({**draft, "id": index, "conversationId": 1})
            for index, draft in enumerate(
                [seed_draft, *(message_entry(m) for m in tail)], 1
            )
        )
        template = snapshot_provider_request(
            ProviderRequest("system", "input", "openai", "gpt-test", tmp_path)
        ).request
        proven = context_request(template, records)
        assert proven.system_prompt == request.system_prompt
        assert proven.messages == request.messages
        assert proven.system_messages == request.system_messages


def test_the_seed_kind_is_reserved_and_every_reason_survives_the_error():
    """A placed application write cannot pose as a seed, and every refusal
    reason the seed proof gives reaches the product error intact."""
    from pipy_harness.native import legacy_seed
    from pipy_harness.native.durable.inbox import supported_write
    from pipy_harness.native.durable.product_values import IMPORTED_REASONS

    user = [encode_canonical(AgentUserMessage(ProductContent("hi")))]
    assert supported_write({"kind": "app.note", "model": user})
    assert not supported_write({"kind": SEED_KIND, "model": user})
    assert not supported_write({"kind": SEED_KIND, "data": {"summary": "x"}})
    reasons = {
        getattr(legacy_seed, name)
        for name in (
            "UNREADABLE",
            "UNREPLAYABLE",
            "UNENCODABLE",
            "OPEN_CALL",
            "TOOLS",
            "UNSENDABLE",
            "DIFFERENT",
        )
    }
    assert reasons == IMPORTED_REASONS
    for reason in reasons:
        error = DurableProductError("imported_history", reason=reason)
        assert error.reason == reason and error.detail.endswith(reason)
    assert DurableProductError("imported_history", reason="other").reason is None
