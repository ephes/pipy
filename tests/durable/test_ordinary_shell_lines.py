# ruff: noqa: F811 - the shared fixtures are imported by name
"""DE44zl: ``!`` and ``!!`` lines on the ordinary durable terminal.

A ``!`` line runs as the ordinary editor runs it and its result becomes the
user message the ordinary loop appends (Pi ``bashExecutionToText``): a
``pipy.bash-execution`` record committed before it is shown, carried by
every later request, kept by a reopen, a clone and a migrated store's
reverse export. ``!!`` is shown and stored display-only (the
``bashExecution`` record RPC ``bash`` writes) and never sent. A SIGKILL
while the command runs or before its record commits leaves no record; one
after the commit leaves exactly one.

The in-process cases run ``cli.main`` in line mode; the PTY case drives the
editor of ``pipy`` itself.
"""

from __future__ import annotations

import asyncio
import io
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from test_ordinary_configuration import (  # noqa: F401 - autouse isolation
    FIRST,
    bodies,
    editor,
    isolated,
    pty_root,
    run_lines,
    users,
    wire,
    workspace,
)
from test_ordinary_tui import once, stores

from pipy_harness import durable_tui, sdk
from pipy_harness.durable_rpc import listed_messages
from pipy_harness.durable_tui_models import NOT_STARTED
from pipy_harness.native.local_shell_record import (
    BASH_EXECUTION_KIND,
    LocalShellRecord,
)
from pipy_harness.native.repl.local_shell import run_local_shell_shortcut

NAMED = ["--native-provider", "openai", "--native-model", FIRST]
SHELL_LINE_KIND = "pipy.bash-execution"
# The ordinary diagnostic of an empty line (``repl/local_shell.py``).
EMPTY = "pipy: ! needs a command, e.g. !ls (use !! to skip recording)."


def shell_line_entry(record):
    from pipy_harness.native.local_shell_record import shell_line_entry as entry

    return entry(record)


def execution_fields(record):
    from pipy_harness.native.local_shell_record import execution_fields as fields

    return fields(record)


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")


def ordinary(line: str, workspace: Path) -> str:
    """The user message the ordinary loop appends for ``line``."""
    text = run_local_shell_shortcut(
        line,
        terminal_ui=None,
        transcript=None,
        error_stream=io.StringIO(),
        cwd=workspace,
    )
    assert text is not None
    return text


def displays(store: Path, workspace: Path) -> list:
    with sdk.open_durable_sync_session(store, workspace=workspace) as session:
        return list(session.completed().displays)


# -- line mode ----------------------------------------------------------------------


@pytest.mark.parametrize("memory", [False, True], ids=["sqlite", "memory"])
def test_a_shell_line_is_context_of_every_later_request(
    tmp_path, workspace, monkeypatch, wire, keyed, memory
):
    """``!`` runs in the workspace, its rows are shown once committed and
    the next request carries the ordinary record before the prompt; a
    reopen carries it again, once."""
    (workspace / "marker.txt").write_text("x")
    extra = ["--no-session"] if memory else []
    code, out, err = run_lines(
        monkeypatch, workspace, "!ls\nprompt A\n", *NAMED, *extra
    )
    assert code == 0, err
    assert "$ ls" in err and "marker.txt" in err
    shell = ordinary("!ls", workspace)
    assert users(wire.calls[0][1]["body"]) == [shell, "prompt A"]
    assert "answer-for A" in out
    if memory:
        assert stores(tmp_path) == []
        return
    code, out, err = run_lines(monkeypatch, workspace, "prompt B\n", "-c")
    assert code == 0, err
    assert "$ ls" not in err  # line mode prints no restored history
    assert users(wire.calls[-1][1]["body"]) == [shell, "prompt A", "prompt B"]
    (store,) = stores(tmp_path)
    for _ in range(2):
        shown = displays(store, workspace)
        assert [d.kind for d in shown] == [SHELL_LINE_KIND]


@pytest.mark.parametrize("memory", [False, True], ids=["sqlite", "memory"])
def test_a_double_bang_line_is_shown_and_never_sent(
    tmp_path, workspace, monkeypatch, wire, keyed, memory
):
    extra = ["--no-session"] if memory else []
    code, _out, err = run_lines(
        monkeypatch, workspace, "!!echo hidden-text\nprompt A\n", *NAMED, *extra
    )
    assert code == 0, err
    assert "$ echo hidden-text" in err and "hidden-text\n" in err
    assert users(wire.calls[0][1]["body"]) == ["prompt A"]
    if memory:
        return
    (store,) = stores(tmp_path)
    (shown,) = displays(store, workspace)
    assert shown.kind == BASH_EXECUTION_KIND
    assert shown.data.thaw()["command"] == "echo hidden-text"
    code, _out, err = run_lines(monkeypatch, workspace, "prompt B\n", "-c")
    assert code == 0, err
    assert users(wire.calls[-1][1]["body"]) == ["prompt A", "prompt B"]


def test_exit_codes_and_an_empty_line_as_the_ordinary_loop(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    code, _out, err = run_lines(
        monkeypatch, workspace, "!exit 3\n!\n!!\nprompt A\n", *NAMED
    )
    assert code == 0, err
    assert "(exit 3)" in err
    assert err.count(EMPTY) == 2
    shell = ordinary("!exit 3", workspace)
    assert shell.endswith("Command exited with code 3")
    assert users(wire.calls[0][1]["body"]) == [shell, "prompt A"]
    assert durable_tui.ORDINARY_COMMANDS_UNAVAILABLE not in err


def test_a_positional_shell_line_runs(tmp_path, workspace, monkeypatch, wire, keyed):
    """The positional prompt ``!echo first`` runs as a typed line (it
    refused ``commands`` before DE44zl)."""
    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\n", *NAMED, "!echo first"
    )
    assert code == 0, err
    assert "$ echo first" in err
    assert users(wire.calls[0][1]["body"]) == [
        ordinary("!echo first", workspace),
        "prompt A",
    ]


def test_a_shell_line_before_a_model_runs_nothing(
    tmp_path, workspace, monkeypatch, wire
):
    """Before the store exists (DE44zk, no model) the line answers
    ``NOT_STARTED`` and the command does not run."""
    code, _out, err = run_lines(monkeypatch, workspace, "!touch ran.txt\n")
    assert code == 0, err
    assert NOT_STARTED in err
    assert not (workspace / "ran.txt").exists()
    assert wire.calls == [] and stores(tmp_path) == []


def test_rpc_lists_the_shell_line_as_the_ordinary_user_message(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """``get_messages`` (and ``get_tree``) list a ``!`` record as the user
    message the ordinary tree holds, a ``!!`` record as Pi's
    ``bashExecution``."""
    code, _out, err = run_lines(
        monkeypatch, workspace, "!echo one\n!!echo two\nprompt A\n", *NAMED
    )
    assert code == 0, err
    (store,) = stores(tmp_path)
    with sdk.open_durable_sync_session(store, workspace=workspace) as session:
        listed = [record for _, record in listed_messages(session.completed())]
    assert listed[0]["role"] == "user"
    assert listed[0]["content"] == [
        {"type": "text", "text": ordinary("!echo one", workspace)}
    ] or listed[0]["content"] == ordinary("!echo one", workspace)
    assert listed[1]["role"] == BASH_EXECUTION_KIND
    assert listed[1]["command"] == "echo two"
    assert [m["role"] for m in listed[2:]] == ["user", "assistant"]


def test_a_clone_carries_the_shell_line(tmp_path, workspace, monkeypatch, wire, keyed):
    code, _out, err = run_lines(
        monkeypatch, workspace, "!echo kept\nprompt A\n/clone\nprompt B\n", *NAMED
    )
    assert code == 0, err
    assert len(stores(tmp_path)) == 2
    shell = ordinary("!echo kept", workspace)
    assert users(wire.calls[-1][1]["body"]) == [shell, "prompt A", "prompt B"]


# -- the product: drafts, fork points, a migrated store ------------------------------


def _record(command="echo x", output="x"):
    return LocalShellRecord(command, output, 0, False, False, None)


def test_a_malformed_record_is_refused_and_writes_nothing(tmp_path, wire):
    from test_ordinary_headless import profile

    path = tmp_path / "s.sqlite"

    async def exercise():
        async with await sdk.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            good = shell_line_entry(_record())
            forged = {**good, "data": execution_fields(_record(output="other"))}
            for draft in (
                forged,
                {"kind": BASH_EXECUTION_KIND, "data": {"command": "x"}},
                {"kind": "pi.user", "model": good["model"]},
                {**good, "head": 1},
            ):
                with pytest.raises(sdk.DurableProductError, match="invalid_request"):
                    await product.record_shell(draft)

    asyncio.run(asyncio.wait_for(exercise(), 20))
    assert displays(path, tmp_path) == []


def _conversation(store: Path, workspace: Path) -> int:
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    storage = open_sqlite_storage(
        str(store), mode="open", schema_policy="validate_current"
    )
    try:
        return header(storage, store, workspace.resolve())["conversation"]
    finally:
        storage.close()


def test_fork_points_leave_out_a_shell_line(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """Pi forks at user messages only: the ordinary ``/fork`` selector
    offers the prompt, not the ``!`` record."""
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.session_children import fork_points

    code, _out, err = run_lines(monkeypatch, workspace, "!echo a\nprompt A\n", *NAMED)
    assert code == 0, err
    (store,) = stores(tmp_path)
    assert [d.kind for d in displays(store, workspace)] == [SHELL_LINE_KIND]
    cid = _conversation(store, workspace)
    storage = open_sqlite_storage(
        str(store), mode="open", schema_policy="validate_current"
    )
    try:
        texts = [text for _key, _before, text in fork_points(storage, cid)]
    finally:
        storage.close()
    assert texts == ["prompt A"]


def test_a_migrated_store_seeds_then_exports_the_shell_line(tmp_path):
    """On a migrated store the first ``!`` record seeds the imported
    history in its commit (its first write); the next request sends the
    imported branch, the record and the prompt, and the reverse export
    writes the ordinary user message (a ``!!`` record exports nothing), on
    which the ordinary loop sends the same request."""
    from generation_support import Wire
    from test_legacy_reverse_export import ordinary_on
    from test_legacy_seed import base_prompt, migrate, ordinary_request, rich_tree
    from test_legacy_seed import profile as seed_profile
    from test_legacy_staging import isolated as _staging  # noqa: F401

    from pipy_harness.native.session_migration import reverse_migration
    from pipy_harness.native.session_tree import NativeSessionTree

    source, workspace = rich_tree(tmp_path)
    expected = ordinary_request(tmp_path, source, "first")
    path = migrate(tmp_path, source, workspace, base_prompt(source, expected))
    shell = _record("echo seeded", "seeded")
    wire = Wire()

    async def exercise():
        async with await sdk.open_durable_product_session(
            path,
            workspace=workspace,
            profile=seed_profile(path.parent, wire),
            tools={},
        ) as product:
            await product.record_shell(shell_line_entry(shell))
            await product.record_shell(
                {"kind": BASH_EXECUTION_KIND, "data": execution_fields(shell)}
            )
            await product.submit("first")
            await product.resume()

    asyncio.run(asyncio.wait_for(exercise(), 30))
    sent = wire.calls[0][1]["body"]["messages"]
    imported = expected["messages"][:-1]
    from pipy_harness.native.local_shell_record import format_local_shell_record

    text = format_local_shell_record(shell)
    assert sent[: len(imported)] == imported
    assert [m["content"] for m in sent[len(imported) :]] == [text, "first"]
    frozen = source.read_bytes()
    reverse_migration(source, path, workspace=workspace)
    tree = NativeSessionTree.open(source, persist=False)
    tail = tree.entries[len(frozen.splitlines()) - 1 :]
    assert [e.message.content.value for e in tail][:2] == [text, "first"]
    after = ordinary_on(source, "third")
    assert after["messages"][:-2] == wire.calls[0][1]["body"]["messages"]


# -- SIGKILL --------------------------------------------------------------------------


CHILD = r"""
import io, os, signal, sys, threading
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
root, cut = Path(sys.argv[3]), sys.argv[4]
for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ[name] = str(root / name)
os.environ["PIPY_NATIVE_WRITER_LOCK_DIR"] = str(root / "locks")
os.environ["PIPY_NATIVE_SESSIONS_ROOT"] = str(root / "sessions")
os.environ["PIPY_NATIVE_DEFAULTS_PATH"] = str(root / "state" / "defaults.json")
os.environ["PIPY_DURABLE_DEFAULT"] = "1"
os.environ["OPENAI_API_KEY"] = "fixture-key"
from dataclasses import replace
from generation_support import Wire
from test_ordinary_headless import profile
from pipy_harness import cli, durable_tui_shell, ordinary_startup
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.durable import sqlite

def build(args, _workspace, _settings):
    # The test's ``wire`` fixture's profile: a reopen there is compatible.
    row = ProviderCatalogState(env={}).find(args.native_provider, args.native_model)
    return profile(root, Wire(), spec=replace(row, api="openai-completions"),
                   thinking="off")
ordinary_startup.startup_profile = build

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

if cut == "running":
    real = durable_tui_shell.run_local_command
    def running(command, **kwargs):
        sink = kwargs["output_sink"]
        def first(chunk):
            sink(chunk)
            if "started" in chunk:
                die()
        return real(command, **{**kwargs, "output_sink": first})
    durable_tui_shell.run_local_command = running
elif cut == "ended":
    durable_tui_shell.before_commit = die
else:
    def committed(db):
        kinds = [sqlite._decode(r[0]).get("kind") for r in db.execute("SELECT record FROM entries")]
        if "pipy.bash-execution" in kinds:
            die()
    sqlite._after_commit = committed
sys.stdin = io.StringIO("!printf started; sleep 1\nprompt never\n")
sys.stdout = io.StringIO()
cli.main(["--input-runtime", "plain", "--no-tools", "-ne",
          "--native-provider", "openai", "--native-model", "gpt-5.5",
          "--cwd", str(root / "work")])
raise AssertionError("the kill cut was not reached")
"""


@pytest.mark.parametrize("cut", ["running", "ended", "committed"])
def test_a_kill_leaves_no_record_or_exactly_one(
    tmp_path, workspace, monkeypatch, wire, keyed, cut
):
    """SIGKILL while the command runs or between its end and the commit:
    the reopen shows no record and sends none; after the commit: one
    record, sent once, shown once by independent reopens."""
    tests = Path(__file__).parent
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(tests.parents[1] / "src"),
            str(tests),
            str(tmp_path),
            cut,
        ],
        timeout=60,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result.stderr
    stored = stores(tmp_path)
    if cut != "committed":
        # The store was created at the start; the record never committed.
        (store,) = stored
        assert displays(store, workspace) == []
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n", "-c")
    assert code == 0, err
    (store,) = stores(tmp_path)
    for _ in range(2):
        shown = displays(store, workspace)
        assert len(shown) == int(cut == "committed")
    sent = users(wire.calls[-1][1]["body"])
    if cut == "committed":
        assert len(sent) == 2 and sent[1] == "prompt A"
        assert sent[0].startswith("Ran `printf started; sleep 1`")
        assert sent[0].count("started") == 2
    else:
        assert sent == ["prompt A"]
    assert len(wire.calls) == 1


# -- the editor -----------------------------------------------------------------------


def test_the_editor_runs_cancels_and_sends_shell_lines(pty_root):
    """In a real terminal: ``!echo`` is drawn from its committed record,
    Escape cancels a running ``!sleep`` (``(cancelled)``), and the prompt
    after them sends both records as the ordinary loop records them."""
    root, workspace = pty_root
    child = editor(root, workspace, *NAMED)
    try:
        assert child.event()["event"] == "launch"
        shown = child.ready_after(b"(new store)")
        child.type("!echo shell-$((1+1))\r")
        shown = child.ready_after(b"shell-2", after=shown)
        child.type("!sleep 30\r")
        shown = child.ready_after(b"$ sleep 30", after=shown)
        child.type("\x1b")
        shown = child.ready_after(b"(cancelled)", after=shown)
        child.type("prompt A\r")
        child.ready_after(b"answer-for A", after=shown)
        child.type("\x04")
        assert child.exited() == 0
        text = child.screen_text().splitlines()
    finally:
        child.close()
    once(text, "$ echo shell-$((1+1))")
    once(text, "(cancelled)")
    (sent,) = bodies(root)
    contents = [m["content"] for m in sent["messages"] if m["role"] == "user"]
    assert contents[0] == "Ran `echo shell-$((1+1))`\n```\nshell-2\n\n```"
    assert contents[1].startswith("Ran `sleep 30`")
    assert contents[1].endswith("(command cancelled)")
    assert contents[2] == "prompt A"


def test_a_compaction_may_cut_at_a_shell_line(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """Pi ``isCutPointMessage``: a ``bashExecution`` message starts a turn,
    so a summary may keep the history from it on (unlike an extension's
    next-turn note, which stays with its prompt)."""
    from pipy_harness.native.durable.compaction import (
        estimate_message_tokens,
        select_cut,
    )
    from pipy_harness.native.durable.context import read_context
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\n!echo later\nprompt B\n", *NAMED
    )
    assert code == 0, err
    (store,) = stores(tmp_path)
    cid = _conversation(store, workspace)
    storage = open_sqlite_storage(
        str(store), mode="open", schema_policy="validate_current"
    )
    try:
        view = read_context(storage, cid)
    finally:
        storage.close()
    kinds = [entry.to_tree()["kind"] for entry in view.entries]
    shell = kinds.index(SHELL_LINE_KIND)
    assert kinds[shell - 1 : shell + 2] == ["pi.assistant", SHELL_LINE_KIND, "pi.user"]
    # Keep exactly the tokens from the record on: the walk back stops at
    # the record, and it is a cut candidate.
    kept = sum(
        estimate_message_tokens(message)
        for part in view.contributions[shell:]
        for message in part
    )
    assert select_cut(view, kept) == shell


# -- review round 1 -------------------------------------------------------------------


def test_the_record_is_the_draft_as_checked(tmp_path, wire):
    """The caller's draft changed while the commit waits for the product
    control: the checked snapshot is committed, never the change."""
    from test_ordinary_headless import profile

    path = tmp_path / "s.sqlite"

    async def exercise():
        async with await sdk.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            draft = shell_line_entry(_record())
            async with product._control:
                waiting = asyncio.create_task(product.record_shell(draft))
                await asyncio.sleep(0.05)
                draft["data"]["output"] = "changed"
            await waiting

    asyncio.run(asyncio.wait_for(exercise(), 20))
    (shown,) = displays(path, tmp_path)
    assert shown.data.thaw()["output"] == "x"


def test_an_unseedable_migration_runs_no_shell_line(tmp_path):
    """The product knows at the open that the store takes no input: the
    line shows the read-only notice and the command does not run."""
    from types import SimpleNamespace

    from pipy_harness.durable_tui_shell import run_shell_line

    notices: list[str] = []

    class Session:
        _product = SimpleNamespace(imported_refusal="no seed")
        _binding = SimpleNamespace(hooks=None)
        _workspace = tmp_path

        def _not_started(self):
            return False

        def _view_refused(self):
            return False

        def notice(self, text):
            notices.append(text)

        def _editor(self):
            return False

    run_shell_line(Session(), "!touch ran.txt")  # type: ignore[arg-type]
    assert not (tmp_path / "ran.txt").exists()
    assert notices == [durable_tui.MIGRATED_READ_ONLY.format(reason="no seed")]


def test_a_command_that_cannot_start_is_not_a_cancellation(tmp_path):
    """Process creation raising (a ``user_bash`` hook's command with a NUL;
    a typed NUL is an editor hotkey) is a command that did not start: the
    ordinary error rows and no record, never a cancelled one."""
    from pipy_harness.durable_tui_shell import _execute

    class Surface:
        cwd = tmp_path
        deadline = None

        def wait(self, done, cancel):
            done.wait(10)

    result = _execute("echo a\x00b", lambda _chunk: None, Surface())  # type: ignore[arg-type]
    assert not result.started and not result.cancelled
    assert result.output.startswith("bash: ")


def test_record_shell_is_busy_during_a_resume_and_a_live_compaction(tmp_path):
    """``busy`` at the call while a resume executes (it does not wait for
    the run), and inside the commit while a conversation compaction is
    live but not driven; nothing written either time."""
    from test_compaction_product import SETTINGS, admit, both, create, turns
    from test_inbox_boundaries import Script

    path = tmp_path / "session.sqlite"

    async def exercise():
        run = Script(hold_at=3)
        wire = both(run)
        async with await create(path, wire) as p:
            await turns(p, "1", "2", "3")
            run.gate.clear()
            await p.submit("busy")
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(run.reached.wait, 10)
                with pytest.raises(sdk.DurableProductError, match="busy"):
                    await asyncio.wait_for(
                        p.record_shell(shell_line_entry(_record())), 5
                    )
            finally:
                run.gate.set()
            assert (await running).inspection.outcome == "completed"
            await asyncio.to_thread(
                admit,
                p._session,
                p._config.profile._compaction_definition(SETTINGS),
                p._conversation_id,
            )
            with pytest.raises(sdk.DurableProductError, match="busy"):
                await p.record_shell(shell_line_entry(_record()))

    asyncio.run(asyncio.wait_for(exercise(), 60))
    assert displays(path, tmp_path) == []


def test_rpc_stats_count_a_shell_line_as_a_user_message(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """``get_session_stats`` counts what ``get_messages`` lists: a ``!``
    record is a user message, a ``!!`` record none."""
    from pipy_harness.durable_rpc import session_stats

    code, _out, err = run_lines(
        monkeypatch, workspace, "!echo one\n!!echo two\nprompt A\n", *NAMED
    )
    assert code == 0, err
    (store,) = stores(tmp_path)
    with sdk.open_durable_sync_session(store, workspace=workspace) as session:
        stats = session_stats(session.completed(), store)
    assert stats["userMessages"] == 2
    assert stats["assistantMessages"] == 1
    assert stats["totalMessages"] == 4


# -- review round 2 -------------------------------------------------------------------


def test_a_model_equal_only_as_python_values_is_refused(tmp_path, wire):
    """``1.0 == 1`` and ``True == 1`` in Python, but the canonical decoder
    takes neither as the integer codec version: such a draft is refused
    and nothing is written."""
    from test_ordinary_headless import profile

    path = tmp_path / "s.sqlite"

    async def exercise():
        async with await sdk.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            for version in (1.0, True):
                draft = shell_line_entry(_record())
                draft["model"][0]["codec_version"] = version
                with pytest.raises(sdk.DurableProductError, match="invalid_request"):
                    await product.record_shell(draft)

    asyncio.run(asyncio.wait_for(exercise(), 20))
    assert displays(path, tmp_path) == []


def test_record_shell_is_busy_while_a_compaction_rebinds(tmp_path):
    """The compaction is committed and holds the control while it takes
    the route's catalog: a record is ``busy`` at the call then, it does
    not wait and write after the summary."""
    from test_compaction_product import both, create, turns

    path = tmp_path / "session.sqlite"

    async def exercise():
        async with await create(path, both()) as p:
            await turns(p, "1", "2", "3")
            entered, release = asyncio.Event(), asyncio.Event()
            original = p._config.rebind_before_compaction

            async def paused():
                entered.set()
                await release.wait()
                await original()

            p._config.rebind_before_compaction = paused
            compacting = asyncio.create_task(p.compact())
            try:
                await asyncio.wait_for(entered.wait(), 10)
                with pytest.raises(sdk.DurableProductError, match="busy"):
                    await asyncio.wait_for(
                        p.record_shell(shell_line_entry(_record())), 5
                    )
            finally:
                release.set()
            assert (await compacting).status == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 60))
    assert displays(path, tmp_path) == []


# -- review round 3 -------------------------------------------------------------------


def test_record_shell_is_busy_from_a_compactions_admission_on(tmp_path):
    """Between the compaction's admission commit and its drive the record
    is ``busy`` at the call; it does not queue and write after the
    summary."""
    from test_compaction_product import both, create, turns

    path = tmp_path / "session.sqlite"

    async def exercise():
        async with await create(path, both()) as p:
            await turns(p, "1", "2", "3")
            entered, release = asyncio.Event(), asyncio.Event()
            original = p._admit_compaction

            async def paused(*args, **kwargs):
                task = await original(*args, **kwargs)
                entered.set()
                await release.wait()
                return task

            p._admit_compaction = paused
            compacting = asyncio.create_task(p.compact())
            try:
                await asyncio.wait_for(entered.wait(), 10)
                with pytest.raises(sdk.DurableProductError, match="busy"):
                    await asyncio.wait_for(
                        p.record_shell(shell_line_entry(_record())), 5
                    )
            finally:
                release.set()
            assert (await compacting).status == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 60))
    assert displays(path, tmp_path) == []


def test_a_deeply_nested_stored_model_is_malformed():
    """A reader refuses a stored model nested past the recursion limit as
    any malformed record (``ValueError``), never ``RecursionError``."""
    from pipy_harness.native.local_shell_record import shell_line_record

    nested: list = []
    for _ in range(sys.getrecursionlimit() * 2):
        nested = [nested]
    tree = {**shell_line_entry(_record()), "model": nested}
    with pytest.raises(ValueError, match="malformed"):
        shell_line_record(tree)
