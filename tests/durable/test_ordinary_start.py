"""DE44m: settings and resources on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` every ordinary route (print, JSON, RPC, the
ordinary SDK and the terminal) resolves a start as the ordinary session
does and stores it at the boundary, before its input is admitted (Pi
``configure`` with ``instructions`` and ``maxTurns``):

* the system prompt is composed at every start (``--system-prompt``,
  ``--append-system-prompt``, ``--no-context-files``, ``--no-skills``,
  ``--skill``, the settings and trust of that start); a continued store
  takes it, and a run keeps the prompt it was seeded with;
* ``--tool-budget`` is the store's budget from that start on;
* skill commands, prompt templates and custom commands in a prompt are
  expanded and the expansion is the admitted input; an extension command
  refuses ``commands``;
* ``--api-key`` is the starting model's runtime key (never stored);
* RPC takes its provider from the settings' defaults, ``--approve`` and
  ``--models``; the SDK takes ``settings`` and every resource option.

SQLite evidence comes from fresh processes: a print writer SIGKILLed after
its start was stored, and one SIGKILLed after a run seeded with another
prompt was admitted, recovered by JSON in another process.
"""

from __future__ import annotations

import io
import json
import signal
from pathlib import Path
from typing import Any, cast

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_ordinary_sdk import Recording, record_requests
from test_ordinary_tool_stops import Script

from pipy_harness import cli, ordinary_selection, ordinary_startup, sdk
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.resource_loading import RuntimeResourceOptions
from pipy_harness.native.settings import SettingsManager
from pipy_harness.ordinary_start import DurableOrdinaryUnsupported

ENV = "PIPY_DURABLE_DEFAULT"
BASE = ["--no-tools", "-ne"]
# A catalog model, so the RPC model list resolves the starting row.
MODEL = "gpt-6.1-sol"
SUPPORT = str(Path(__file__).parent)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    monkeypatch.delenv("PIPY_THEME", raising=False)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


def profile(root, wire, key="fixture-key"):
    return sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth" / "auth.json",
        env={},
        runtime_api_key=key,
        http_client=wire,
    )


@pytest.fixture
def wire(tmp_path, monkeypatch):
    """Offline injection: the profile the ordinary start resolves; the
    arguments it was resolved from are kept."""
    value = Wire()
    value.args = []

    def resolve(args, *_rest, **_kwargs):
        value.args.append(args)
        return profile(tmp_path, value)

    monkeypatch.setattr(ordinary_startup, "startup_profile", resolve)
    return value


class Stdin(io.StringIO):
    tty = False

    def isatty(self):
        return self.tty


class Streams:
    def __init__(self, monkeypatch, tty=False):
        self.out = io.BytesIO()
        self.err = io.StringIO()
        stdout = io.TextIOWrapper(self.out, encoding="utf-8", write_through=True)
        monkeypatch.setattr("sys.stdout", stdout)
        monkeypatch.setattr("sys.stderr", self.err)
        stdin = Stdin("")
        stdin.tty = tty
        monkeypatch.setattr("sys.stdin", stdin)

    @property
    def stdout(self):
        return self.out.getvalue().decode("utf-8")

    @property
    def stderr(self):
        return self.err.getvalue()


def run(monkeypatch, workspace, *argv, tty=False):
    streams = Streams(monkeypatch, tty)
    code = cli.main([*argv, "--cwd", str(workspace)])
    return code, streams


def stores(root):
    return sorted(p for p in root.rglob("*.sqlite") if p.name != "effects.sqlite")


def session_files(root):
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.suffix in (".sqlite", ".jsonl") and p.name != "effects.sqlite"
    )


def header(store, workspace):
    """The store's binding header, read by an independent owner."""
    with sdk.open_durable_sync_session(store, workspace=workspace) as session:
        return session._product._header()


def stored_prompt(value):
    return decode_canonical(value["template"]).request.system_prompt


def stops(store):
    from pipy_harness.native.durable import tool_stops
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    storage = open_sqlite_storage(str(store), mode="open")
    try:
        return tool_stops.stored(storage)
    finally:
        storage.close()


def user_text(request):
    return request.messages[-1].content.value


def _skill(tmp_path):
    skills = tmp_path / "PIPY_CONFIG_HOME" / "skills"
    skills.mkdir(parents=True)
    (skills / "lint.md").write_text(
        "---\nname: lint\ndescription: Lint the code\n---\nRun the linter.\n"
    )


def _template(tmp_path) -> Path:
    path = tmp_path / "greet.md"
    path.write_text("---\ndescription: Greet\n---\nHello $1, from the template.\n")
    return path


# -- the system prompt of each start ---------------------------------------------


FLAGS = {
    "system_prompt": ["--system-prompt", "Other preamble."],
    "append_system_prompt": ["--append-system-prompt", "More rules."],
    "no_context_files": ["--no-context-files"],
    "no_skills": ["--no-skills"],
    "skill": ["--skill", "SKILL"],
}


@pytest.mark.parametrize("flag", sorted(FLAGS))
def test_continuing_a_store_takes_the_starts_system_prompt(
    tmp_path, workspace, monkeypatch, wire, flag
):
    """The ordinary session composes its prompt at every start, so a store
    continued with prompt flags sends the prompt a new session with them
    sends (here: Memory), and a start without them sends the default again.
    Each run keeps the template it was seeded from (``bindings``)."""
    monkeypatch.setenv(ENV, "1")
    _skill(tmp_path)
    (workspace / "AGENTS.md").write_text("Project rules: be brief.\n")
    extra = tmp_path / "extra"
    extra.mkdir()
    (extra / "fmt.md").write_text(
        "---\nname: fmt\ndescription: Format the code\n---\nRun the formatter.\n"
    )
    flags = [str(extra / "fmt.md") if f == "SKILL" else f for f in FLAGS[flag]]
    seen = record_requests(monkeypatch)
    # With tools: the prompt lists the skills the read tool can load.
    base = ["-ne"]
    assert run(monkeypatch, workspace, "-p", *base, "first")[0] == 0
    code, streams = run(monkeypatch, workspace, "-p", "-c", *base, *flags, "second")
    assert code == 0, streams.stderr
    assert run(monkeypatch, workspace, "-p", "-c", *base, "third")[0] == 0
    (store,) = stores(tmp_path)
    code, streams = run(
        monkeypatch, workspace, "-p", "--no-session", *base, *flags, "x"
    )
    assert code == 0, streams.stderr
    default, changed, again, memory = (r.system_prompt for r in seen)
    assert changed == memory and changed != default and again == default
    assert [user_text(r) for r in seen] == ["first", "second", "third", "x"]
    # Reopened twice by independent owners: each run kept its template and
    # nothing runs again.
    for _ in range(2):
        value = header(store, workspace)
        assert stored_prompt(value) == default
        assert [stored_prompt(b) for b in value["bindings"]] == [default, changed]
        assert len(seen) == 4 and len(wire.calls) == 4


def test_reopening_with_the_same_start_writes_nothing(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    assert run(monkeypatch, workspace, "-p", "-c", *BASE, "second")[0] == 0
    assert "bindings" not in header(store, workspace)


def test_the_print_route_reads_the_project_prompt_under_its_trust(
    tmp_path, workspace, monkeypatch, wire
):
    """``--approve`` admits the project's ``.pipy/APPEND_SYSTEM.md`` as the
    ordinary start does; continuing without it leaves it out again."""
    monkeypatch.setenv(ENV, "1")
    (workspace / ".pipy").mkdir()
    (workspace / ".pipy" / "APPEND_SYSTEM.md").write_text("Project addendum.\n")
    seen = record_requests(monkeypatch)
    assert run(monkeypatch, workspace, "-p", *BASE, "--approve", "a")[0] == 0
    assert run(monkeypatch, workspace, "-p", "-c", *BASE, "--no-approve", "b")[0] == 0
    assert "Project addendum." in seen[0].system_prompt
    assert "Project addendum." not in seen[1].system_prompt


def test_a_migrated_store_takes_the_starts_prompt_and_reverses(
    tmp_path, workspace, monkeypatch, wire
):
    """A migrated session keeps its staged template until a start stores
    another; the reverse export carries the later writes as before."""
    from test_legacy_seed import migrate

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.session_migration import reverse_migration
    from pipy_harness.native.session_tree import MessageEntry, NativeSessionTree

    monkeypatch.setenv(ENV, "1")
    tree = NativeSessionTree.create(workspace)
    tree.append_message(AgentUserMessage(ProductContent("legacy question")))
    tree.append_message(AgentAssistantMessage(ProductContent("legacy answer")))
    tree.close_writer()
    assert tree.path is not None
    (tmp_path / "stores").mkdir(mode=0o700)
    store = migrate(tmp_path, tree.path, workspace, prompt="Migrated preamble.")
    assert stored_prompt(header(store, workspace)) == "Migrated preamble."
    flags = ["--system-prompt", "Other preamble."]
    code, streams = run(
        monkeypatch,
        workspace,
        "-p",
        "--session",
        str(tree.path),
        *BASE,
        *flags,
        "after",
    )
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    system = wire.calls[0][1]["body"]["messages"][0]
    assert system["role"] == "system"
    assert "Other preamble." in system["content"]
    assert "Migrated preamble." not in system["content"]
    assert "Other preamble." in stored_prompt(header(store, workspace))
    reverse_migration(tree.path, store, workspace=workspace)
    reopened = NativeSessionTree.open(tree.path, persist=False)
    texts = [
        cast(Any, e.message).content.value
        for e in reopened.get_branch()
        if isinstance(e, MessageEntry)
    ]
    assert texts == ["legacy question", "legacy answer", "after", "done"]


# -- the tool budget of each start ---------------------------------------------------


def _budget_wire(tmp_path, monkeypatch, *rounds):
    value = Script(*rounds)
    monkeypatch.setattr(
        ordinary_startup,
        "startup_profile",
        lambda *_a, **_k: profile(tmp_path, value),
    )
    return value


def _exhausted(wire, request):
    return any(
        "tool budget exhausted (limit 1)" in str(m.get("content"))
        for m in wire.calls[request][1]["body"]["messages"]
        if m["role"] == "tool"
    )


@pytest.mark.parametrize("flags", [[], ["--no-session"]], ids=["sqlite", "memory"])
def test_the_tool_budget_is_the_starts(tmp_path, workspace, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    (workspace / "a.txt").write_text("a\n")
    calls = (("ls", '{"path": "."}'), ("ls", '{"path": "."}'))
    wire = _budget_wire(tmp_path, monkeypatch, calls, ())
    code, streams = run(
        monkeypatch, workspace, "-p", "-ne", *flags, "--tool-budget", "1", "go"
    )
    assert code == 0, streams.stderr
    # The second call of the round is over the budget of 1.
    assert _exhausted(wire, 1)
    if flags:
        return
    (store,) = stores(tmp_path)
    assert stops(store) == {"budget": 1, "malformed": 3}
    _budget_wire(tmp_path, monkeypatch)
    for budget, expected in (("7", 7), (None, 50)):
        extra = [] if budget is None else ["--tool-budget", budget]
        code, streams = run(monkeypatch, workspace, "-p", "-c", "-ne", *extra, "x")
        assert code == 0, streams.stderr
        assert stops(store) == {"budget": expected, "malformed": 3}


# -- commands in a prompt -----------------------------------------------------------


@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
@pytest.mark.parametrize("flags", [[], ["--no-session"]], ids=["sqlite", "memory"])
def test_skill_and_template_commands_expand_into_the_input(
    tmp_path, workspace, monkeypatch, wire, mode, flags
):
    from pipy_harness.native.resources import dispatch_resource_command
    from pipy_harness.ordinary_start import ordinary_resources

    monkeypatch.setenv(ENV, "1")
    _skill(tmp_path)
    template = _template(tmp_path)
    seen = record_requests(monkeypatch)
    argv = [*mode, *BASE, *flags, "--prompt-template", str(template)]
    code, streams = run(monkeypatch, workspace, *argv, "/greet Bob")
    assert code == 0, streams.stderr
    assert user_text(seen[0]) == "Hello Bob, from the template.\n"
    assert "ran prompt template 'greet'" in streams.stderr
    if flags:
        return
    resources = ordinary_resources(
        workspace, SettingsManager.for_workspace(workspace, project_trusted=False), None
    )
    skill = dispatch_resource_command("/skill:lint now", resources, prompt=True)
    assert skill is not None and skill.is_run
    code, streams = run(monkeypatch, workspace, *mode, "-c", *BASE, "/skill:lint now")
    assert code == 0, streams.stderr
    assert user_text(seen[1]) == skill.provider_text
    assert "Run the linter." in user_text(seen[1])
    # Any other ``/name`` is the prompt as it stands (Pi ``prompt``).
    code, streams = run(monkeypatch, workspace, *mode, "-c", *BASE, "/compact now")
    assert code == 0, streams.stderr
    assert user_text(seen[2]) == "/compact now"
    (store,) = stores(tmp_path)
    with sdk.open_durable_sync_session(store, workspace=workspace) as session:
        users = [
            m.decode().content.value
            for m in session.completed().messages
            if type(m.decode()) is AgentUserMessage
        ]
    assert users == [
        "Hello Bob, from the template.\n",
        skill.provider_text,
        "/compact now",
    ]


def _command_extension(tmp_path):
    extensions = tmp_path / "PIPY_CONFIG_HOME" / "extensions"
    extensions.mkdir(parents=True)
    (extensions / "hello.py").write_text(
        "def activate(api):\n"
        "    api.register_command('hello', 'Say hi', lambda ctx, args: None)\n"
    )


def test_an_extension_command_runs_and_admits_nothing(
    tmp_path, workspace, monkeypatch, wire
):
    """DE44v: the command runs as in the ordinary prompt mode (it refused
    ``commands`` under DE44m); no input is admitted
    (test_ordinary_extension_hooks.py)."""
    monkeypatch.setenv(ENV, "1")
    _command_extension(tmp_path)
    code, streams = run(monkeypatch, workspace, "-p", "--no-tools", "/hello there")
    assert (code, streams.stdout) == (0, ""), streams.stderr
    assert wire.calls == []


def test_file_references_resolve_on_print(tmp_path, workspace, monkeypatch, wire):
    """DE44t (test_ordinary_file_references.py has the requests)."""
    monkeypatch.setenv(ENV, "1")
    (workspace / "notes.txt").write_text("private")
    seen = record_requests(monkeypatch)
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "read @notes.txt @gone")
    assert code == 0, streams.stderr
    assert streams.stderr.startswith("pipy: @gone reference skipped: ")
    assert "private" in user_text(seen[0]) and len(wire.calls) == 1


# -- the runtime API key ------------------------------------------------------------


def test_api_key_reaches_the_start(tmp_path, workspace, monkeypatch, wire):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "--api-key", "k-1", "x")
    assert code == 0, streams.stderr
    assert [a.api_key for a in wire.args] == ["k-1"]


def test_the_start_profile_carries_the_runtime_key(tmp_path, workspace):
    """``startup_profile`` gives ``--api-key`` to the starting model as its
    runtime key; a prepared generation saves only that one was given."""
    from types import SimpleNamespace

    from pipy_harness.native.catalog_state import ProviderCatalogState

    spec = next(
        s for s in ProviderCatalogState(env={}).catalog.get_all() if s.api != "fake"
    )
    args = SimpleNamespace(
        native_provider=spec.provider_name,
        native_model=spec.model_id,
        thinking=None,
        api_key="k-2",
    )
    settings = SettingsManager.for_workspace(workspace, project_trusted=False)
    found = ordinary_startup.startup_profile(args, workspace, settings)
    assert found._driver.runtime_api_key == "k-2"
    args.api_key = None
    assert (
        ordinary_startup.startup_profile(
            args, workspace, settings
        )._driver.runtime_api_key
        is None
    )


# -- the ordinary SDK -----------------------------------------------------------------


def test_the_sdk_takes_settings_and_resources_as_the_ordinary_sdk(
    tmp_path, workspace, monkeypatch
):
    """The same settings and resource options give the durable SDK the
    ordinary SDK's system prompt, and a prompt template its expansion."""
    _skill(tmp_path)
    template = _template(tmp_path)
    (workspace / ".pipy").mkdir()
    (workspace / ".pipy" / "APPEND_SYSTEM.md").write_text("Project addendum.\n")
    resources = RuntimeResourceOptions(prompt_template_paths=(template,))

    def settings():
        return SettingsManager.for_workspace(workspace, project_trusted=True)

    ordinary = Recording()
    with sdk.create_product_session(
        workspace=workspace,
        provider=ordinary,
        tools={},
        settings=settings(),
        resources=resources,
        load_context_files=False,
    ) as session:
        session.submit("/greet Ann")
    [expected] = ordinary.requests

    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, Wire()),
        tools={},
        settings=settings(),
        resources=resources,
        load_context_files=False,
    ) as session:
        result = session.submit("/greet Ann")
    assert seen[0].system_prompt == expected.system_prompt
    assert "Project addendum." in seen[0].system_prompt
    assert (
        user_text(seen[0]) == expected.user_prompt == "Hello Ann, from the template.\n"
    )
    assert result.messages[0].content.value == "Hello Ann, from the template.\n"


def test_the_sdk_opens_a_store_with_its_start(tmp_path, workspace, monkeypatch, wire):
    """``open_product_session`` composes the prompt from its own arguments
    and stores it before the first input, as an ordinary open does."""
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    (workspace / ".pipy").mkdir()
    (workspace / ".pipy" / "APPEND_SYSTEM.md").write_text("Project addendum.\n")
    with sdk.open_product_session(
        workspace=workspace,
        session_path=store,
        provider=profile(tmp_path, wire),
        tools={},
        settings=SettingsManager.for_workspace(workspace, project_trusted=True),
    ) as session:
        session.submit("second")
    assert "Project addendum." not in seen[0].system_prompt
    assert "Project addendum." in seen[1].system_prompt


# -- RPC ------------------------------------------------------------------------------


def _rpc(root, *argv):
    from test_ordinary_rpc import Ordinary

    return Ordinary(root, "--mode", "rpc", *argv)


def test_rpc_takes_its_start_from_the_ordinary_resolution(tmp_path, monkeypatch, wire):
    """Without provider flags (the settings' defaults), with ``--approve``,
    ``--models``, system prompt, skill and template flags: the route serves,
    composes the ordinary prompt and expands the template."""
    from test_ordinary_rpc import ask, ends

    monkeypatch.setenv(ENV, "1")
    config = tmp_path / "PIPY_CONFIG_HOME"
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text(
        json.dumps({"defaultProvider": "openai", "defaultModel": "gpt-test"})
    )
    _skill(tmp_path)
    template = _template(tmp_path)
    seen = record_requests(monkeypatch)
    argv = (
        "--no-tools",
        "-ne",
        "--approve",
        "--models",
        "openai/*",
        "--append-system-prompt",
        "RPC rules.",
        "--prompt-template",
        str(template),
    )
    rpc = _rpc(tmp_path, *argv)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "/greet Cy"})[
            "success"
        ]
        rpc.until(ends(1))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    assert messages[0]["content"][0]["text"] == "Hello Cy, from the template.\n"
    assert "RPC rules." in seen[0].system_prompt
    (args,) = wire.args
    assert args.native_provider is None and args.trust_override is True


def test_rpc_continues_a_store_with_its_starts_prompt(tmp_path, monkeypatch, wire):
    from test_ordinary_rpc import ask, ends

    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    for number, flags in enumerate(((), ("-c", "--system-prompt", "RPC preamble."))):
        rpc = _rpc(tmp_path, "--no-tools", "-ne", *flags)
        try:
            # A committed request ID is a resend: each input gets its own.
            ask_id = f"p{number}"
            assert ask(rpc, {"id": ask_id, "type": "prompt", "message": "go"})[
                "success"
            ]
            rpc.until(ends(1))
        finally:
            assert rpc.close() == 0
    assert "RPC preamble." not in seen[0].system_prompt
    assert seen[1].system_prompt.startswith("RPC preamble.")
    assert len(stores(tmp_path)) == 1


def test_rpc_cycles_the_scoped_models(tmp_path, workspace):
    """``cycle_model`` cycles the models ``enabledModels`` (``--models``)
    keeps and says so, as the ordinary ``cycle_model``."""
    from types import SimpleNamespace

    from pipy_harness.durable_rpc_settings import CatalogModels

    settings = SettingsManager.for_workspace(workspace, project_trusted=False)
    models = CatalogModels(
        SimpleNamespace(workspace=workspace), SimpleNamespace(), settings
    )
    specs = [
        SimpleNamespace(provider_name="a", model_id="one"),
        SimpleNamespace(provider_name="a", model_id="two"),
        SimpleNamespace(provider_name="b", model_id="three"),
    ]
    models._catalog = SimpleNamespace(
        get_all=lambda: specs,
        provider_configured=lambda _provider: True,
        filter_account_models=lambda rows: rows,
    )
    assert models.available() == [("a", "one"), ("a", "two"), ("b", "three")]
    assert models.scoped is False
    scoped = SettingsManager.for_workspace(
        workspace, project_trusted=False, overrides={"enabledModels": ["a/*"]}
    )
    models._settings = scoped
    assert models.available() == [("a", "one"), ("a", "two")]
    assert models.scoped is True


# -- the terminal ---------------------------------------------------------------------


def test_the_terminal_expands_typed_resource_commands(tmp_path, workspace):
    """After the terminal's own commands, a typed skill, template or custom
    command is sent as its expansion; other ``/`` lines are not sent."""
    from pipy_harness import durable_tui, tui_durable
    from pipy_harness.ordinary_start import ordinary_resources

    template = _template(tmp_path)
    resources = ordinary_resources(
        workspace,
        SettingsManager.for_workspace(workspace, project_trusted=False),
        RuntimeResourceOptions(prompt_template_paths=(template,)),
    )
    resolve = tui_durable._resource_line(resources)

    class Session:
        def __init__(self):
            self.sent, self.notices = [], []
            self._outer_sessions = True
            self._binding = type(
                "B",
                (),
                {"resource": staticmethod(resolve), "settings": None, "hooks": None},
            )()
            self._transcript = type(
                "T", (), {"add_notice": lambda _s, text: self.notices.append(text)}
            )()

        def _mcp(self, _text):
            return False  # no built-in MCP here

        _configuration = None  # no model commands here (DE44zk)
        _own_line = durable_tui.DurableTerminalSession._own_line
        _command = durable_tui.DurableTerminalSession._command
        command_line = durable_tui.DurableTerminalSession.command_line
        _intake = durable_tui.DurableTerminalSession._intake

        _extension_command = durable_tui.DurableTerminalSession._extension_command

        def prompt(self, text, *, expanded=False, hooked=False, mark=None, typed=None):
            self.sent.append((text, expanded))

        def notice(self, text):
            self.notices.append(text)

    session = Session()
    durable_tui._dispatch(session, "/greet Dee")
    durable_tui._dispatch(session, "/model")
    durable_tui._dispatch(session, "!ls")
    assert session.sent == [("Hello Dee, from the template.\n", True)]
    assert session.notices[0] == "pipy: ran prompt template 'greet'."
    assert session.notices[1:] == [durable_tui.COMMANDS_UNAVAILABLE] * 2


def test_the_terminal_stores_its_start_and_takes_its_flags(
    tmp_path, workspace, monkeypatch, wire
):
    """The terminal route takes ``--prompt-template`` and the prompt flags
    and stores its start when it opens a store; a positional template
    prompt is accepted, any other ``/`` line still refuses."""
    import asyncio

    from pipy_harness import durable_tui, tui_durable

    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    template = _template(tmp_path)
    driven = []

    def drive(binding, *, initial=None, failure=None):
        async def open_and_close():
            product, _host = await binding.open(lambda _line: None)
            await product.close()

        asyncio.run(asyncio.wait_for(open_and_close(), 30))
        driven.append((binding, initial))
        return 0

    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(ordinary_selection, "_stderr_is_tty", lambda: True)
    monkeypatch.setattr(durable_tui, "run_terminal", drive)
    argv = [
        "-c",
        *BASE,
        "--append-system-prompt",
        "Terminal rules.",
        "--prompt-template",
        str(template),
        "--tool-budget",
        "4",
        "/greet Eve",
    ]
    code, streams = run(monkeypatch, workspace, *argv, tty=True)
    assert code == 0, streams.stderr
    ((binding, initial),) = driven
    assert initial == "/greet Eve"
    assert binding.resource("/greet Eve")[0] == "Hello Eve, from the template.\n"
    value = header(store, workspace)
    assert "Terminal rules." in stored_prompt(value)
    assert stops(store) == {"budget": 4, "malformed": 3}
    _command_extension(tmp_path)
    code, streams = run(monkeypatch, workspace, "-c", "--no-tools", "/hello", tty=True)
    assert code == 0, streams.stderr
    assert driven[-1][0].hooks.command("/hello") == "hello"
    code, streams = run(monkeypatch, workspace, "-c", "--no-tools", "/nope", tty=True)
    assert code == 2 and "commands is not supported" in streams.stderr


# -- cuts where the start is stored --------------------------------------------------


PRINT_PROGRAM = r"""
import os
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1]);cut=sys.argv[3]
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_NATIVE_SESSIONS_ROOT']=str(root/'sessions')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from tool_support import CountedWire,counts
from pipy_harness import cli,ordinary_startup,sdk
from pipy_harness.durable_sync_api import DurableSyncSession
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
wire=CountedWire(root,())
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
ordinary_startup.startup_profile=lambda *a,**k:profile
original=DurableSyncSession.configure
def configure(self,**options):
    original(self,**options)
    if cut=='configured': barrier(cut)
DurableSyncSession.configure=configure
def committed(db):
    if cut!='admitted':return
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    if sum(r['kind']=='pi.generation' for r in rows)==2: barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','-c','--no-tools','-ne','--system-prompt','Killed preamble.','--cwd',str(root/'work'),'second'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("cut", ["configured", "admitted"])
def test_a_kill_after_the_start_was_stored_recovers_with_the_seeded_prompt(
    tmp_path, workspace, monkeypatch, cut
):
    """Killed after the start stored its prompt (before any admission): the
    next start stores its own and its input runs with it. Killed after the
    input was admitted (its run seeded with the killed start's prompt): the
    recovered run sends that prompt, the next input the recovering start's."""
    from tool_support import CountedWire, database

    monkeypatch.setenv(ENV, "1")
    database(tmp_path)
    first = CountedWire(tmp_path, ())
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", lambda *_a, **_k: profile(tmp_path, first)
    )
    seen = record_requests(monkeypatch)
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    default = seen[0].system_prompt
    (store,) = stores(tmp_path)
    with Child(PRINT_PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == 1
    killed = stored_prompt(header(store, workspace))
    assert killed.startswith("Killed preamble.")
    wire = CountedWire(tmp_path, ())
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", lambda *_a, **_k: profile(tmp_path, wire)
    )
    code, streams = run(monkeypatch, workspace, "--mode", "json", "-c", *BASE, "third")
    assert code == 0, streams.stderr
    recovered = [r.system_prompt for r in seen[1:]]
    if cut == "configured":
        # Nothing was admitted: only the recovering input runs.
        assert recovered == [default]
    else:
        # The killed input's run keeps its seeded prompt.
        assert recovered == [killed, default]
    value = header(store, workspace)
    assert stored_prompt(value) == default
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=workspace) as session:
            users = [
                m.decode().content.value
                for m in session.completed().messages
                if type(m.decode()) is AgentUserMessage
            ]
        expected = (
            ["first", "third"] if cut == "configured" else ["first", "second", "third"]
        )
        assert users == expected
    assert len(seen) == 1 + len(recovered)


# -- review round 1 ---------------------------------------------------------------


def test_the_agents_system_section_renders_the_runs_seed(workspace):
    """With an agent (DE44l) the prompt is the agent's sections: they
    render the template the run was seeded from, not a later start's
    (DE44r: by the ordinary loop's section names)."""
    import asyncio
    from types import SimpleNamespace

    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.prompt import PromptInput
    from pipy_harness.native.models import ProviderRequest
    from pipy_harness.ordinary_catalog import system_prompt_sections

    def template(prompt):
        return snapshot_provider_request(
            ProviderRequest(prompt, "", "openai", "gpt-test", workspace.resolve())
        )

    current = {"template": encode_canonical(template("Later preamble."))}

    class Read:
        async def asnapshot(self, _key):
            return SimpleNamespace(value=SimpleNamespace(thaw=lambda: current))

    sections = system_prompt_sections()
    assert sections[0].key == "preamble" and not sections[0].tag

    def rendered(prompt):
        return {
            s.key: text
            for s in sections
            if (text := asyncio.run(s.render(prompt))) is not None
        }

    seeded = PromptInput(1, None, None, {}, Read(), template("Seeded preamble."))
    assert rendered(seeded) == {"preamble": "Seeded preamble."}
    unseeded = PromptInput(1, None, None, {}, Read())  # type: ignore[arg-type]
    assert rendered(unseeded) == {"preamble": "Later preamble."}


def _system(body):
    return "".join(
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] in ("system", "developer")
    )


def test_a_start_after_a_finished_run_runs_its_prompt(tmp_path):
    """The prompt is part of the recovery catalog: an open scheduler is
    rebound to it, so the next run runs (with the new prompt) instead of
    refusing ``incompatible``."""
    import asyncio

    from test_inbox_boundaries import Script
    from test_product_configure import create
    from test_sync_product_session import texts

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await product.submit("first")
            await product.resume()
            await product.configure(system_prompt="Later preamble.", tool_budget=9)
            await product.submit("second")
            second = await product.resume()
            assert texts(second.completed)[-2:] == ["second", "done"]
        assert "Later preamble." not in _system(wire.bodies[0])
        assert _system(wire.bodies[1]) == "Later preamble."

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_refused_configuration_stores_no_start(tmp_path):
    """A model change refused ``busy`` leaves the start unwritten too, and a
    prompt change refuses ``busy`` while the scheduler runs work."""
    import asyncio

    from test_inbox_boundaries import Script
    from test_product_configure import OTHER, create, make_profile

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await product.submit("first")
            before = await product._read(product._header)
            with pytest.raises(sdk.DurableProductError, match="busy"):
                await product.configure(
                    profile=make_profile(tmp_path, wire, OTHER),
                    system_prompt="Refused preamble.",
                )
            assert await product._read(product._header) == before
            wire.gate.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                with pytest.raises(sdk.DurableProductError, match="busy"):
                    await product.configure(system_prompt="Refused preamble.")
            finally:
                wire.gate.set()
            await running
            after = await product._read(product._header)
            assert after["template"] == before["template"]
            assert "bindings" not in after

    asyncio.run(asyncio.wait_for(run(), 30))


@pytest.mark.parametrize("load", [True, False])
def test_the_sdk_reopen_takes_load_context_files(
    tmp_path, workspace, monkeypatch, wire, load
):
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    (workspace / "AGENTS.md").write_text("Context marker for the reopen.\n")
    seen = record_requests(monkeypatch)
    with sdk.open_product_session(
        workspace=workspace,
        session_path=store,
        provider=profile(tmp_path, Wire()),
        tools={},
        load_context_files=load,
    ) as session:
        session.submit("again")
    assert ("Context marker for the reopen." in seen[0].system_prompt) is load


@pytest.mark.parametrize("blocked", [True, False])
@pytest.mark.parametrize("opening", [False, True], ids=["create", "open"])
def test_the_sdk_settings_block_images(
    tmp_path, workspace, monkeypatch, wire, blocked, opening
):
    """``images.blockImages`` of the SDK's settings is read at each request,
    as the ordinary session reads it."""
    monkeypatch.setenv(ENV, "1")
    settings = SettingsManager.for_workspace(
        workspace, project_trusted=False, overrides={"images": {"blockImages": blocked}}
    )
    arguments = {
        "workspace": workspace,
        "provider": profile(tmp_path, Wire()),
        "tools": {},
        "settings": settings,
    }
    if opening:
        assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
        (store,) = stores(tmp_path)
        session = sdk.open_product_session(session_path=store, **arguments)
    else:
        session = sdk.create_product_session(**arguments)
    with session:
        getter = session._sync._product._config.profile._driver.block_images  # type: ignore[attr-defined]
        assert getter() is blocked


def test_the_rpc_model_list_takes_the_runtime_key(tmp_path, workspace, monkeypatch):
    """``--api-key`` authenticates the starting provider's models for
    ``cycle_model`` as in the ordinary model list."""
    import os
    from types import SimpleNamespace

    from pipy_harness.durable_rpc_settings import CatalogModels

    for name in list(os.environ):
        if "OPENAI" in name:
            monkeypatch.delenv(name)
    settings = SettingsManager.for_workspace(workspace, project_trusted=False)

    def providers(key):
        args = SimpleNamespace(
            native_provider="openai",
            native_model=MODEL,
            thinking=None,
            api_key=key,
        )
        models = CatalogModels(
            SimpleNamespace(workspace=workspace), args, settings, "openai"
        )
        return {provider for provider, _model in models.available()}

    assert "openai" not in providers(None)
    assert "openai" in providers("k-runtime")


def test_rpc_transitions_store_the_lifetimes_start(
    tmp_path, workspace, monkeypatch, wire
):
    """A new session and a switched-to store take the route's start, as an
    ordinary transition runs under the process's prompt and budget."""
    from test_ordinary_rpc import ask, ends

    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", "-ne", "first")
    assert code == 0, streams.stderr
    (earlier,) = stores(tmp_path)
    assert stops(earlier)["budget"] == 50
    rpc = _rpc(tmp_path, "-ne", "--tool-budget", "7", "--system-prompt", "Moved.")
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
        assert ask(rpc, {"id": "n", "type": "new_session"})["success"]
        fresh = ask(rpc, {"id": "s", "type": "get_state"})["data"]["sessionFile"]
        assert ask(
            rpc,
            {"id": "w", "type": "switch_session", "sessionPath": str(earlier)},
        )["success"]
    finally:
        assert rpc.close() == 0
    assert stops(Path(fresh))["budget"] == 7
    assert stops(earlier)["budget"] == 7
    assert stored_prompt(header(earlier, workspace)).startswith("Moved.")


def test_a_passed_through_resource_line_is_an_ordinary_turn(tmp_path, workspace):
    """A typed or initial line a skill cannot run passes through as an
    ordinary turn, so its file references resolve (DE44t); an expansion
    reads none."""
    from pipy_harness import tui_durable
    from pipy_harness.ordinary_start import expand_prompt, ordinary_resources

    (workspace / "notes.txt").write_text("private")
    resources = ordinary_resources(
        workspace, SettingsManager.for_workspace(workspace, project_trusted=False), None
    )
    resolve = tui_durable._resource_line(resources)
    text = "/skill:missing read @notes.txt"
    assert resolve(text) == (text, "pipy: no skill named 'missing'.", False)
    tui_durable._refuse_initial(text, resolve)
    passed = expand_prompt(text, resources, frozenset(), "x", workspace=workspace)
    assert passed.text == text and "private" in (passed.provider_text or "")


def test_an_extension_command_name_ends_at_the_first_space(tmp_path, workspace):
    """As the ordinary extension dispatcher: ``/hello`` then a tab is not
    the command ``hello``."""
    from pipy_harness.ordinary_start import expand_prompt, ordinary_resources

    resources = ordinary_resources(
        workspace, SettingsManager.for_workspace(workspace, project_trusted=False), None
    )
    commands = frozenset({"hello"})
    tab = expand_prompt("/hello\tthere", resources, commands, "x", workspace=workspace)
    assert tab.text == "/hello\tthere" and tab.provider_text is None
    with pytest.raises(DurableOrdinaryUnsupported) as refused:
        expand_prompt("/hello there", resources, commands, "x", workspace=workspace)
    assert refused.value.capability == "commands"


# -- review round 2 ---------------------------------------------------------------


def test_a_prompt_change_racing_the_first_run_keeps_the_next_run(tmp_path):
    """A prompt change while the first run starts commits under the
    control: the run's scheduler captures one header, so the next run runs
    with the new prompt instead of refusing ``incompatible``."""
    import asyncio

    from test_inbox_boundaries import Script
    from test_product_configure import create
    from test_sync_product_session import texts

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await product.submit("first")
            real = product._scheduler_for_run
            reached, release = asyncio.Event(), asyncio.Event()

            async def held(*args, **kwargs):
                reached.set()
                await release.wait()
                return await real(*args, **kwargs)

            product._scheduler_for_run = held  # type: ignore[method-assign]
            first = asyncio.create_task(product.resume())
            await reached.wait()
            change = asyncio.create_task(
                product.configure(system_prompt="Raced preamble.")
            )
            await asyncio.sleep(0.2)
            release.set()
            await first
            await change
            await product.submit("second")
            second = await product.resume()
            assert texts(second.completed)[-2:] == ["second", "done"]
        assert "Raced preamble." not in _system(wire.bodies[0])
        assert _system(wire.bodies[-1]) == "Raced preamble."

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_refused_switch_stores_no_start(tmp_path, workspace, monkeypatch, wire):
    """A switch to a store with a pending run refuses ``busy`` and leaves
    that store's prompt and tool budget as they were."""
    import asyncio

    from test_ordinary_rpc import ask, ends

    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", "-ne", "first")
    assert code == 0, streams.stderr
    (earlier,) = stores(tmp_path)
    before = (stored_prompt(header(earlier, workspace)), stops(earlier))

    async def pending():
        product = await sdk.open_durable_product_session(earlier, workspace=workspace)
        try:
            await product.submit("pending")
        finally:
            await product.close()

    asyncio.run(asyncio.wait_for(pending(), 30))
    rpc = _rpc(tmp_path, "-ne", "--tool-budget", "7", "--system-prompt", "Moved.")
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
        reply = ask(
            rpc,
            {"id": "w", "type": "switch_session", "sessionPath": str(earlier)},
        )
        assert not reply["success"], reply
    finally:
        assert rpc.close() == 0
    assert (stored_prompt(header(earlier, workspace)), stops(earlier)) == before


def test_the_runtime_key_authenticates_its_provider_alone(workspace, monkeypatch):
    """``--api-key`` adds the starting provider's models to the RPC model
    list and no other provider's (review round 2)."""
    import os
    from types import SimpleNamespace

    from pipy_harness.durable_rpc_settings import CatalogModels

    settings = SettingsManager.for_workspace(workspace, project_trusted=False)

    def providers(key):
        args = SimpleNamespace(
            native_provider="openai",
            native_model=MODEL,
            thinking=None,
            api_key=key,
        )
        models = CatalogModels(
            SimpleNamespace(workspace=workspace), args, settings, "openai"
        )
        return {provider for provider, _model in models.available()}

    for name in list(os.environ):
        if "OPENAI" in name:
            monkeypatch.delenv(name)
    assert providers("k-runtime") - providers(None) == {"openai"}


# -- review round 3 ---------------------------------------------------------------


def test_concurrent_model_and_prompt_changes_land_in_one_order(tmp_path):
    """A prompt change decided against a header a model change then
    replaces is decided again under the control: the store ends with one
    request's model and prompt, never one's model with the other's
    prompt."""
    import asyncio

    from test_inbox_boundaries import Script
    from test_product_configure import OTHER, create, make_profile

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await asyncio.gather(
                product.configure(
                    profile=make_profile(tmp_path, wire, OTHER),
                    system_prompt="Other preamble.",
                ),
                product.configure(
                    profile=make_profile(tmp_path, wire),
                    system_prompt="First preamble.",
                ),
            )
            model = (await product.configuration()).model
            value = await product._read(product._header)
        assert (model, stored_prompt(value)) in (
            ("gpt-other", "Other preamble."),
            (SPEC.model_id, "First preamble."),
        )

    asyncio.run(asyncio.wait_for(run(), 30))


def _migrated(tmp_path, *messages):
    import test_legacy_seed as legacy

    source, workspace = legacy.tree_with(tmp_path, *messages)
    return source, workspace, legacy.migrate(tmp_path, source, workspace)


def _reversed_texts(source, store, workspace):
    from pipy_harness.native.session_migration import reverse_migration
    from pipy_harness.native.session_tree import MessageEntry, NativeSessionTree

    reverse_migration(source, store, workspace=workspace)
    tree = NativeSessionTree.open(source, persist=False)
    return [
        cast(Any, e.message).content.value
        for e in tree.get_branch()
        if isinstance(e, MessageEntry)
    ]


def test_an_unseedable_import_opens_and_reverses_without_a_start(tmp_path):
    """A migrated store whose imported history cannot be seeded refuses
    input and execution, so an ordinary start stores nothing there: it
    still opens (the terminal reads it) and reverses (review rounds 3, 4)."""
    import asyncio

    import test_legacy_seed as legacy

    source, workspace, path = _migrated(tmp_path, *legacy.OPEN)
    before = source.read_bytes()
    wire = Wire()

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            value = await product._read(product._header)
            await product.configure(system_prompt="Imported preamble.", tool_budget=9)
            assert await product._read(product._header) == value
            with pytest.raises(sdk.DurableProductError, match="imported_history"):
                await product.submit("hello")

    asyncio.run(asyncio.wait_for(run(), 30))
    assert not wire.calls
    from pipy_harness.native.session_migration import reverse_migration

    reverse_migration(source, path, workspace=workspace)
    assert source.read_bytes() == before


def test_an_unseeded_import_takes_its_start_with_its_seed(tmp_path):
    """A migrated store's first write is its seed, so a start configured
    before any input is stored by the seeding admission's commit: opened
    and configured without input, the store is unwritten and reverses; the
    first input then runs with the start (review round 4)."""
    import asyncio

    import test_legacy_seed as legacy
    from test_sync_product_session import texts

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    before = source.read_bytes()
    wire = Wire()

    async def configured_only():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            value = await product._read(product._header)
            await product.configure(system_prompt="Seeded preamble.")
            assert await product._read(product._header) == value

    asyncio.run(asyncio.wait_for(configured_only(), 30))
    from pipy_harness.native.session_migration import reverse_migration

    reverse_migration(source, path, workspace=workspace)
    assert source.read_bytes() == before
    # Migrated again (the reversed store is set aside).
    for stale in path.parent.glob(path.name + "*"):
        stale.unlink()
    path = legacy.migrate(tmp_path, source, workspace)

    async def first_input():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            await product.configure(system_prompt="Seeded preamble.")
            await product.submit("after")
            result = await product.resume()
            assert texts(result.completed)[-2:] == ["after", "done"]
            value = await product._read(product._header)
            assert "legacy_seed" in value
            assert stored_prompt(value) == "Seeded preamble."

    asyncio.run(asyncio.wait_for(first_input(), 30))
    system = wire.calls[0][1]["body"]["messages"][0]
    assert system["role"] == "system" and system["content"] == "Seeded preamble."
    assert _reversed_texts(source, path, workspace) == [
        "legacy question",
        "legacy answer",
        "after",
        "done",
    ]


def test_the_runtime_key_follows_the_resolved_row(workspace):
    """The key belongs to the startup profile's provider, checked against
    the exact row the target profile is built from (review rounds 4, 5):
    another provider's row gets none, whatever its spelling."""
    from types import SimpleNamespace

    settings = SettingsManager.for_workspace(workspace, project_trusted=False)

    def key(provider, owner):
        args = SimpleNamespace(
            native_provider=provider,
            native_model=MODEL,
            thinking=None,
            api_key="k",
            api_key_owner=owner,
        )
        profile = ordinary_startup.startup_profile(args, workspace, settings)
        return profile._driver.runtime_api_key

    assert key("OPENAI", "openai") == "k"
    assert key("openai", None) == "k"
    assert key("openai", "anthropic") is None
    assert key("OpenAI", "OpenAI") is None


def test_the_runtime_key_follows_the_resolved_provider(workspace, monkeypatch):
    """``--native-provider`` is resolved without regard to case at
    startup; the key belongs to the startup profile's provider, so its
    models are listed and a target profile carries the key and its owner."""
    import os
    from types import SimpleNamespace

    from pipy_harness.durable_rpc_settings import CatalogModels

    for name in list(os.environ):
        if "OPENAI" in name:
            monkeypatch.delenv(name)
    settings = SettingsManager.for_workspace(workspace, project_trusted=False)
    args = SimpleNamespace(
        native_provider="OpenAI", native_model=MODEL, thinking=None, api_key="k"
    )
    owner = ordinary_startup.startup_profile(args, workspace, settings)._selection[0]
    assert owner == "openai"
    models = CatalogModels(SimpleNamespace(workspace=workspace), args, settings, owner)
    assert "openai" in {provider for provider, _model in models.available()}
    seen = []
    monkeypatch.setattr(
        ordinary_startup,
        "startup_profile",
        lambda chosen, *_a: seen.append((chosen.api_key, chosen.api_key_owner)),
    )
    models.profile("openai", MODEL)
    assert seen == [("k", "openai")]


# -- review round 5 ---------------------------------------------------------------


@pytest.mark.parametrize("second", ["budget", "reset"])
def test_pending_starts_merge_before_the_seed(tmp_path, second):
    """Starts configured before an import's seeding admission merge per
    field, and a start equal to the committed one leaves nothing pending."""
    import asyncio

    import test_legacy_seed as legacy

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    wire = Wire()

    budget = stops(path)["budget"]

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            stored = stored_prompt(await product._read(product._header))
            await product.configure(system_prompt="Pending preamble.")
            if second == "budget":
                await product.configure(tool_budget=budget + 1)
            else:
                await product.configure(system_prompt=stored)
            await product.submit("after")
            await product.resume()
            return stored

    stored = asyncio.run(asyncio.wait_for(run(), 30))
    messages = wire.calls[0][1]["body"]["messages"]
    systems = [m["content"] for m in messages if m["role"] == "system"]
    if second == "budget":
        assert systems == ["Pending preamble."]
        assert stops(path)["budget"] == budget + 1
    else:
        assert systems == ([stored] if stored else [])
        assert stops(path)["budget"] == budget


@pytest.mark.parametrize("start", ["prompt", "budget", "none"])
def test_a_scheduler_opened_before_the_seed_follows_the_start(tmp_path, start):
    """A refused retry opens the scheduler before an import's seeding
    admission; that admission seeds the header (and stores any start),
    and the scheduler takes the new header before the run instead of
    refusing ``incompatible`` (review rounds 5, 6)."""
    import asyncio

    import test_legacy_seed as legacy
    from test_product_configure import NONCE
    from test_sync_product_session import texts

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    wire = Wire()

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            with pytest.raises(sdk.DurableProductError):
                await product.authorize_retry(99, nonce=NONCE)
            assert product._scheduler is not None
            if start == "prompt":
                await product.configure(system_prompt="Followed preamble.")
            elif start == "budget":
                await product.configure(tool_budget=budget + 1)
            await product.submit("after")
            result = await product.resume()
            assert texts(result.completed)[-2:] == ["after", "done"]

    budget = stops(path)["budget"]
    asyncio.run(asyncio.wait_for(run(), 30))
    messages = wire.calls[0][1]["body"]["messages"]
    systems = [m["content"] for m in messages if m["role"] == "system"]
    assert (systems == ["Followed preamble."]) is (start == "prompt")
    assert stops(path)["budget"] == budget + (start == "budget")


# -- review round 6 ---------------------------------------------------------------


def test_a_model_change_takes_the_pending_start(tmp_path):
    """A model change on an import not yet seeded writes at once, with the
    pending start under its own fields; the seeding admission restores no
    earlier pending value."""
    import asyncio
    from dataclasses import replace

    import test_legacy_seed as legacy
    from test_product_configure import make_profile

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    other = replace(legacy.IMAGE_SPEC, model_id="gpt-other", display_name="Other")
    wire = Wire()
    budget = stops(path)["budget"]

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            await product.configure(system_prompt="Pending A.", tool_budget=budget + 1)
            await product.configure(
                profile=make_profile(tmp_path, wire, other),
                system_prompt="Model B.",
                tool_budget=budget + 2,
            )
            # Committed with the model change, nothing left pending.
            assert await _committed(product) == ("Model B.", budget + 2)
            assert product._config.seeding_start is None
            await product.submit("after")
            await product.resume()

    asyncio.run(asyncio.wait_for(run(), 30))
    body = wire.calls[0][1]["body"]
    systems = [m["content"] for m in body["messages"] if m["role"] == "system"]
    assert systems == ["Model B."] and body["model"] == "gpt-other"
    assert stops(path)["budget"] == budget + 2


def test_a_model_change_keeps_a_pending_prompt_it_does_not_name(tmp_path):
    """The pending fields a model change does not name are its start's."""
    import asyncio
    from dataclasses import replace

    import test_legacy_seed as legacy
    from test_product_configure import make_profile

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    other = replace(legacy.IMAGE_SPEC, model_id="gpt-other", display_name="Other")
    wire = Wire()

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            await product.configure(system_prompt="Pending A.")
            await product.configure(profile=make_profile(tmp_path, wire, other))
            assert (await _committed(product))[0] == "Pending A."
            assert product._config.seeding_start is None
            await product.submit("after")
            await product.resume()

    asyncio.run(asyncio.wait_for(run(), 30))
    body = wire.calls[0][1]["body"]
    systems = [m["content"] for m in body["messages"] if m["role"] == "system"]
    assert systems == ["Pending A."] and body["model"] == "gpt-other"


async def _committed(product):
    """The committed system prompt and tool budget of an open product."""
    from pipy_harness.native.durable.start_configuration import stored_start

    return await product._read(
        lambda: stored_start(product._session._owner.storage, product._header())
    )


# -- review round 7 ---------------------------------------------------------------


def test_a_refused_model_change_keeps_the_pending_start(tmp_path, monkeypatch):
    """A model change on an import not yet seeded that refuses before its
    commit publishes leaves the pending start for the seeding admission."""
    import asyncio
    from dataclasses import replace

    import test_legacy_seed as legacy
    from test_product_configure import make_profile

    from pipy_harness import durable_product_configuration
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    other = replace(legacy.IMAGE_SPEC, model_id="gpt-other", display_name="Other")
    wire = Wire()
    budget = stops(path)["budget"]

    def refused(*_args, **_kwargs):
        raise sdk.DurableProductError("incompatible")

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            before = await _committed(product)
            await product.configure(system_prompt="Pending A.", tool_budget=budget + 1)
            with monkeypatch.context() as patch:
                patch.setattr(durable_product_configuration, "bound_template", refused)
                with pytest.raises(sdk.DurableProductError, match="incompatible"):
                    await product.configure(profile=make_profile(tmp_path, wire, other))
            assert await _committed(product) == before
            await product.submit("after")
            await product.resume()

    asyncio.run(asyncio.wait_for(run(), 30))
    body = wire.calls[0][1]["body"]
    systems = [m["content"] for m in body["messages"] if m["role"] == "system"]
    assert systems == ["Pending A."] and body["model"] != "gpt-other"
    assert stops(path)["budget"] == budget + 1


# -- review round 8 ---------------------------------------------------------------


def test_a_published_model_change_leaves_no_stale_pending_start(tmp_path):
    """The model change takes the pending start in its own commit, so a
    settings-only change that runs right after that commit finds nothing
    pending, and the seeding admission keeps the model change's start."""
    import asyncio
    from dataclasses import replace

    import test_legacy_seed as legacy
    from test_product_configure import make_profile

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    other = replace(legacy.IMAGE_SPEC, model_id="gpt-other", display_name="Other")
    wire = Wire()
    budget = stops(path)["budget"]

    async def run():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            real = product._paused_commit

            async def then_settings(change):
                result = await real(change)
                if getattr(change, "__name__", "") == "rebind":
                    # A queued settings-only change, before the caller
                    # resumes.
                    await product._config._store_settings(
                        {"follow_up_mode": "all"}, None
                    )
                return result

            product._paused_commit = then_settings  # type: ignore[method-assign]
            await product.configure(system_prompt="Pending A.", tool_budget=budget + 1)
            await product.configure(
                profile=make_profile(tmp_path, wire, other),
                system_prompt="Model B.",
                tool_budget=budget + 2,
            )
            assert product._config.seeding_start is None
            await product.submit("after")
            await product.resume()
            assert await _committed(product) == ("Model B.", budget + 2)

    asyncio.run(asyncio.wait_for(run(), 30))
    body = wire.calls[0][1]["body"]
    systems = [m["content"] for m in body["messages"] if m["role"] == "system"]
    assert systems == ["Model B."] and body["model"] == "gpt-other"


def test_a_migrated_store_takes_another_catalog_with_its_seed(
    tmp_path, workspace, monkeypatch, wire
):
    """DE44p: a migrated store staged without tools continued with the
    built-ins takes them in its seeding admission's commit (an imported
    store's first write is its seed); it reverses as before."""
    from test_legacy_seed import migrate

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.session_migration import reverse_migration
    from pipy_harness.native.session_tree import MessageEntry, NativeSessionTree

    monkeypatch.setenv(ENV, "1")
    tree = NativeSessionTree.create(workspace)
    tree.append_message(AgentUserMessage(ProductContent("legacy question")))
    tree.append_message(AgentAssistantMessage(ProductContent("legacy answer")))
    tree.close_writer()
    assert tree.path is not None
    (tmp_path / "stores").mkdir(mode=0o700)
    store = migrate(tmp_path, tree.path, workspace)
    assert header(store, workspace)["tools"]["tools"] == {}
    code, streams = run(
        monkeypatch, workspace, "-p", "--session", str(tree.path), "-ne", "after"
    )
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    offered = sorted(t["function"]["name"] for t in wire.calls[0][1]["body"]["tools"])
    assert offered == ["bash", "edit", "find", "grep", "ls", "read", "write"]
    value = header(store, workspace)
    assert sorted(value["tools"]["tools"]) == offered and "bindings" not in value
    reverse_migration(tree.path, store, workspace=workspace)
    reopened = NativeSessionTree.open(tree.path, persist=False)
    texts = [
        cast(Any, e.message).content.value
        for e in reopened.get_branch()
        if isinstance(e, MessageEntry)
    ]
    assert texts == ["legacy question", "legacy answer", "after", "done"]
