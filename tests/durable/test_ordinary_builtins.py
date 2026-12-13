"""DE44zm: the ordinary terminal's ``/copy``, ``/session``, ``/hotkeys``,
``/changelog``, ``/thinking`` and ``/scoped-models`` on the ordinary durable
terminal and its line mode.

``/hotkeys`` and ``/changelog`` print the ordinary text (the hotkeys from
the ordinary keybindings, user overrides included); ``/copy`` copies the
last assistant answer of the durable projection through the ordinary
clipboard path; ``/session`` shows the ordinary session block over the
store (its file, ID, name, counts and the usage of its stored answers).
``/thinking`` and ``/scoped-models next``/``prev`` change the durable
session's level or model as the DE44zk switch does (one ``configure``
commit, effective at the next run, stored with the store); the scope
patterns are the ordinary settings' ``enabledModels``. A SIGKILL in a run
after such a change resumes that run once on it.

The in-process cases run ``cli.main`` in line mode (the ordinary line
REPL's commands); the PTY case drives the editor of ``pipy`` itself.
"""

from __future__ import annotations

import json
import os
import signal

import pytest
import test_ordinary_configuration as configured
from test_ordinary_configuration import (
    FIRST,
    REASONING,
    bodies,
    editor,
    models,
    run_lines,
)
from test_ordinary_tui import once, session_files, stores

from pipy_harness import durable_tui, durable_tui_builtins
from pipy_harness.native.changelog import read_changelog_entries, render_changelog
from pipy_harness.native.clipboard import ClipboardResult
from pipy_harness.native.keybindings import KeybindingsManager, render_hotkeys

# The DE44zk fixtures (the isolated state, the offline wire, ``/login``).
isolated = configured.isolated
workspace = configured.workspace
wire = configured.wire
login = configured.login
pty_root = configured.pty_root

NAMED = ["--native-provider", "openai", "--native-model", FIRST]
REASONING_NAMED = ["--native-provider", "openai", "--native-model", REASONING]


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")


@pytest.fixture
def copied(monkeypatch):
    """The ordinary clipboard path, recorded instead of run."""
    taken: list[str] = []

    def copy(text, *, terminal_stream=None):
        del terminal_stream
        taken.append(text)
        return ClipboardResult(True, "fixture", len(text), "fixture")

    monkeypatch.setattr(durable_tui_builtins, "copy_to_clipboard", copy)
    return taken


def settings_file(tmp_path):
    return tmp_path / "PIPY_CONFIG_HOME" / "settings.json"


# -- /hotkeys and /changelog --------------------------------------------------------


def test_hotkeys_and_changelog_print_the_ordinary_text(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """The ordinary line REPL's text: the hotkeys from the ordinary
    keybindings (a user override included) and the shipped changelog."""
    config = tmp_path / "PIPY_CONFIG_HOME"
    config.mkdir(parents=True, exist_ok=True)
    (config / "keybindings.json").write_text(
        json.dumps({"app.editor.external": "ctrl+y"})
    )
    code, _out, err = run_lines(
        monkeypatch, workspace, "/hotkeys\n/changelog\n", *NAMED
    )
    assert code == 0, err
    hotkeys = render_hotkeys(KeybindingsManager.create())
    assert "ctrl+y" in hotkeys.lower()
    assert hotkeys in err
    assert render_changelog(read_changelog_entries()) in err
    assert durable_tui.ORDINARY_COMMANDS_UNAVAILABLE not in err
    assert wire.calls == []


def test_a_command_with_an_argument_it_does_not_take_keeps_the_notice(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """``/hotkeys``, ``/changelog``, ``/copy`` and ``/session`` take no
    argument: as in the ordinary dispatch, a line with one is no built-in."""
    code, _out, err = run_lines(
        monkeypatch, workspace, "/hotkeys x\n/session x\n", *NAMED
    )
    assert code == 0, err
    assert err.count(durable_tui.ORDINARY_COMMANDS_UNAVAILABLE) == 2
    assert "Session Info" not in err


# -- /copy ------------------------------------------------------------------------------


@pytest.mark.parametrize("memory", [False, True])
def test_copy_copies_the_last_answer_of_the_store(
    tmp_path, workspace, monkeypatch, wire, keyed, copied, memory
):
    """Before an answer nothing is copied; after one the last answer goes
    through the ordinary clipboard path; a reopened store copies its
    stored answer before any new prompt."""
    extra = ["--no-session"] if memory else []
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        "/copy\nprompt A\nprompt B\n/copy\n",
        *NAMED,
        *extra,
    )
    assert code == 0, err
    assert "pipy: nothing to copy yet (no assistant answer in this session)." in err
    assert "pipy: copied last answer to clipboard (fixture)." in err
    assert copied == ["answer-for B"]
    assert len(wire.calls) == 2
    if memory:
        return
    code, _out, err = run_lines(monkeypatch, workspace, "/copy\n", "-c")
    assert code == 0, err
    assert copied == ["answer-for B", "answer-for B"]
    assert len(wire.calls) == 2


def test_copy_before_a_model_has_nothing_to_copy(
    tmp_path, workspace, monkeypatch, wire, copied
):
    """A first start without a model has no store and no answer."""
    code, _out, err = run_lines(monkeypatch, workspace, "/copy\n")
    assert code == 0, err
    assert "pipy: nothing to copy yet (no assistant answer in this session)." in err
    assert copied == [] and session_files(tmp_path) == []


# -- /session ---------------------------------------------------------------------------


def info_block(err):
    """The lines of the last ``Session Info`` block."""
    # The first line follows the line mode's input prefix.
    lines = [
        line.removeprefix(" ") if line == " Session Info" else line
        for line in err.splitlines()
    ]
    start = max(i for i, line in enumerate(lines) if line == "Session Info")
    block = []
    for line in lines[start:]:
        if line.startswith("─") or line.startswith("pipy native"):
            break
        block.append(line)
    return block


@pytest.mark.parametrize("memory", [False, True])
def test_session_shows_the_ordinary_session_info(
    tmp_path, workspace, monkeypatch, wire, keyed, memory
):
    """The ordinary ``/session`` block over the store: its file (or
    In-memory), ID, the counts and tokens of its stored answers; a reopen
    shows the same."""
    extra = ["--no-session"] if memory else []
    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\nprompt B\n/session\n", *NAMED, *extra
    )
    assert code == 0, err
    block = info_block(err)
    expected_tail = [
        "Messages",
        "Total: 4",
        "User: 2",
        "Assistant: 2",
        "Tools: 0 calls, 0 results",
        "",
        "Tokens",
        "Input: 40",
        "  Cached: 8 (20.0%)",
        "  Uncached: 32",
        "Output: 20",
        "Total: 60",
    ]
    assert block[block.index("Messages") : block.index("Messages") + 12] == (
        expected_tail
    )
    file_line = next(line for line in block if line.startswith("File: "))
    id_line = next(line for line in block if line.startswith("ID: "))
    assert len(id_line) > len("ID: ")
    if memory:
        assert file_line == "File: In-memory"
        return
    (store,) = stores(tmp_path)
    assert file_line == f"File: {store}"
    code, _out, err = run_lines(monkeypatch, workspace, "/name demo\n/session\n", "-c")
    assert code == 0, err
    reopened = info_block(err)
    assert "Name: demo" in reopened
    assert f"File: {store}" in reopened and id_line in reopened
    assert reopened[reopened.index("Messages") :][:12] == expected_tail
    assert len(wire.calls) == 2


def test_session_before_a_model_names_that_nothing_is_stored(
    tmp_path, workspace, monkeypatch, wire
):
    code, _out, err = run_lines(monkeypatch, workspace, "/session\n")
    assert code == 0, err
    assert durable_tui.NOT_STARTED in err and "Session Info" not in err


def test_session_counts_cache_rebilling_only_within_a_context():
    """``Cache Re-billed`` resets at a compaction, as the ordinary
    ``computeCacheWaste``: a compaction between two answers is placed
    from the store's compaction entries."""
    from pipy_harness.native.agent import AgentAssistantMessage, ProductContent
    from pipy_harness.native.agent.messages import AgentMessageUsage

    def answer(prompt, cached):
        return AgentAssistantMessage(
            content=ProductContent("a"),
            provider="openai",
            model=FIRST,
            usage=AgentMessageUsage(input=prompt - cached, cache_read=cached),
        )

    first, second = answer(10_000, 9_000), answer(4_000, 0)
    messages = ((1, first), (5, second))
    rebilled = durable_tui_builtins.session_entries((), messages, compactions=())
    reset = durable_tui_builtins.session_entries((), messages, compactions=(3,))
    from pipy_harness.native.session_usage import cache_waste

    assert cache_waste(rebilled, lambda *_: 0.0).miss_count == 1
    assert cache_waste(reset, lambda *_: 0.0).miss_count == 0


# -- /thinking --------------------------------------------------------------------------


@pytest.mark.parametrize("memory", [False, True])
def test_thinking_sets_the_level_of_the_next_run_and_is_stored(
    tmp_path, workspace, monkeypatch, wire, keyed, memory
):
    """``/thinking <level>`` is the durable level switch: the next request
    carries it, a bare one prints the level (line mode), an unknown level
    changes nothing; a reopen keeps the stored level."""
    extra = ["--no-session"] if memory else []
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        "prompt A\n/thinking HIGH\nprompt B\n/thinking bogus\n/thinking\n",
        *REASONING_NAMED,
        *extra,
    )
    assert code == 0, err
    assert "Thinking level: high" in err
    assert 'Unknown thinking level "bogus"' in err
    assert "pipy: thinking level: high (available: " in err
    efforts = [kwargs["body"].get("reasoning_effort") for _, kwargs in wire.calls]
    assert efforts[1] == "high" and efforts[0] != "high"
    if memory:
        return
    code, _out, err = run_lines(monkeypatch, workspace, "prompt C\n", "-c")
    assert code == 0, err
    assert wire.calls[-1][1]["body"]["reasoning_effort"] == "high"
    assert models(wire) == [REASONING] * 3


def test_thinking_before_a_model_is_the_first_store_s_level(
    tmp_path, workspace, monkeypatch, wire, login
):
    """A first start without a model: after ``/login`` and ``/model`` the
    level is the one the first prompt's store opens with; nothing is
    written before that prompt."""
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        f"/login openai\n/model openai/{REASONING}\n/thinking high\n/session\n"
        "prompt A\n",
    )
    assert code == 0, err
    assert durable_tui.NO_MODEL in err
    assert "Thinking level: high" in err
    assert durable_tui.NOT_STARTED in err
    assert wire.calls[-1][1]["body"]["reasoning_effort"] == "high"
    assert len(stores(tmp_path)) == 1


def test_a_read_only_store_takes_no_level_from_thinking():
    """The DE44zk gate: a store the terminal turned read-only refuses the
    level before any write."""
    from types import SimpleNamespace

    from pipy_harness.durable_tui_models import Configuration

    configured, shown = [], []

    class Session:
        _product = SimpleNamespace(
            configure=lambda **o: configured.append(o), imported_refusal=None
        )
        _read_only_reason = "read only here"
        _transcript = SimpleNamespace(add_error=shown.append)

        def _view_refused(self):
            return True

        def _editor(self):
            return None

        def notice(self, text):
            shown.append(text)

    models = SimpleNamespace(
        state=SimpleNamespace(
            current_thinking_levels=lambda: ["off", "low", "high"],
            current_thinking_level=lambda: "off",
        ),
        settings=SimpleNamespace(get_prompt_history_enabled=lambda: False),
    )
    session = Session()
    session._configuration = Configuration(session, models)
    builtins = durable_tui_builtins.Builtins(session)
    assert builtins.line("/thinking high")
    assert configured == []
    assert shown == ["pipy: thinking level unchanged (read only here)."]


# -- /scoped-models ---------------------------------------------------------------------


def test_scoped_models_set_list_cycle_and_clear(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """The ordinary ``enabledModels`` patterns: set, listed, ``next``
    switches the durable session to the next scoped model (saved as the
    default, as Ctrl+P), ``clear``; a reopen runs on the switched model."""
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        f"/scoped-models openai/{FIRST} openai/{REASONING}\n"
        "/scoped-models\n"
        "/scoped-models next\n"
        "prompt A\n"
        "/scoped-models clear\n",
        *NAMED,
    )
    assert code == 0, err
    assert f"pipy: scoped models set: openai/{FIRST}, openai/{REASONING}" in err
    assert f"  patterns: openai/{FIRST}, openai/{REASONING}" in err
    assert f"  cycle set: openai/{FIRST}, openai/{REASONING}" in err
    assert f"pipy: selected model openai/{REASONING}." in err
    assert "pipy: scoped models cleared (cycle uses the full catalog)." in err
    assert models(wire) == [REASONING]
    assert json.loads(settings_file(tmp_path).read_text())["enabledModels"] == []
    code, _out, err = run_lines(monkeypatch, workspace, "prompt B\n", "-c")
    assert code == 0, err
    assert models(wire) == [REASONING, REASONING]


# -- the editor (PTY): commands, then a kill ---------------------------------------------


def test_editor_thinking_and_scoped_models_then_a_kill_resumes_once(pty_root):
    """In the editor ``/scoped-models next`` switches to the next scoped
    model and ``/thinking low`` sets the level; prompt A's request carries
    both. SIGKILL while it is in flight; ``-c`` in a fresh terminal resumes
    A once on the same model and level, B answers and ``/session`` counts
    both exchanges once: three requests, all on the switched model."""
    root, workspace = pty_root
    scoped = ["--models", f"openai/{FIRST},openai/{REASONING}"]
    first = editor(root, workspace, *NAMED, *scoped, PIPY_TEST_HOLD="A")
    try:
        assert first.event()["event"] == "launch"
        shown = first.ready_after(b"(new store)")
        first.type("/scoped-models next\r")
        shown = first.ready_after(
            f"selected model openai/{REASONING}".encode(), after=shown
        )
        first.type("/thinking low\r")
        first.ready_after(b"Thinking level: low", after=shown)
        first.type("prompt A\r")
        assert first.event()["event"] == "inflight"
        os.kill(first.process.pid, signal.SIGKILL)
        assert first.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        first.close()
    (sent,) = bodies(root)
    assert sent["model"] == REASONING and sent["reasoning_effort"] == "low"

    second = editor(root, workspace, "-c", policy="0")
    try:
        assert second.event()["event"] == "launch"
        answered = second.ready_after(b"answer-for A")
        second.type("prompt B\r")
        answered = second.ready_after(b"answer-for B", after=answered)
        second.type("/session\r")
        second.ready_after(b"Assistant: 2", after=answered)
        second.type("\x04")
        assert second.exited() == 0
        text = second.screen_text().splitlines()
    finally:
        second.close()
    once(text, "answer-for A")
    once(text, "answer-for B")
    once(text, "User: 2")
    sent = bodies(root)
    assert len(sent) == 3
    assert {body["model"] for body in sent} == {REASONING}
    assert {body.get("reasoning_effort") for body in sent} == {"low"}


# -- review round 1 ------------------------------------------------------------------


def test_line_mode_sanitizes_stored_and_typed_values(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """As the ordinary line REPL's ``emit_diagnostic``: a scope pattern or
    a typed level never reaches the terminal as a control sequence."""
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        "/scoped-models openai/\x1b[31mred\n/scoped-models\n/thinking \x1b[2Jx\n",
        *NAMED,
    )
    assert code == 0, err
    assert "pipy: scoped models set: openai/" in err
    assert "Unknown thinking level" in err
    assert "\x1b[31m" not in err and "\x1b[2J" not in err


def test_a_migrated_session_shows_its_native_file_s_session_info(tmp_path):
    """A migrated store's ``/session`` reads its staged native tree as the
    ordinary ``/session`` reads that file (every entry and branch, its
    name, compactions in place), then the store's own exchanges."""
    import asyncio

    from generation_support import Wire
    from test_legacy_seed import answer, migrate, profile, rich_tree

    from pipy_harness.native.session_tree import NativeSessionTree
    from pipy_harness.native.session_usage import format_session_info
    from pipy_harness.sdk import open_durable_product_session

    source, workspace = rich_tree(tmp_path)
    tree = NativeSessionTree.open(source)
    try:
        tree.append_session_info("Research")
    finally:
        tree.close_writer()
    ordinary = format_session_info(
        NativeSessionTree.open(source, persist=False),
        selected_model=("openai", "gpt-test"),
        cache_read_rate=lambda *_: 0.0,
    ).splitlines()
    path = migrate(tmp_path, source, workspace)

    async def shown():
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
        ) as product:
            watch = await product.observe_completed()

            async def ignore(_snapshot):
                return None

            watch.start(ignore)
            try:
                snapshot = await watch.drain()
                messages = [(m.entry_id, m.decode()) for m in snapshot.messages]
                text = await durable_tui_builtins.session_text(
                    product, messages, lambda *_: 0.0
                )
            finally:
                watch.stop()
            return text.splitlines()

    before = asyncio.run(asyncio.wait_for(shown(), 30))
    assert "Name: Research" in before
    assert [line for line in before if not line.startswith("File: ")] == [
        line for line in ordinary if not line.startswith("File: ")
    ]
    assert f"File: {path}" in before
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "next"), 30))
    after = asyncio.run(asyncio.wait_for(shown(), 30))

    def count(lines, label):
        start = lines.index("Messages")
        return int(next(x for x in lines[start:] if x.startswith(label)).split()[-1])

    assert count(after, "Total:") == count(before, "Total:") + 2
    assert count(after, "User:") == count(before, "User:") + 1
    assert count(after, "Assistant:") == count(before, "Assistant:") + 1


# -- review round 2 ------------------------------------------------------------------


def test_line_mode_sanitizes_hotkeys_and_the_model_cycle(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """A ``keybindings.json`` value and the model cycle's message reach
    line mode without control characters."""
    config = tmp_path / "PIPY_CONFIG_HOME"
    config.mkdir(parents=True, exist_ok=True)
    (config / "keybindings.json").write_text(
        json.dumps({"app.editor.external": "ctrl+\x1b[31m"})
    )
    from pipy_harness.durable_tui_models import Configuration

    def switch(self, reference, *, persist):
        return True, f"pipy: selected model {reference}\x1b[2J."

    monkeypatch.setattr(Configuration, "switch", switch)
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        f"/hotkeys\n/scoped-models openai/{FIRST} openai/{REASONING}\n"
        "/scoped-models next\n",
        *NAMED,
    )
    assert code == 0, err
    assert "Keyboard Shortcuts" in err
    assert f"pipy: selected model openai/{REASONING} [2J." in err
    assert "\x1b" not in err


def test_an_unreadable_staged_tree_counts_only_the_store_s_messages(
    tmp_path, monkeypatch
):
    """A migrated store whose staged tree cannot be read shows what the
    store committed, never the flattened model context it was seeded
    with."""
    import asyncio

    from generation_support import Wire
    from test_legacy_seed import answer, migrate, profile, rich_tree

    from pipy_harness.native import legacy_seed
    from pipy_harness.sdk import open_durable_product_session

    source, workspace = rich_tree(tmp_path)
    path = migrate(tmp_path, source, workspace)
    asyncio.run(asyncio.wait_for(answer(path, workspace, Wire(), "next"), 30))

    def unreadable(_storage):
        raise legacy_seed.SeedRefused("unreadable")

    monkeypatch.setattr(legacy_seed, "_imported_tree", unreadable)

    async def shown():
        async with await open_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
        ) as product:
            assert await product.imported_history()  # the seeded context
            watch = await product.observe_completed()

            async def ignore(_snapshot):
                return None

            watch.start(ignore)
            try:
                snapshot = await watch.drain()
                messages = [(m.entry_id, m.decode()) for m in snapshot.messages]
                text = await durable_tui_builtins.session_text(
                    product, messages, lambda *_: 0.0
                )
            finally:
                watch.stop()
            return text.splitlines()

    lines = asyncio.run(asyncio.wait_for(shown(), 30))
    start = lines.index("Messages")
    assert lines[start + 1 : start + 4] == ["Total: 2", "User: 1", "Assistant: 1"]


# -- review round 3 ------------------------------------------------------------------


def test_line_mode_settings_and_model_lines_are_sanitized(
    tmp_path, workspace, monkeypatch, wire, keyed
):
    """DE44zk's line-mode lines (``/settings``, a bare ``/model``, the
    ``/model <ref>`` result) echo stored scope patterns and references:
    sanitized as the ordinary ``emit_diagnostic``."""
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        "/scoped-models openai/\x1b[31mred\n/settings\n/model\n"
        "/model openai/\x1b[2Jx\n",
        *NAMED,
    )
    assert code == 0, err
    assert err.count("pipy native REPL settings:") == 2
    assert "\x1b" not in err
