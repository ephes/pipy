"""DE44f: the plain interactive ``pipy`` and its ``-r`` picker on the
durable product.

An interactive start reads ``PIPY_DURABLE_DEFAULT`` once and selects its
session through the DE44a selector before any executor exists. Under ``1``
a new session is a born-durable SQLite store in the workspace bucket
(Memory with ``--no-session``) and ``-r`` on a terminal opens one picker
over both session kinds; an existing durable store opens durably under
either value; a legacy JSONL selection keeps the ordinary TUI. A durable
selection is driven by the DE42 terminal session (committed rows, Escape,
``/compact``, ``/tree``) with DE44c's binding (no model tools, no
extensions); ``/fork`` and ``/clone`` refuse (an ordinary fork makes a new
session file, DE44a2). A migrated session paints its imported branch once above
its durable rows (DE41 presentation). Every flag the binding cannot keep
refuses by name before any session write.

The in-process cases replace the terminal driver with a recorder that opens
the binding; the PTY cases run ``pipy`` itself with a private HOME, config,
theme, session root and lock directory (the ``test_tui_process`` harness).
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import signal
import sqlite3
import subprocess
import time
import types
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from test_legacy_seed import answer, migrate, rich_tree, stored, tree_with
from test_legacy_seed import profile as image_profile
from test_ordinary_headless import profile
from test_tui_process import (
    PRELUDE,
    READY,
    RELEASED,
    TuiChild,
    restored,
    screen_rows,
)

from pipy_harness import cli, durable_tui, ordinary_selection, tui_durable
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.legacy_seed import transcript
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.sdk import open_durable_product_session

ENV = "PIPY_DURABLE_DEFAULT"
BASE = ["--no-tools", "-ne"]
# DE44i: the ordinary default, the built-in tools.
TOOLS = ["-ne"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def wire(tmp_path, monkeypatch):
    """Offline test injection: the profile the ordinary route builds."""
    from pipy_harness import ordinary_startup

    value = Wire()
    monkeypatch.setattr(
        ordinary_startup,
        "startup_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    return value


class Ordinary(Exception):
    """The ordinary interactive composition was reached."""


@pytest.fixture
def terminal(monkeypatch):
    """A terminal on both streams; the driver records each binding it gets,
    opens it on a fresh loop and closes it again."""
    driven = []

    def drive(binding, *, initial=None, failure=None):
        async def open_and_close():
            product, host = await binding.open(lambda _line: None)
            assert host is None
            await product.close()

        asyncio.run(asyncio.wait_for(open_and_close(), 30))
        driven.append((binding, initial))
        return 0

    def ordinary(args):
        raise Ordinary(args)

    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(ordinary_selection, "_stderr_is_tty", lambda: True)
    monkeypatch.setattr(durable_tui, "run_terminal", drive)
    monkeypatch.setattr(cli, "_resolve_native_startup_session", ordinary)
    return driven


class Stdin(io.StringIO):
    def isatty(self):
        return True


def run(monkeypatch, workspace, *argv):
    err = io.StringIO()
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", Stdin(""))
    code = cli.main([*argv, "--cwd", str(workspace)])
    return code, err.getvalue()


def session_files(root):
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.suffix in (".sqlite", ".jsonl") and p.name != "effects.sqlite"
    )


def stores(root):
    return [
        p for p in (root / "sessions").rglob("*.sqlite") if p.name != "effects.sqlite"
    ]


# -- selection and refusals ----------------------------------------------------


def test_legacy_policy_keeps_the_ordinary_tui(
    tmp_path, workspace, monkeypatch, terminal
):
    # DE44h: only 0 keeps it; the variable absent is durable.
    monkeypatch.setenv(ENV, "0")
    with pytest.raises(Ordinary):
        run(monkeypatch, workspace, *BASE)
    assert terminal == [] and session_files(tmp_path) == []


def test_a_new_session_is_a_born_durable_store_continued_under_either_value(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, *BASE)
    assert code == 0, err
    ((binding, initial),) = terminal
    (store,) = stores(tmp_path)
    assert binding.created and binding.store == store and initial is None
    assert binding.workspace == workspace.resolve()
    assert not list(tmp_path.rglob("*.jsonl"))
    # ``-c`` under 0 reopens the same store durably: an existing binding wins.
    monkeypatch.setenv(ENV, "0")
    code, err = run(monkeypatch, workspace, "-c", *BASE, "hello")
    assert code == 0, err
    binding, initial = terminal[-1]
    assert not binding.created and binding.store == store
    assert initial == "hello" and stores(tmp_path) == [store]
    assert wire.calls == []


@pytest.mark.parametrize(("flags", "tools"), [(BASE, {}), (["-ne"], None)])
def test_the_binding_keeps_its_tools_for_session_children(
    workspace, monkeypatch, terminal, wire, flags, tools
):
    """A fork, clone, new sibling or switch binds the lifetime's tools
    (DE44i with DE44a2): the terminal binding carries them."""
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, *flags)[0] == 0
    binding = terminal[-1][0]
    assert binding.outer_sessions and binding.tools == tools


def test_no_session_runs_on_memory_without_session_files(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, "--no-session", *BASE)
    assert code == 0, err
    ((binding, _),) = terminal
    assert binding.store is None and binding.created
    assert session_files(tmp_path) == []


@pytest.mark.parametrize(
    ("argv", "capability"),
    [
        # DE44l: tool selections and extensions bind the ordinary catalog
        # (test_ordinary_extension_catalog.py); code mode is not bound.
        # DE44m: the tool budget, ``--api-key``, skills and templates resolve
        # as in the ordinary run; a typed ``/name`` no resource claims still
        # refuses (test_ordinary_start.py); a shell line runs since DE44zl
        # (test_ordinary_shell_lines.py).
        ([*BASE, "/compact"], "commands"),
        # The terminal strips a typed line before it recognises a command.
        ([*BASE, "  /compact"], "commands"),
    ],
)
def test_unbound_options_refuse_by_name_before_any_file(
    tmp_path, workspace, monkeypatch, terminal, wire, argv, capability
):
    monkeypatch.setenv(ENV, "1")
    (workspace / "notes.txt").write_text("private")
    code, err = run(monkeypatch, workspace, *argv)
    assert code == 2, err
    assert f"{capability} is not supported" in err
    assert terminal == [] and session_files(tmp_path) == []


def test_a_typed_reference_resolves_as_in_the_ordinary_tui(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    """DE44t: the initial and every typed prompt resolve their ``@path``
    references (the excerpt is the provider text, the typed text is
    stored); a skipped reference's line keeps its one ordinary prefix."""
    import sys

    monkeypatch.setenv(ENV, "1")
    (workspace / "notes.txt").write_text("private")
    prompt = "read @notes.txt @gone"
    code, err = run(monkeypatch, workspace, *BASE, prompt)
    assert code == 0, err
    ((binding, initial),) = terminal
    assert initial == prompt
    admitted = binding.resolve(prompt)
    assert admitted.text == prompt and admitted.content == prompt
    assert "private" in (admitted.provider_text or "")
    # Before the terminal paints, a line goes to stderr with one prefix.
    notices = tui_durable._Notices()
    notices("pipy: @gone reference skipped: missing.")
    notices("Durable report: x")
    assert sys.stderr.getvalue().endswith(
        "pipy: @gone reference skipped: missing.\npipy: Durable report: x\n"
    )


def test_the_terminal_admits_the_provider_text(monkeypatch):
    from pipy_harness.ordinary_start import OrdinaryInput

    calls = []

    class Product:
        async def submit(self, content, **options):
            calls.append((content, options))

        async def admit_held_inputs(self):
            return ()  # nothing an extension queued (DE44zg)

    async def settled(_feed):
        return None

    ran = types.SimpleNamespace(status="completed")

    async def resumed():
        return ran

    monkeypatch.setattr(durable_tui, "_settle_view", settled)
    session = object.__new__(durable_tui.DurableTerminalSession)
    session._product, session._feed, session._resume = Product(), object(), resumed
    admitted = OrdinaryInput("t @a", provider_text="t @a\n\nexcerpt")
    assert asyncio.run(session._turn(admitted)) is ran
    assert calls == [
        (
            "t @a",
            {
                "when_busy": "reject",
                "provider_text": "t @a\n\nexcerpt",
                "held_mark": None,
            },
        )
    ]


def test_an_oversized_text_with_an_image_refuses_as_the_text_alone():
    """A prompt over the input limit with an ``@image:`` refuses
    ``invalid_request`` as the product refuses the text alone, never a raw
    construction error (DE44t)."""
    from pipy_harness.native.agent.content import ImageContent
    from pipy_harness.native.durable.product_values import DurableProductError
    from pipy_harness.ordinary_start import OrdinaryInput

    text = "x" * (AgentUserMessage.CONTENT_MAX_LENGTH + 1)
    admitted = OrdinaryInput(text, images=(ImageContent("aGk=", "image/png"),))
    with pytest.raises(DurableProductError) as refused:
        admitted.content  # noqa: B018 - the property refuses
    assert refused.value.code == "invalid_request"


@pytest.mark.parametrize("flags", [[], ["--no-session"]])
def test_the_builtin_tools_are_bound_with_the_ordinary_stops(
    tmp_path, workspace, monkeypatch, terminal, wire, flags
):
    from pipy_harness.native.durable import tool_stops
    from pipy_harness.native.durable.inspection_read import peek_document
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, *flags, *TOOLS)
    assert code == 0, err
    ((binding, _),) = terminal
    if flags:
        assert binding.store is None and session_files(tmp_path) == []
        return
    (store,) = stores(tmp_path)
    storage = open_sqlite_storage(str(store), mode="open")
    try:
        stops = peek_document(storage, tool_stops.TOOL_STOPS, None)
    finally:
        storage.close()
    assert stops is not None and stops["value"] == {"budget": 50, "malformed": 3}
    # DE44p: continued without them, the idle store takes the empty
    # catalog when the terminal opens it (test_ordinary_catalog_drift.py).
    code, err = run(monkeypatch, workspace, "-c", *BASE)
    assert code == 0, err
    assert len(terminal) == 2 and terminal[1][0].store == store

    async def header():
        product = await open_durable_product_session(store, workspace=workspace)
        try:
            return product._header()
        finally:
            await product.close()

    bound = asyncio.run(asyncio.wait_for(header(), 30))
    # No run was seeded from the replaced template: none is kept.
    assert bound["tools"]["tools"] == {} and "bindings" not in bound


def test_latest_legacy_session_requires_a_choice(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    tree = NativeSessionTree.create(workspace)
    tree.close_writer()
    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, "-c", *BASE)
    assert code == 2 and "legacy" in err.lower(), err
    assert terminal == [] and stores(tmp_path) == []


# -- the picker ------------------------------------------------------------------


@pytest.fixture
def both_kinds(tmp_path, workspace, monkeypatch, terminal, wire):
    """One durable store (newest) and one legacy tree in this workspace."""
    tree = NativeSessionTree.create(workspace)
    tree.append_message(AgentUserMessage(ProductContent("legacy question")))
    tree.close_writer()
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, *BASE)[0] == 0
    (store,) = stores(tmp_path)
    terminal.clear()
    return store, tree.path


def picking(monkeypatch, choose):
    seen = []

    def pick(project, everything, cwd, candidates):
        seen.append(([(r.path, r.session_id) for r in project], cwd))
        return choose(project)

    monkeypatch.setattr(ordinary_selection, "pick_session", pick)
    return seen


def test_the_picker_lists_both_kinds_and_opens_the_chosen_store(
    workspace, monkeypatch, terminal, both_kinds
):
    store, tree = both_kinds
    seen = picking(monkeypatch, lambda rows: rows[0].path)
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 0, err
    ((rows, cwd),) = seen
    assert [path for path, _ in rows] == [store, tree]
    assert cwd == str(workspace.resolve())
    ((binding, _),) = terminal
    assert binding.store == store and not binding.created


def test_a_picked_legacy_tree_opens_in_the_ordinary_tui(
    workspace, monkeypatch, terminal, both_kinds
):
    _store, tree = both_kinds
    picking(monkeypatch, lambda rows: rows[1].path)
    with pytest.raises(Ordinary) as reached:
        run(monkeypatch, workspace, "-r", *BASE)
    (args,) = reached.value.args
    assert args.session_target == str(tree) and not args.resume_picker
    assert args.picked_native_session_id == NativeSessionTree.open(tree).session_id
    assert terminal == []


def test_a_relative_session_dir_picks_from_the_process_directory(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    """Discovery reads a relative ``--session-dir`` from the process
    directory; the picked row is handed on as an absolute path."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(ENV, "1")
    flags = ["--session-dir", "relative-sessions", *BASE]
    assert run(monkeypatch, workspace, *flags)[0] == 0
    ((created, _),) = terminal
    picking(monkeypatch, lambda rows: rows[0].path)
    code, err = run(monkeypatch, workspace, "-r", *flags)
    assert code == 0, err
    binding, _ = terminal[-1]
    assert binding.store == created.store.absolute() and not binding.created


def test_a_busy_scan_refuses_the_picker_by_reason(
    workspace, monkeypatch, terminal, both_kinds
):
    from pipy_harness.native import session_discovery

    def busy(*_args, **_kwargs):
        raise session_discovery.DiscoveryBusy("a store is locked; retry")

    monkeypatch.setattr(session_discovery, "discover_all_sessions", busy)
    picking(monkeypatch, lambda rows: rows[0].path)
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 2 and "a store is locked; retry" in err
    assert terminal == []


def test_a_session_reversed_while_the_picker_is_open_refuses(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    from pipy_harness.native.session_migration import reverse_migration

    tree = NativeSessionTree.create(workspace)
    tree.append_message(AgentUserMessage(ProductContent("legacy question")))
    tree.close_writer()
    (tmp_path / "stores").mkdir(mode=0o700)
    store = migrate(tmp_path, tree.path, workspace)

    def reverse_then_choose(rows):
        assert [row.path for row in rows] == [tree.path]
        reverse_migration(tree.path, store, workspace=workspace)
        return rows[0].path

    picking(monkeypatch, reverse_then_choose)
    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 2 and "changed since it was listed" in err
    assert terminal == []


def test_scans_that_disagree_on_a_path_refuse_before_the_picker(
    workspace, monkeypatch, terminal, both_kinds
):
    """A migration activated or reversed between the project and the
    all-sessions scan: one path bound two ways would make a row ambiguous,
    so nothing is shown or opened."""
    import dataclasses

    from pipy_harness.native import session_discovery

    real = session_discovery.discover_all_sessions

    def moved(*args, **kwargs):
        found = real(*args, **kwargs)
        return [dataclasses.replace(found[0], generation=7), *found[1:]]

    monkeypatch.setattr(session_discovery, "discover_all_sessions", moved)
    seen = picking(monkeypatch, lambda rows: rows[0].path)
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 2
    assert err == "pipy: sessions changed while listing; run -r again\n"
    assert seen == [] and terminal == []


def test_a_migration_between_the_scans_opens_nothing(
    tmp_path, workspace, monkeypatch, terminal, both_kinds
):
    """The project scan lists the tree as JSONL, then the tree is migrated
    and the all scan lists its store: choosing the project row must not
    open the store through the other tab's binding."""
    from pipy_harness.native import session_discovery

    _store, tree = both_kinds
    (tmp_path / "stores").mkdir(mode=0o700)
    real = session_discovery.discover_all_sessions

    def migrated_meanwhile(*args, **kwargs):
        migrate(tmp_path, tree, workspace)
        return real(*args, **kwargs)

    monkeypatch.setattr(session_discovery, "discover_all_sessions", migrated_meanwhile)
    picking(monkeypatch, lambda rows: rows[1].path)
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 2, err
    assert terminal == []


def test_a_legacy_row_migrated_after_listing_refuses(
    tmp_path, workspace, monkeypatch, terminal, both_kinds
):
    """A JSONL row whose tree was migrated while the picker was open is not
    handed to the ordinary TUI: its path now selects the store."""
    _store, tree = both_kinds
    (tmp_path / "stores").mkdir(mode=0o700)

    def migrate_then_choose(rows):
        migrate(tmp_path, tree, workspace)
        return rows[1].path

    picking(monkeypatch, migrate_then_choose)
    with_ordinary = []
    monkeypatch.setattr(cli, "_resolve_native_startup_session", with_ordinary.append)
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 2 and "changed since it was listed" in err
    assert terminal == [] and with_ordinary == []


def test_an_unreadable_project_bucket_refuses_the_picker(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    """A bucket the global scan would skip (a symlink loop) refuses as for
    ``-c`` instead of showing a partial picker."""
    from pipy_harness.native.session_tree import default_native_session_dir

    other = tmp_path / "other"
    other.mkdir()
    NativeSessionTree.create(other).close_writer()
    bucket = default_native_session_dir(workspace.resolve())
    os.symlink(bucket, bucket)
    seen = picking(monkeypatch, lambda rows: None)
    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 2, err
    assert seen == [] and terminal == []
    code, continued = run(monkeypatch, workspace, "-c", *BASE)
    assert code == 2 and continued.splitlines()[-1] == err.splitlines()[-1]


def test_the_picker_with_nothing_to_pick_starts_a_new_store(
    tmp_path, workspace, monkeypatch, terminal, wire
):
    """No sessions root yet: discovery lists nothing, so ``-r`` is the
    selector's non-interactive latest, a new session under ``1``."""
    seen = picking(monkeypatch, lambda rows: rows[0].path)
    monkeypatch.setenv(ENV, "1")
    code, err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 0, err
    assert seen == []
    ((binding, _),) = terminal
    assert binding.created and stores(tmp_path) == [binding.store]


def test_a_cancelled_picker_opens_nothing(
    tmp_path, workspace, monkeypatch, terminal, both_kinds
):
    picking(monkeypatch, lambda rows: None)
    before = session_files(tmp_path)
    code, _err = run(monkeypatch, workspace, "-r", *BASE)
    assert code == 0 and terminal == [] and session_files(tmp_path) == before


def test_the_legacy_policy_can_pick_a_born_store(
    workspace, monkeypatch, terminal, both_kinds
):
    seen = picking(monkeypatch, lambda rows: rows[0].path)
    monkeypatch.setenv(ENV, "0")
    assert run(monkeypatch, workspace, "-r", *BASE)[0] == 0
    assert seen and terminal[0][0].store == both_kinds[0]


# -- the imported history of a migrated session (DE41 presentation) ----------------


def imported(path, workspace, *, clone=False):
    async def read():
        async with await open_durable_product_session(
            path,
            workspace=workspace,
            profile=image_profile(path.parent, Wire()),
            tools={},
        ) as product:
            if clone:
                await product.clone()
            return await product.imported_history()

    return asyncio.run(asyncio.wait_for(read(), 30))


def test_the_imported_history_is_read_without_seeding(tmp_path):
    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    context = NativeSessionTree.open(source, persist=False).build_coding_context()
    expected = transcript(context)
    before = stored(path, workspace)
    assert list(imported(path, workspace)) == expected
    # A read appends no seed and writes nothing.
    assert stored(path, workspace) == before
    assert "legacy_seed" not in before[0]
    # After the first prompt seeded it, the seed entry is read; a clone of
    # the seeded conversation starts with the same imported branch.
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "next"), 30))
    assert "legacy_seed" in stored(path, workspace)[0]
    assert list(imported(path, workspace)) == expected
    assert list(imported(path, workspace, clone=True)) == expected


def test_a_born_store_has_no_imported_history(tmp_path, workspace):
    async def read():
        async with await open_durable_product_session(
            tmp_path / "born.sqlite",
            workspace=workspace,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            return await product.imported_history()

    from pipy_harness.sdk import create_durable_product_session

    async def create():
        product = await create_durable_product_session(
            tmp_path / "born.sqlite",
            workspace=workspace,
            profile=profile(tmp_path, Wire()),
            tools={},
        )
        await product.close()

    asyncio.run(create())
    assert asyncio.run(read()) == ()


# -- PTY: the real terminal ------------------------------------------------------

LAUNCH = r"""
import sqlite3
import types
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from generation_support import SPEC, Wire, JsonResponse
from pipy_harness import ordinary_startup
from pipy_harness.sdk import DurableProviderProfile
root = Path(sys.argv[1])
hold = os.environ.get("PIPY_TEST_HOLD")
class Marked(Wire):
    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with sqlite3.connect(root / "effects.sqlite") as db:
            db.execute("CREATE TABLE IF NOT EXISTS providers (body TEXT)")
            db.execute("INSERT INTO providers VALUES (?)", (json.dumps(body),))
        users = [m for m in body["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        word = text.split()[-1]
        if word == "tool" and body["messages"][-1]["role"] == "user":
            # DE44i: one bash call with an effect, then the answer.
            self.tool_calls = ("bash",)
            response = super().post_json(url, **kwargs)
            self.tool_calls = ()
            reply = json.loads(json.dumps(response.body))
            call = reply["choices"][0]["message"]["tool_calls"][0]
            call["function"]["arguments"] = json.dumps(
                {"command": "echo effect >> effect.txt"}
            )
            return JsonResponse(200, reply)
        if word == hold:
            say("inflight")
            command()
            raise AssertionError("the held request was released")
        response = super().post_json(url, **kwargs)
        reply = json.loads(json.dumps(response.body))
        reply["choices"][0]["message"]["content"] = "answer-for " + word
        return JsonResponse(200, reply)
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=Marked())
ordinary_startup.startup_profile = lambda *a, **k: profile
if os.environ.get("PIPY_TEST_HOLD_TOOL"):
    from pipy_harness.native.tools import bash
    original = bash.BashTool.invoke
    def invoke(self, request, context):
        result = original(self, request, context)
        say("tool-effect")
        command()
        raise AssertionError("the held tool was released")
    bash.BashTool.invoke = invoke
from pipy_harness import exit_signals
exit_signals.TERMINATION_GRACE_SECONDS = float(os.environ.get("PIPY_TEST_GRACE", 10))
from pipy_harness.cli import main as cli_main
say("launch")
argv = json.loads(os.environ["PIPY_TEST_ARGV"])
raise SystemExit(cli_main([*argv, "--cwd", os.environ["PIPY_TEST_WORKSPACE"]]))
"""

PROGRAM = PRELUDE + LAUNCH


def child(root, workspace, *argv, policy="1", base=BASE, **extra):
    return TuiChild(
        PROGRAM,
        root,
        PIPY_TEST_ARGV=json.dumps([*argv, *base]),
        PIPY_TEST_WORKSPACE=str(workspace),
        PIPY_DURABLE_DEFAULT=policy,
        **extra,
    )


def provider_bodies(root):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT body FROM providers")]


def once(lines, text):
    found = [i for i, line in enumerate(lines) if text in line]
    assert len(found) == 1, (text, lines)
    return found[0]


@pytest.fixture
def pty_root(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    workspace = tmp_path / "work"
    workspace.mkdir()
    return tmp_path, workspace


def test_kill_with_a_request_in_flight_then_continue_and_pick_it(pty_root):
    """A new durable session in a real terminal: SIGKILL while prompt A's
    provider request is in flight, continue it with ``-c`` under ``0`` (the
    run is resumed and painted once, prompt B answers), then pick it with
    ``-r`` under ``1``: both runs once, nothing runs again."""
    root, workspace = pty_root
    first = child(root, workspace, PIPY_TEST_HOLD="A")
    try:
        assert first.event()["event"] == "launch"
        first.ready_after(b"(new store)")
        first.type("prompt A\r")
        assert first.event()["event"] == "inflight"
        os.kill(first.process.pid, signal.SIGKILL)
        assert first.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        first.close()
    (store,) = list((root / "state").rglob("*.sqlite"))
    assert not list(root.rglob("*.jsonl"))
    assert len(provider_bodies(root)) == 1

    second = child(root, workspace, "-c", policy="0")
    try:
        assert second.event()["event"] == "launch"
        answered = second.ready_after(b"answer-for A")
        second.type("prompt B\r")
        b_answered = second.ready_after(b"answer-for B", after=answered)
        # An ordinary clone moves the lifetime into a second file.
        second.type("/clone\r")
        second.ready_after(b"Forked into session", after=b_answered)
        second.type("\x04")
        assert second.exited() == 0
        tail = second.captured()
        assert tail.rfind(RELEASED) > tail.rfind(READY)
        assert restored(second.final_mode) == restored(second.initial_mode)
        lines = screen_rows(second)
    finally:
        second.close()
    assert once(lines, "prompt A") < once(lines, "answer-for A")
    assert once(lines, "answer-for A") < once(lines, "prompt B")
    assert once(lines, "prompt B") < once(lines, "answer-for B")
    # The killed request, its resend and B's request.
    assert len(provider_bodies(root)) == 3

    third = child(root, workspace, "-r")
    try:
        assert third.event()["event"] == "launch"
        third.wait_for("Resume session".encode())
        third.type("\r")
        third.ready_after(b"answer-for B")
        third.type("\x04")
        assert third.exited() == 0
        lines = screen_rows(third)
    finally:
        third.close()
    once(lines, "answer-for A")
    once(lines, "answer-for B")
    assert len(provider_bodies(root)) == 3
    assert store.exists() and len(list((root / "state").rglob("*.sqlite"))) == 2


def test_a_migrated_session_shows_its_imported_branch_once(pty_root, monkeypatch):
    """``--session`` with the frozen tree follows its route to the store:
    the imported branch is painted once above the durable rows, before and
    after the first prompt seeded it."""
    root, workspace = pty_root
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(root / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "state"))
    source, legacy_workspace = tree_with(
        root,
        AgentUserMessage(ProductContent("imported question")),
        AgentAssistantMessage(ProductContent("imported answer")),
    )
    migrated = migrate(root, source, legacy_workspace)
    opened = child(root, legacy_workspace, "--session", str(source), policy="0")
    try:
        assert opened.event()["event"] == "launch"
        ready = opened.ready_after(b"imported answer")
        opened.type("prompt X\r")
        opened.ready_after(b"answer-for X", after=ready)
        opened.type("\x04")
        assert opened.exited() == 0
        lines = screen_rows(opened)
    finally:
        opened.close()
    assert once(lines, "imported question") < once(lines, "imported answer")
    assert once(lines, "imported answer") < once(lines, "prompt X")
    (body,) = provider_bodies(root)
    assert [m["role"] for m in body["messages"] if m["role"] != "system"] == [
        "user",
        "assistant",
        "user",
    ]
    assert "legacy_seed" in stored(migrated, legacy_workspace)[0]

    again = child(root, legacy_workspace, "--session", str(source), policy="0")
    try:
        assert again.event()["event"] == "launch"
        again.ready_after(b"answer-for X")
        again.type("\x04")
        assert again.exited() == 0
        lines = screen_rows(again)
    finally:
        again.close()
    assert once(lines, "imported answer") < once(lines, "prompt X")
    assert len(provider_bodies(root)) == 1
    assert Path(migrated).exists()


def test_kill_in_an_unsafe_tool_then_continue_settles_it_once(pty_root):
    """DE44f acceptance (limit 1), now reachable: a new durable session in a
    real terminal with the built-in tools. SIGKILL after bash's effect,
    before its receipt; ``-c`` under ``0`` settles the call without running
    it again (bash is unsafe to replay) and the run answers once."""
    root, workspace = pty_root
    first = child(root, workspace, base=TOOLS, PIPY_TEST_HOLD_TOOL="1")
    try:
        assert first.event()["event"] == "launch"
        first.ready_after(b"(new store)")
        first.type("run a tool\r")
        assert first.event()["event"] == "tool-effect"
        os.kill(first.process.pid, signal.SIGKILL)
        assert first.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        first.close()
    assert (workspace / "effect.txt").read_text() == "effect\n"
    assert len(provider_bodies(root)) == 1

    second = child(root, workspace, "-c", policy="0", base=TOOLS)
    try:
        assert second.event()["event"] == "launch"
        answered = second.ready_after(b"answer-for tool")
        second.type("prompt B\r")
        second.ready_after(b"answer-for B", after=answered)
        second.type("\x04")
        assert second.exited() == 0
        lines = screen_rows(second)
    finally:
        second.close()
    once(lines, "answer-for tool")
    assert (workspace / "effect.txt").read_text() == "effect\n"
    bodies = provider_bodies(root)
    # The tool round, the answer after the settled call, and B.
    assert len(bodies) == 3
    tool_message = bodies[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert "uncertain" in json.dumps(tool_message)


def test_the_picker_draws_on_the_streams_the_startup_check_tests(monkeypatch):
    """The picker draws on stderr, which the startup check requires to be a
    terminal with stdin and stdout: stdout stays a headless run's result
    stream (DE44a2 rebase reviews 1 and 2)."""
    import sys
    from types import SimpleNamespace

    seen = {}

    class Fake:
        def __init__(self, *, input_stream, terminal_stream, cwd):
            seen.update(input=input_stream, terminal=terminal_stream)
            self.components = SimpleNamespace(
                modals=SimpleNamespace(run_session_picker=lambda **_kw: None),
                screen=SimpleNamespace(close=lambda: None),
            )

    monkeypatch.setattr(ordinary_selection, "TerminalUi", Fake)
    assert ordinary_selection.pick_session([], [], "/", {}) is None
    assert seen == {"input": sys.stdin, "terminal": sys.stderr}


def test_a_notice_before_the_terminal_paints_has_no_control_characters(capsys):
    tui_durable._Notices()("one\x1b]0;TITLE\x07\ntwo\x1b[31m")
    assert capsys.readouterr().err == "pipy: one ]0;TITLE \ntwo [31m\n"


# -- code that nothing can stop ---------------------------------------------------


@pytest.mark.parametrize("ending", ["interrupt", "terminate"])
@pytest.mark.parametrize("mode", ["editor", "plain", "print", "rpc"])
def test_a_blocked_tool_cannot_keep_the_process_alive(pty_root, mode, ending):
    """A tool's code ignores its cancellation. The first Ctrl+C waits for
    it; the second one, and SIGTERM after its grace, end pipy all the same,
    with the terminal restored. The store then counts the call as
    interrupted, as after a crash."""
    root, workspace = pty_root
    argv = {
        "editor": [],
        "plain": ["--input-runtime", "plain"],
        "print": ["-p", "tool"],
        "rpc": ["--mode", "rpc"],
    }[mode]
    first = child(
        root,
        workspace,
        *argv,
        base=TOOLS,
        PIPY_TEST_HOLD_TOOL="1",
        PIPY_TEST_GRACE="1",
    )
    pid = first.process.pid
    try:
        assert first.event()["event"] == "launch"
        if mode == "editor":
            first.ready_after(b"(new store)")
            first.type("tool\r")
        elif mode == "plain":
            first.wait_for(b"(new store)")
            first.type("tool\r")
        elif mode == "rpc":
            first.type('{"id": "1", "type": "prompt", "message": "tool"}\n')
        assert first.event()["event"] == "tool-effect"
        if ending == "terminate":
            os.kill(pid, signal.SIGTERM)
            assert first.exited() == 143
        else:
            if mode == "editor":
                # A key during the run; once the editor left, a signal.
                shown = len(first.captured())
                first.type("\x03")
                first.wait_for(RELEASED, after=shown)
            else:
                os.kill(pid, signal.SIGINT)
            with pytest.raises(subprocess.TimeoutExpired):
                first.process.wait(timeout=3)
            os.kill(pid, signal.SIGINT)
            code = first.exited()
            assert code == 130, first.captured()[-1500:].decode()
        assert restored(first.final_mode) == restored(first.initial_mode)
    finally:
        first.close()

    second = child(root, workspace, "-c", "--input-runtime", "plain", base=TOOLS)
    try:
        assert second.event()["event"] == "launch"
        second.wait_for(b"reopened")
        second.type("B\r")
        second.wait_for(b"answer-for B")
        second.type("\x04")
        assert second.exited() == 0
    finally:
        second.close()
    # The command ran once; the model was told how the call ended.
    assert (workspace / "effect.txt").read_text() == "effect\n"
    sent = json.dumps(provider_bodies(root)[-1]["messages"][1:])
    aborted = mode == "plain" and ending == "interrupt"  # by the first Ctrl+C
    told = "Tool bash was aborted" if aborted else "result is uncertain"
    assert told in sent, sent


BLOCKS = """
import os, time
def blocks(event, ctx):
    open(os.environ["PIPY_TEST_BLOCKED"], "w").close()
    time.sleep(600)
def activate(api):
    api.on("before_agent_start", blocks)
"""


def test_a_hook_that_blocks_before_the_run_cannot_hold_the_line_mode(pty_root):
    """No run exists yet, so each abort returns at once and changes nothing."""
    root, workspace = pty_root
    extension, blocked = root / "blocks.py", root / "blocked"
    extension.write_text(BLOCKS)
    argv = ("--input-runtime", "plain", "-e", str(extension))
    pty = child(root, workspace, *argv, PIPY_TEST_BLOCKED=str(blocked))
    try:
        assert pty.event()["event"] == "launch"
        pty.wait_for(b"(new store)")
        pty.type("A\r")
        deadline = time.monotonic() + 20
        while not blocked.exists():
            assert time.monotonic() < deadline, pty.captured()[-1500:].decode()
            time.sleep(0.05)
        for _ in range(3):
            os.kill(pty.process.pid, signal.SIGINT)
            time.sleep(0.5)
        assert pty.exited() == 130, pty.captured()[-1500:].decode()
    finally:
        pty.close()
