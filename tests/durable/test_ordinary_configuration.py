"""DE44zk: the editor's configuration commands and a first start without a
provider on the ordinary durable terminal and its line mode.

A first start without a configured provider starts as the ordinary
terminal starts (no ``provider`` refusal) and writes nothing: ``/login``
and ``/model`` configure a model, and the session's store is created by
its first prompt. ``/model``, ``/login``, ``/logout``, ``/settings`` and
the editor's model and thinking hotkeys act as in the ordinary editor; a
model or thinking change is the product's ``configure`` (the durable model
switch RPC ``set_model`` makes), effective at the next run and stored with
the store, so a reopen runs on it. A SIGKILL in a run after a switch
resumes that run once on the switched model.

The in-process cases run ``cli.main`` in line mode; the PTY case drives
the editor of ``pipy`` itself (the ``test_tui_process`` harness).
"""

from __future__ import annotations

import io
import json
import os
import signal
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from generation_support import Wire
from test_ordinary_headless import profile
from test_ordinary_tui import BASE, ENV, LAUNCH, once, session_files, stores
from test_tui_process import PRELUDE, TuiChild

from pipy_harness import cli, durable_tui, ordinary_startup
from pipy_harness.native import repl_state
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.thinking import clamp_thinking_level
from pipy_harness.ordinary_start import DurableOrdinaryUnsupported

PLAIN = ["--input-runtime", "plain"]
FIRST, SECOND = "gpt-5.5", "gpt-4o"
DEFAULT_ANTHROPIC = "claude-opus-4-8"
REASONING = "gpt-5.4"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    monkeypatch.setenv(
        "PIPY_NATIVE_DEFAULTS_PATH", str(tmp_path / "state" / "native-defaults.json")
    )
    monkeypatch.setenv(ENV, "1")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    # No provider from the developer's environment.
    for name in list(os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(repl_state, "auto_default_selection", lambda **_k: None)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


class Answers(Wire):
    """Answers ``answer-for <last word of the prompt>``."""

    def post_json(self, url, **kwargs):
        from generation_support import JsonResponse

        users = [m for m in kwargs["body"]["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        response = super().post_json(url, **kwargs)
        body = json.loads(json.dumps(response.body))
        body["choices"][0]["message"]["content"] = "answer-for " + text.split()[-1]
        return JsonResponse(200, body)


@pytest.fixture
def wire(tmp_path, monkeypatch):
    """Offline injection: the profile of the model the route names (the
    catalog's row, on the test wire), ``provider`` when it names none."""
    value = Answers()

    def build(args, _workspace, _settings):
        provider, model = args.native_provider, args.native_model
        if not (provider and model):
            raise DurableOrdinaryUnsupported("provider", "name a model")
        row = ProviderCatalogState(env={}).find(provider, model)
        if row is None:
            raise DurableOrdinaryUnsupported("provider", "no catalog row")
        spec = replace(row, api="openai-completions")
        level = clamp_thinking_level(spec, args.thinking or "off")
        return profile(tmp_path, value, spec=spec, thinking=level)

    monkeypatch.setattr(ordinary_startup, "startup_profile", build)
    return value


@pytest.fixture
def login(monkeypatch):
    """``/login openai`` stores a credential, as the interactive sign-in
    does (no browser here)."""

    def sign_in(self, provider_name, *, input_stream, output_stream):
        del input_stream, output_stream
        self._catalog.auth_store.set(
            provider_name, {"type": "api_key", "key": "fixture-key"}
        )
        return True, f"pipy: {provider_name} login stored."

    monkeypatch.setattr(repl_state.NativeReplProviderState, "login", sign_in)


class Typed(io.StringIO):
    def isatty(self):
        return True


def run_lines(monkeypatch, workspace, lines, *argv, base=BASE):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", Typed(lines))
    code = cli.main([*PLAIN, *base, *argv, "--cwd", str(workspace)])
    return code, out.getvalue(), err.getvalue()


def models(wire):
    return [kwargs["body"]["model"] for _, kwargs in wire.calls]


def users(body):
    return [m["content"] for m in body["messages"] if m["role"] == "user"]


# -- a first start without a provider --------------------------------------------


@pytest.mark.parametrize("memory", [False, True])
def test_a_first_start_without_a_provider_starts_and_writes_nothing(
    tmp_path, workspace, monkeypatch, wire, memory
):
    """No ``provider`` refusal: the session starts, says how to configure
    a model, sends no prompt and creates no store."""
    extra = ["--no-session"] if memory else []
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt A\n/compact\n/tree\n", *extra
    )
    assert code == 0, err
    assert durable_tui.NO_MODEL in err
    assert err.count(durable_tui.NO_MODEL_PROMPT) == 1
    assert err.count(durable_tui.NOT_STARTED) == 2
    assert "answer-for" not in out and wire.calls == []
    assert session_files(tmp_path) == []


@pytest.mark.parametrize("memory", [False, True])
def test_login_and_model_configure_a_first_start(
    tmp_path, workspace, monkeypatch, wire, login, memory
):
    """``/login`` and ``/model`` give the first start its model; its first
    prompt creates the store, which a reopen runs on that model; a new
    start takes the saved default as the ordinary start does."""
    extra = ["--no-session"] if memory else []
    code, out, err = run_lines(
        monkeypatch,
        workspace,
        f"/login openai\n/model openai/{FIRST}\nprompt A\n",
        *extra,
    )
    assert code == 0, err
    assert "pipy: openai login stored." in err
    assert f"pipy: selected model openai/{FIRST}." in err
    assert "answer-for A" in out and models(wire) == [FIRST]
    if memory:
        assert session_files(tmp_path) == []
        return
    (store,) = stores(tmp_path)
    # A reopen runs on the stored model, without naming one.
    code, out, err = run_lines(monkeypatch, workspace, "prompt B\n", "-c")
    assert code == 0, err
    assert "answer-for B" in out and models(wire) == [FIRST, FIRST]
    assert users(wire.calls[-1][1]["body"]) == ["prompt A", "prompt B"]
    assert stores(tmp_path) == [store]
    # A new start takes the saved ``/model`` default.
    code, out, err = run_lines(monkeypatch, workspace, "prompt C\n")
    assert code == 0, err
    assert durable_tui.NO_MODEL not in err
    assert "answer-for C" in out and models(wire) == [FIRST] * 3


# -- /model ------------------------------------------------------------------------


@pytest.mark.parametrize("memory", [False, True])
def test_a_model_switch_runs_the_next_prompt_and_is_stored(
    tmp_path, workspace, monkeypatch, wire, memory
):
    """``/model`` between two prompts: the next run is the new model's,
    with the earlier exchange; a reopen keeps it."""
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    named = ["--native-provider", "openai", "--native-model", FIRST]
    extra = ["--no-session"] if memory else []
    code, out, err = run_lines(
        monkeypatch,
        workspace,
        f"prompt A\n/model openai/{SECOND}\nprompt B\n",
        *named,
        *extra,
    )
    assert code == 0, err
    assert out.index("answer-for A") < out.index("answer-for B")
    assert models(wire) == [FIRST, SECOND]
    assert users(wire.calls[-1][1]["body"]) == ["prompt A", "prompt B"]
    if memory:
        return
    code, out, err = run_lines(monkeypatch, workspace, "prompt C\n", "-c")
    assert code == 0, err
    assert "answer-for C" in out and models(wire) == [FIRST, SECOND, SECOND]


def test_an_unknown_model_changes_nothing(tmp_path, workspace, monkeypatch, wire):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    named = ["--native-provider", "openai", "--native-model", FIRST]
    code, out, err = run_lines(
        monkeypatch, workspace, "/model openai/no-such-model\nprompt A\n", *named
    )
    assert code == 0, err
    assert "selected model" not in err
    assert "cannot run in a durable session; selection unchanged." in err
    assert models(wire) == [FIRST]


def test_settings_and_bare_model_list_the_ordinary_lines(
    tmp_path, workspace, monkeypatch, wire
):
    """Line mode: ``/settings`` and a bare ``/model`` print the ordinary
    settings view (nothing is sent)."""
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    named = ["--native-provider", "openai", "--native-model", FIRST]
    code, _out, err = run_lines(monkeypatch, workspace, "/settings\n/model\n", *named)
    assert code == 0, err
    assert err.count("pipy native REPL settings:") == 2
    assert f"active: openai/{FIRST}" in err
    assert wire.calls == []


def test_the_commands_still_refused_are_named(tmp_path, workspace, monkeypatch, wire):
    """``/reload`` and ``/export`` run (DE44zn, ``test_ordinary_transfer``) and
    a ``!`` line runs (DE44zl, ``test_ordinary_shell_lines``): none of them
    shows the notice any more."""
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    named = ["--native-provider", "openai", "--native-model", FIRST]
    code, _out, err = run_lines(
        monkeypatch, workspace, "/reload\n/export\n!ls\n", *named
    )
    assert code == 0, err
    assert err.count(durable_tui.ORDINARY_COMMANDS_UNAVAILABLE) == 0
    assert "shell lines" not in durable_tui.ORDINARY_COMMANDS_UNAVAILABLE.lower()
    assert "pipy: reloaded settings, keybindings, and resources." in err
    assert "pipy: Nothing to export yet." in err
    assert "$ ls" in err
    assert wire.calls == []


# -- review round 1 ------------------------------------------------------------------


def test_an_api_key_without_a_model_still_names_the_model(
    tmp_path, workspace, monkeypatch, wire
):
    """``--api-key`` is the starting model's key: a start without a model
    gives it to no provider, so it keeps the ``provider`` refusal."""
    code, _out, err = run_lines(monkeypatch, workspace, "", "--api-key", "k-1")
    assert code == 2 and "provider" in err
    assert session_files(tmp_path) == []


def test_the_settings_default_provider_is_the_start_s_provider(
    tmp_path, workspace, monkeypatch, wire
):
    """Only ``defaultProvider`` set: the start runs that provider's
    default model, as the ordinary start resolves it, not another one the
    environment makes available."""
    from pipy_harness.native.repl_state import DEFAULT_NATIVE_MODELS

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-key")
    config = tmp_path / "PIPY_CONFIG_HOME"
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text(json.dumps({"defaultProvider": "anthropic"}))
    code, out, err = run_lines(monkeypatch, workspace, "prompt A\n")
    assert code == 0, err
    assert models(wire) == [DEFAULT_NATIVE_MODELS["anthropic"]]


def test_a_model_of_a_provider_without_credentials_changes_nothing(
    tmp_path, workspace, monkeypatch, wire
):
    """``--api-key`` belongs to the starting provider: another provider
    without credentials is refused, not switched to."""
    named = ["--native-provider", "openai", "--native-model", FIRST]
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        f"/model anthropic/{DEFAULT_ANTHROPIC}\nprompt A\n",
        *named,
        "--api-key",
        "k-1",
    )
    assert code == 0, err
    # The ordinary message of a provider without credentials (review round 3).
    assert "pipy: anthropic is unavailable (auth-missing); selection unchanged." in err
    assert models(wire) == [FIRST]


DROP = (
    "from pipy_harness.extensions import InputHandled\n"
    "def on_input(event, ctx):\n"
    "    if event.text == 'drop':\n"
    "        return InputHandled()\n"
    "def activate(api):\n"
    "    api.on('input', on_input)\n"
)


def test_an_input_hook_handling_a_line_before_a_model_keeps_the_session(
    tmp_path, workspace, monkeypatch, wire
):
    """An ``input`` hook that handles a prompt before any model is chosen
    runs nothing (there is no store yet) and the session goes on."""
    extensions = tmp_path / "PIPY_CONFIG_HOME" / "extensions"
    extensions.mkdir(parents=True)
    (extensions / "drop.py").write_text(DROP)
    code, _out, err = run_lines(
        monkeypatch, workspace, "drop\n/settings\nprompt A\n", base=["--no-tools"]
    )
    assert code == 0, err
    assert "pipy native REPL settings:" in err
    assert err.count(durable_tui.NO_MODEL_PROMPT) == 1
    assert wire.calls == [] and session_files(tmp_path) == []


def test_a_read_only_store_takes_no_model_or_level_change(tmp_path):
    """A store the terminal turned read-only (an unseedable migration)
    refuses the switch and the level cycle before any write."""
    from types import SimpleNamespace

    from pipy_harness.durable_tui_models import Configuration

    configured = []

    class Session:
        _product = SimpleNamespace(
            configure=lambda **o: configured.append(o), imported_refusal=None
        )
        _read_only_reason = "read only here"

        def _view_refused(self):
            return True

    models = SimpleNamespace(
        state=None,  # never reached: the gate comes first
        settings=SimpleNamespace(get_prompt_history_enabled=lambda: False),
    )
    configuration = Configuration(Session(), models)
    assert configuration.switch(f"openai/{FIRST}", persist=True) == (
        False,
        "pipy: read only here",
    )
    result = configuration._cycle_thinking()
    assert result is not None and not result.success
    assert result.diagnostic == "read only here" and configured == []


# -- review round 2 ------------------------------------------------------------------


def test_an_unseedable_migration_takes_no_change_before_its_first_prompt():
    """The product knows at the open that a migrated store's imported
    history cannot be seeded; the switch refuses then, before any prompt
    turned the terminal read-only (a write would end its reversibility)."""
    from types import SimpleNamespace

    from pipy_harness.durable_tui_models import Configuration

    configured = []

    class Session:
        _product = SimpleNamespace(
            configure=lambda **o: configured.append(o), imported_refusal="no seed"
        )

        def _view_refused(self):
            return False

    models = SimpleNamespace(
        state=None,
        settings=SimpleNamespace(get_prompt_history_enabled=lambda: False),
    )
    configuration = Configuration(Session(), models)
    expected = "pipy: " + durable_tui.MIGRATED_READ_ONLY.format(reason="no seed")
    assert configuration.switch(f"openai/{FIRST}", persist=False) == (False, expected)
    assert configured == []


def test_an_extension_command_before_a_model_takes_no_busy_input():
    """What an extension command queues before the store exists waits for
    the first prompt's run: nothing runs now, so the editor does not hand
    a typed line to a queue with no store."""
    from types import SimpleNamespace

    ran = []

    class Session:
        _product = None
        _transcript = SimpleNamespace(add_notice=lambda _text: None)
        _binding = SimpleNamespace(
            hooks=SimpleNamespace(
                command=lambda _name: object(),
                run_command=lambda _name: SimpleNamespace(notice=lambda: None),
            )
        )
        _run_held = durable_tui.DurableTerminalSession._run_held

        def _view_refused(self):
            return False

        def _run(self, work, **_options):
            ran.append(work)

    assert durable_tui.DurableTerminalSession._extension_command(Session(), "/ext")
    assert ran == []


def test_a_resumed_store_s_level_is_the_configuration_s(
    tmp_path, workspace, monkeypatch, wire
):
    """``/resume`` binds another store: the selectors and the settings
    dialog show its level, as the ordinary resume restores it, not the
    level of the store left behind."""
    from pipy_harness.durable_tui_models import Configuration

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    named = ["--native-provider", "openai", "--native-model", REASONING]
    code, _out, err = run_lines(
        monkeypatch, workspace, f"/model openai/{REASONING}:high\nprompt A\n", *named
    )
    assert code == 0, err
    assert wire.calls[-1][1]["body"]["reasoning_effort"] == "high"
    (first,) = session_files(tmp_path)
    shown = []
    opened = Configuration.opened

    async def spied(self):
        await opened(self)
        state = self._models.state
        shown.append((state.current_selection().model_id, state.thinking_level))

    monkeypatch.setattr(Configuration, "opened", spied)
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        f"/resume {tmp_path / first}\nprompt B\n",
        *named,
        "--thinking",
        "low",
    )
    assert code == 0, err
    assert shown == [(REASONING, "low"), (REASONING, "high")]
    assert wire.calls[-1][1]["body"]["reasoning_effort"] == "high"


REWRITE = (
    "from pipy_harness.extensions import InputTransform\n"
    "def on_input(event, ctx):\n"
    "    return InputTransform(event.text + ' rewritten')\n"
    "def activate(api):\n"
    "    api.on('input', on_input)\n"
)


def test_the_prompt_recall_keeps_the_typed_line(tmp_path, workspace, monkeypatch, wire):
    """The ordinary recall stores the prompt as typed, not what an
    ``input`` hook made of it (``prompt_for_recall``)."""
    history = tmp_path / "history.json"
    monkeypatch.setenv("PIPY_PROMPT_HISTORY_PATH", str(history))
    config = tmp_path / "PIPY_CONFIG_HOME"
    (config / "extensions").mkdir(parents=True)
    (config / "extensions" / "rewrite.py").write_text(REWRITE)
    (config / "settings.json").write_text(
        json.dumps({"promptHistory": {"enabled": True}})
    )
    code, _out, err = run_lines(
        monkeypatch,
        workspace,
        "prompt A\n",
        "--native-provider",
        "openai",
        "--native-model",
        FIRST,
        base=["--no-tools"],
    )
    assert code == 0, err
    assert users(wire.calls[0][1]["body"])[-1] == "prompt A rewritten"
    assert json.loads(history.read_text())["entries"] == ["prompt A"]


# -- review round 3 ------------------------------------------------------------------


def test_the_settings_view_counts_the_api_key_for_its_provider_alone(
    tmp_path, workspace, monkeypatch, wire
):
    """The selector, the cycle and the settings view and picker list as
    available only what a switch can run: ``--api-key`` is the starting
    provider's."""
    named = ["--native-provider", "openai", "--native-model", FIRST]
    code, _out, err = run_lines(
        monkeypatch, workspace, "/settings\n", *named, "--api-key", "k-1"
    )
    assert code == 0, err
    assert f"anthropic/{DEFAULT_ANTHROPIC} [unavailable (auth-missing)]" in err
    assert f"openai/{FIRST} [unavailable" not in err


def test_a_failed_read_after_resume_keeps_the_resumed_store(
    tmp_path, workspace, monkeypatch, wire
):
    """The dialog's sync after ``/resume`` is display only: a failed read
    neither refuses the switch nor keeps the store left behind open."""
    from pipy_harness.durable_tui_models import Configuration
    from pipy_harness.sdk import DurableProductError

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    named = ["--native-provider", "openai", "--native-model", FIRST]
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n", *named)
    assert code == 0, err
    (first,) = session_files(tmp_path)
    opened = Configuration.opened
    reads = []

    async def failing(self):
        reads.append(self)
        if len(reads) > 1:
            raise DurableProductError("closed")
        await opened(self)

    monkeypatch.setattr(Configuration, "opened", failing)
    code, _out, err = run_lines(
        monkeypatch, workspace, f"/resume {tmp_path / first}\nprompt B\n", *named
    )
    assert code == 0, err
    assert len(reads) == 2 and "refused" not in err
    assert users(wire.calls[-1][1]["body"]) == ["prompt A", "prompt B"]


def test_a_prompt_deferred_past_its_run_is_recalled_as_typed():
    """A line typed during a run that met the ``input`` hooks and runs as
    the next prompt is recalled as it was typed."""
    from concurrent.futures import Future
    from types import SimpleNamespace

    from test_ordinary_extension_hooks import _Hooks

    from pipy_harness.native.ui.components.input_editor import EditingAction

    recalled, sent = [], []

    def done(value):
        future: Future = Future()
        future.set_result(value)
        return future

    class Session:
        _resolve = None
        _binding = SimpleNamespace(resource=None, settings=None, hooks=_Hooks())
        _product = object()
        _configuration = SimpleNamespace(
            history=SimpleNamespace(record=recalled.append)
        )
        read_only = False
        busy_input = durable_tui.DurableTerminalSession.busy_input
        _queued_input = durable_tui.DurableTerminalSession._queued_input
        take_later = durable_tui.DurableTerminalSession.take_later
        prompt = durable_tui.DurableTerminalSession.prompt
        _intake = durable_tui.DurableTerminalSession._intake

        def __init__(self):
            self._later = []
            self._worker = SimpleNamespace(schedule=lambda work: done(work()))

        def _view_refused(self):
            return False

        def _queue(self, admitted, mode):
            return "later"  # the run ended meanwhile

        def _run(self, work):
            sent.append(work())

        def _turn(self, admitted):
            return admitted.text

    session = Session()
    session.busy_input(EditingAction.FOLLOW_UP, "swap")
    session.busy_input(EditingAction.FOLLOW_UP, "kept")
    durable_tui._prompts(SimpleNamespace(read_line=lambda _prompt: ""), session)
    assert sent == ["swapped", "kept"]
    assert recalled == ["swap", "kept"]


# -- review round 4 ------------------------------------------------------------------


def test_the_api_key_counts_for_every_provider_when_the_start_chooses(
    tmp_path, workspace, monkeypatch, wire
):
    """The startup selection is the ordinary one: ``--api-key`` makes the
    saved default's provider available, so the start runs it (with the
    key) rather than a provider of the environment; only the editor's
    availability afterwards counts the key for that provider alone."""
    from pipy_harness.native.repl_state import NativeDefaultsStore, NativeModelSelection

    NativeDefaultsStore().save(NativeModelSelection("anthropic", DEFAULT_ANTHROPIC))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\n", "--api-key", "k-1"
    )
    assert code == 0, err
    assert models(wire) == [DEFAULT_ANTHROPIC]


# -- the editor (PTY): hotkeys, then a kill -----------------------------------------

ROUTED = r"""
from dataclasses import replace as _replace
from pipy_harness.native.catalog_state import ProviderCatalogState as _Catalog
from pipy_harness.native.thinking import clamp_thinking_level as _clamp
def _routed(args, _workspace, _settings):
    row = _Catalog(env={}).find(args.native_provider, args.native_model)
    spec = _replace(row, api="openai-completions")
    return DurableProviderProfile(spec, auth_path=root / "auth.json", env={},
        runtime_api_key="fixture-key", http_client=Marked(),
        thinking=_clamp(spec, args.thinking or "off"))
ordinary_startup.startup_profile = _routed
"""
PROGRAM = PRELUDE + LAUNCH.replace(
    "ordinary_startup.startup_profile = lambda *a, **k: profile\n", ROUTED
)


def bodies(root):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT body FROM providers")]


@pytest.fixture
def pty_root(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    path = tmp_path / "work"
    path.mkdir()
    return tmp_path, path


def editor(root, workspace, *argv, policy="1", key="fixture-key", **extra):
    keys = {} if key is None else {"OPENAI_API_KEY": key}
    return TuiChild(
        PROGRAM,
        root,
        PIPY_TEST_ARGV=json.dumps([*argv, *BASE]),
        PIPY_TEST_WORKSPACE=str(workspace),
        PIPY_DURABLE_DEFAULT=policy,
        **keys,
        **extra,
    )


def test_editor_hotkeys_switch_the_model_and_level_then_a_kill_resumes_once(
    pty_root,
):
    """Ctrl+P moves to the next scoped model, Shift+Tab to the next
    thinking level; prompt A's request carries both. SIGKILL while it is in
    flight; ``-c`` in a fresh terminal resumes A once on the same model and
    level and B answers: three requests, every one on the switched model."""
    root, workspace = pty_root
    scoped = ["--models", f"openai/{FIRST},openai/{REASONING}"]
    named = ["--native-provider", "openai", "--native-model", FIRST]
    first = editor(root, workspace, *named, *scoped, PIPY_TEST_HOLD="A")
    try:
        assert first.event()["event"] == "launch"
        shown = first.ready_after(b"(new store)")
        first.type("\x10")  # Ctrl+P
        shown = first.ready_after(
            f"selected model openai/{REASONING}".encode(), after=shown
        )
        first.type("\x1b[Z")  # Shift+Tab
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
        second.ready_after(b"answer-for B", after=answered)
        second.type("\x04")
        assert second.exited() == 0
        text = second.screen_text().splitlines()
    finally:
        second.close()
    once(text, "answer-for A")
    once(text, "answer-for B")
    sent = bodies(root)
    assert len(sent) == 3
    assert {body["model"] for body in sent} == {REASONING}
    assert {body.get("reasoning_effort") for body in sent} == {"low"}


def test_the_model_cycle_skips_a_provider_the_switch_would_refuse(pty_root):
    """``--api-key`` serves the starting provider only: Ctrl+P passes over
    a scoped model of a provider without credentials (the switch would
    refuse it) to the next one it can run."""
    root, workspace = pty_root
    scoped = [
        "--models",
        f"openai/{FIRST},anthropic/{DEFAULT_ANTHROPIC},openai/{REASONING}",
    ]
    named = ["--native-provider", "openai", "--native-model", FIRST]
    child = editor(root, workspace, *named, *scoped, "--api-key", "k-1", key=None)
    try:
        assert child.event()["event"] == "launch"
        shown = child.ready_after(b"(new store)")
        child.type("\x10")  # Ctrl+P
        shown = child.ready_after(
            f"selected model openai/{REASONING}".encode(), after=shown
        )
        # Past the last openai model the cycle wraps over the anthropic one.
        child.type("\x10")
        shown = child.ready_after(
            f"selected model openai/{FIRST}".encode(), after=shown
        )
        child.type("prompt A\r")
        child.ready_after(b"answer-for A", after=shown)
        child.type("\x04")
        assert child.exited() == 0
    finally:
        child.close()
    assert [body["model"] for body in bodies(root)] == [FIRST]
