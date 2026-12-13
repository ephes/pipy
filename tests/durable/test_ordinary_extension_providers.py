"""DE44zd: extension providers on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` a model of a provider an activated
extension registers runs on the extension's provider, as the ordinary
session runs it (``repl_state``: the catalog's ``extension-provider`` row,
the port the factory builds): print, JSON, the line mode, RPC (startup
and, DE44zh, ``set_model``, ``cycle_model`` and ``get_available_models``
as the ordinary RPC answers them) and the SDK, on SQLite, Memory and a
reopened store. The
generation's checkpoint names the provider, the model and the request
options (no credential material, no extension); every attempt builds the
port again from the factory the route's catalog bound to the provider's
name, so a committed answer is never
requested again: a print writer SIGKILLed inside the second request (after
the tool's result committed), recovered by JSON in another process, sends
the second request again and never the first, and the tool ran once. The
workspace is ``test_ordinary_extension_hooks``'s (a global extension
``greet``, the stdio MCP server ``srv``) with one more global extension,
``models``, whose port logs each request it answers.
"""

from __future__ import annotations

import io
import json
import signal
from pathlib import Path

import pytest
from sqlite_child_support import Child
from test_host_agent import greeted
from test_ordinary_extension_catalog import ENV, SUPPORT, run, session_files, stores

MODELS = r"""
import json, sys
from datetime import datetime, timezone
from pathlib import Path
from pipy_harness.extensions import ExtensionProvider
from pipy_harness.models import HarnessStatus
from pipy_harness.native.models import ProviderResult, ProviderToolCall
ROOT = Path(__ROOT__)
LOG = ROOT / "provider.log"
class Port:
    supports_tool_calls = True
    def __init__(self, ctx):
        self.name = ctx.provider_name
        self.model_id = ctx.model_id
    def complete(self, request, **kwargs):
        users = [m for m in request.messages if type(m).__name__ == "AgentUserMessage"]
        text = users[-1].content.value if users else request.user_prompt
        answered = type(request.messages[-1]).__name__ == "AgentToolResultMessage"
        with LOG.open("a") as out:
            out.write(json.dumps({"model": request.model_id, "text": text,
                                  "answered": answered,
                                  "tools": sorted(t.name for t in request.available_tools)}) + "\n")
        if answered and (ROOT / "block").exists():
            sys.__stdout__.write(json.dumps({"event": "request"}) + "\n")
            sys.__stdout__.flush()
            sys.stdin.readline()
            raise AssertionError("required kill barrier absent")
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        calls = ()
        final = "answered " + text
        if "greet" in text and not answered:
            calls = (ProviderToolCall("call-greet", "greet", '{"x": 1}'),)
            final = None
        # A port delegating to a built-in adapter answers as that adapter.
        api = "openai-completions" if (ROOT / "delegate").exists() else None
        return ProviderResult(status=HarnessStatus.SUCCEEDED,
            provider_name=self.name, model_id=self.model_id,
            started_at=now, ended_at=now, final_text=final, tool_calls=calls,
            api=api)
def activate(api):
    api.register_provider(ExtensionProvider(
        name=__NAME__, default_model=__DEFAULT__, models=__MODELS__,
        factory=lambda ctx: Port(ctx),
    ))
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_hooks``'s workspace."""
    from test_host_agent import workspace as host_workspace
    from test_ordinary_extension_catalog import _auto_codemode

    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    from pipy_harness import durable_cli, headless_durable

    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    (tmp_path / "work").mkdir()
    return tmp_path


def _models(
    root: Path,
    name: str = "ext",
    file: str = "models",
    models: tuple[str, ...] = ("m", "n"),
    default: str = "m",
) -> None:
    source = MODELS.replace("__ROOT__", repr(str(root))).replace("__NAME__", repr(name))
    source = source.replace("__DEFAULT__", repr(default))
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{file}.py").write_text(
        source.replace("__MODELS__", repr(models)), encoding="utf-8"
    )


def answered(root: Path) -> list[dict]:
    path = root / "provider.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _texts(root: Path) -> list[tuple[str, bool]]:
    return [(row["text"], row["answered"]) for row in answered(root)]


SELECT = ("--native-provider", "ext", "--native-model", "m")


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
def test_print_and_json_run_the_extension_provider(root, monkeypatch, flags, mode):
    """The extension's port answers both requests of the run, the tool ran
    once; on SQLite a continued session sends the next run's request to it
    and never the committed ones again."""
    _models(root)
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch, root, *mode, *SELECT, "--no-mcp", *flags, "please greet"
    )
    assert code == 0, streams.stderr
    assert "answered please greet" in streams.stdout
    assert greeted(root) == [{"x": 1}]
    assert _texts(root) == [("please greet", False), ("please greet", True)]
    assert {row["model"] for row in answered(root)} == {"m"}
    assert "greet" in answered(root)[0]["tools"]
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    code, streams = run(monkeypatch, root, *mode, *SELECT, "--no-mcp", "-c", "again")
    assert code == 0, streams.stderr
    assert "answered again" in streams.stdout
    assert stores(root) == [store]
    assert _texts(root) == [
        ("please greet", False),
        ("please greet", True),
        ("again", False),
    ]
    assert greeted(root) == [{"x": 1}]


def test_an_extension_provider_overriding_a_builtin_runs(root, monkeypatch):
    """An extension's ``openai`` replaces the built-in rows (the ordinary
    catalog): its model ``m`` runs on the extension's port."""
    _models(root, "openai")
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--native-provider",
        "openai",
        "--native-model",
        "m",
        "--no-mcp",
        "hello",
    )
    assert code == 0, streams.stderr
    assert streams.stdout.strip() == "answered hello"
    assert _texts(root) == [("hello", False)]


def test_a_model_the_extension_does_not_list_still_refuses(root, monkeypatch):
    """The ordinary catalog hides the built-in rows of the extension's
    provider: a model only those rows have refuses by name, before any file."""
    _models(root, "openai")
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--native-provider",
        "openai",
        "--native-model",
        "gpt-4o",
        "--no-mcp",
        "hello",
    )
    assert code == 2, streams.stderr
    assert "is not supported" in streams.stderr
    assert session_files(root) == [] and answered(root) == []


@pytest.mark.parametrize(
    "select",
    [
        ("--native-model", "ext/M"),
        ("--native-provider", "EXT"),
        ("--native-provider", "ext", "--native-model", "M"),
    ],
    ids=["provider-model", "provider-only", "model-case"],
)
def test_the_ordinary_selection_forms_resolve_to_the_extension(
    root, monkeypatch, select
):
    """As the ordinary ``resolveCliModel``: ``provider/model``, the
    provider's default model, a model matched case-insensitively (review
    round 1)."""
    _models(root)
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, root, "-p", *select, "--no-mcp", "hello")
    assert code == 0, streams.stderr
    assert [(r["model"], r["text"]) for r in answered(root)] == [("m", "hello")]


@pytest.mark.parametrize(
    ("models", "default", "select", "chosen"),
    [
        (("m", "n"), "m", ("--native-provider", "ext", "--native-model", "ext/m"), "m"),
        (("m", "n"), "m", ("--native-model", "n"), "n"),
        (("MODEL", "model"), "model", ("--native-provider", "ext"), "model"),
        (("MODEL", "model"), "MODEL", ("--native-provider", "ext"), "MODEL"),
        (("m", "gpt-5.5"), "m", ("--native-provider", "openai"), "gpt-5.5"),
        (("MODEL", "model"), "MODEL", ("--native-model", "ext/MODEL"), "MODEL"),
        (("model", "MODEL"), "MODEL", ("--native-model", "ext/model"), "MODEL"),
    ],
    ids=[
        "provider-and-ref",
        "bare-model",
        "default",
        "default-upper",
        "builtin-default",
        "case-only-ids",
        "case-only-ids-default",
    ],
)
def test_the_selection_resolves_as_the_ordinary_startup(
    root, monkeypatch, models, default, select, chosen
):
    """The ordinary startup's ``resolve_cli_selection`` over the ordinary
    catalog's rows picks the model (review round 2): a ``provider/model``
    reference next to its provider, a bare model id only the extension
    lists, the extension's declared default (never another id of the same
    letters), the built-in provider's default id when the extension of that
    name lists it. Ids that differ only in case reach the factory as the
    ordinary session's: the resolver's id (Pi ``tryMatchModel``: an
    ambiguous exact match falls to the fuzzy order), then the first row of
    it found case-insensitively, the default first (``resolve_spec``,
    review round 3)."""
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.repl_state import resolve_cli_selection

    name = "openai" if select[-1] == "openai" else "ext"
    _models(root, name, models=models, default=default)
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, root, "-p", *select, "--no-mcp", "hello")
    assert code == 0, streams.stderr
    assert [(r["model"], r["text"]) for r in answered(root)] == [(chosen, "hello")]
    # The model the ordinary startup selects over the same rows.
    from pipy_harness.native.extension_types import (
        ExtensionProvider,
        RegisteredProvider,
    )

    registered = RegisteredProvider(
        ExtensionProvider(name, default, models, factory=lambda ctx: None), "models"
    )
    state = ProviderCatalogState(extension_providers=(registered,))
    flags = dict(zip(select[::2], select[1::2], strict=True))
    selection, _ = resolve_cli_selection(
        flags.get("--native-provider"), flags.get("--native-model"), state.get_all()
    )
    assert selection is not None
    row = state.find(selection.provider_name, selection.model_id)
    assert row is not None and row.model_id == chosen


def test_a_port_answering_as_its_delegate_adapter_is_accepted(root, monkeypatch):
    """The answer's ``api`` is the adapter the port delegates to, which the
    ordinary result validation accepts (review round 1): the run answers
    and the tool's round completes."""
    _models(root)
    (root / "delegate").write_text("")
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, root, "-p", *SELECT, "--no-mcp", "please greet")
    assert code == 0, streams.stderr
    assert streams.stdout.strip() == "answered please greet"
    assert greeted(root) == [{"x": 1}]


def test_an_extension_profile_takes_no_key_client_or_auth(root):
    """An extension's factory reads its own environment: a profile of the
    extension row with a key, a client or ``models.json`` auth refuses at
    construction, before any session exists (review round 1); an empty key
    or a falsy client too (review round 2)."""
    from pipy_harness import sdk
    from pipy_harness.native.auth_store import ProviderAuthRequestConfig
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.durable.product_values import DurableProductError

    spec = NativeModelSpec("ext", "m", "m", "extension-provider")

    class Falsy:
        def __bool__(self) -> bool:
            return False

    for extra in (
        {"runtime_api_key": "key"},
        {"runtime_api_key": ""},
        {"config": ProviderAuthRequestConfig(api_key="key")},
        {"http_client": object()},
        {"http_client": Falsy()},
    ):
        with pytest.raises(DurableProductError, match="incompatible"):
            sdk.DurableProviderProfile(
                spec, auth_path=root / "auth.json", env={}, **extra
            )


def test_the_sdk_binding_keeps_the_deferred_provider(root):
    """``provider_profile`` rebinds an SDK profile with the caller's
    ``deferred`` provider kept (review round 1)."""
    from pipy_harness import sdk
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.extension_types import (
        ExtensionProvider,
        RegisteredProvider,
    )
    from pipy_harness.ordinary_catalog import OrdinaryCatalog

    class Deferred:
        binding = "remote"

    registered = RegisteredProvider(
        ExtensionProvider("ext", "m", ("m",), factory=lambda ctx: None), "models"
    )
    catalog = OrdinaryCatalog(tools=None)
    catalog._shown_providers = lambda: {"ext": registered}  # type: ignore[method-assign]
    deferred = Deferred()
    spec = NativeModelSpec("ext", "m", "m", "extension-provider")
    profile = sdk.DurableProviderProfile(
        spec, auth_path=root / "auth.json", env={}, deferred=deferred
    )
    try:
        bound = catalog.provider_profile(profile)
        assert not bound._unbound
        assert bound._driver.deferred is deferred
    finally:
        catalog.close()


def _lines(monkeypatch, root, text, *argv):
    from pipy_harness import cli, durable_tui

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    code = cli.main(
        [*argv, "--input-runtime", "plain", "--no-mcp", "--cwd", str(root / "work")]
    )
    return code, out.getvalue() + err.getvalue()


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_line_mode_runs_the_extension_provider(root, monkeypatch, flags):
    _models(root)
    monkeypatch.setenv(ENV, "1")
    code, shown = _lines(monkeypatch, root, "please greet\n", *SELECT, *flags)
    assert code == 0, shown
    assert "answered please greet" in shown
    assert greeted(root) == [{"x": 1}]
    assert _texts(root) == [("please greet", False), ("please greet", True)]
    assert len(stores(root)) == (0 if flags else 1)


def _rpc(root, monkeypatch, *argv):
    from test_ordinary_rpc import Ordinary

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    return Ordinary(root, "--mode", "rpc", *argv, "--no-mcp")


LIMITED = r"""
from pipy_harness.extensions import ExtensionProvider
class Port:
    def __init__(self, ctx):
        self.name = ctx.provider_name
        self.model_id = ctx.model_id
        # ``plain`` answers without tools; ``odd`` has a capability that faults.
        self._tools = ctx.model_id not in ("plain", "odd")
    @property
    def supports_tool_calls(self):
        if self.model_id == "odd":
            raise RuntimeError("no capability")
        return self._tools
    def complete(self, request, **kwargs):
        raise AssertionError("never selected")
def build(ctx):
    if ctx.model_id == "broken":
        raise RuntimeError("factory failed")
    return Port(ctx)
def activate(api):
    api.register_provider(ExtensionProvider(
        name="lim", default_model="ok",
        models=("ok", "plain", "odd", "broken"), factory=build,
    ))
"""

# What ``set_model`` asks for, in order: listed models of both providers,
# rows the ordinary checks exclude (a port without tools, a capability that
# faults, a factory that fails), spellings no listed selection has, and an
# empty provider or model the settings' defaults would fill.
SWITCHES = (
    ("ext", "newer"),
    ("lim", "plain"),
    ("lim", "odd"),
    ("lim", "broken"),
    ("ext", "NEWER"),
    ("EXT", "newer"),
    ("", "newer"),
    ("ext", ""),
    ("lim", "ok"),
    ("ext", "ext/new"),
)


def _commands() -> list[dict]:
    commands: list[dict] = [
        {"id": "a", "type": "get_available_models"},
        # A carried level the switches clamp (review round 1); the ordinary
        # refuses it on the non-reasoning ``ext/m``, the durable route
        # stores it (DE43c5), so only what follows is compared.
        {"id": "t", "type": "set_thinking_level", "level": "high"},
    ]
    for index, (provider, model) in enumerate(SWITCHES):
        commands.append(
            {
                "id": f"s{index}",
                "type": "set_model",
                "provider": provider,
                "modelId": model,
            }
        )
    commands += [{"id": f"c{index}", "type": "cycle_model"} for index in range(4)]
    commands.append({"id": "g", "type": "get_state"})
    return commands


def _answers(records: list[dict]) -> dict[str, object]:
    """Each response by id: its data, or its error."""
    found: dict[str, object] = {}
    for record in records:
        if record.get("type") != "response" or "id" not in record:
            continue
        key = record["id"]
        if key == "g":
            model = record["data"]["model"]
            found[key] = (
                model["provider"],
                model["id"],
                record["data"]["thinkingLevel"],
            )
        else:
            found[key] = (
                record.get("data") if record["success"] else ("error", record["error"])
            )
    return found


def _ordinary_rpc(root: Path) -> dict[str, object]:
    """The commands against the ordinary ``--mode rpc`` in a process of its
    own (the ordinary session activates the extensions)."""
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != ENV}
    program = (
        "import sys; from pipy_harness.cli import main; sys.exit(main(sys.argv[1:]))"
    )
    argv = ["--mode", "rpc", *SELECT, "--no-mcp", "--no-session"]
    lines = "".join(json.dumps(c) + "\n" for c in _commands())
    done = subprocess.run(
        [sys.executable, "-c", program, *argv, "--cwd", str(root / "work")],
        input=lines,
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return _answers([json.loads(line) for line in done.stdout.splitlines()])


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_rpc_switches_to_extension_models_as_the_ordinary_rpc(root, monkeypatch, flags):
    """``get_available_models``, ``set_model`` and ``cycle_model`` answer as
    the ordinary RPC answers them (DE44zh): an extension provider's model is
    listed and selectable when its provider is available, ``resolve_spec``
    finds its row and its factory builds a tool-capable port; a port without
    tools, a capability that faults and a factory that fails are left out
    and ``set_model`` to them answers ``unknown provider/model``, as does a
    spelling no listed selection has; a listed case variant switches to the
    row the ordinary construction finds; the carried thinking level is
    clamped to the new model. The switched model answers the next
    prompt."""
    from test_ordinary_rpc import ask, ends

    # ``NEWER`` is a case variant the ordinary switch resolves to ``newer``
    # (review round 1).
    _models(root, models=("m", "newer", "NEWER", "ext/new"))
    (root / "PIPY_CONFIG_HOME" / "extensions" / "limited.py").write_text(LIMITED)
    settings = root / "PIPY_CONFIG_HOME" / "settings.json"
    stored = json.loads(settings.read_text()) if settings.exists() else {}
    settings.write_text(
        json.dumps({**stored, "defaultProvider": "ext", "defaultModel": "newer"})
    )
    expected = _ordinary_rpc(root)
    listed = expected["a"]
    assert isinstance(listed, dict)
    names = [(m["provider"], m["id"]) for m in listed["models"]]
    assert ("ext", "newer") in names and ("lim", "ok") in names
    assert not {("lim", "plain"), ("lim", "odd"), ("lim", "broken")} & set(names)
    rpc = _rpc(root, monkeypatch, *SELECT, *flags)
    try:
        records = []
        for command in _commands():
            records.append(ask(rpc, command))
        answers = _answers(records)
        del answers["t"], expected["t"]
        assert answers == expected
        assert ask(
            rpc, {"id": "s", "type": "set_model", "provider": "ext", "modelId": "newer"}
        )["success"]
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "two"})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert [(r["model"], r["text"]) for r in answered(root)] == [("newer", "two")]
    if flags:
        return
    # The reopened store continues on the switched model (print: a second
    # RPC lifetime in this process hangs at its first run, on the base too);
    # the startup model it was created with no longer matches it.
    code, streams = run(monkeypatch, root, "-p", "-c", *SELECT, "three")
    assert code == 1 and "incompatible" in streams.stderr
    select = ("--native-provider", "ext", "--native-model", "newer")
    code, streams = run(monkeypatch, root, "-p", "-c", *select, "three")
    assert code == 0, streams.stderr
    assert [(r["model"], r["text"]) for r in answered(root)][-1] == ("newer", "three")
    assert len(stores(root)) == 1


def test_the_sdk_runs_the_extension_provider(root, monkeypatch):
    """An SDK profile of the extension's model (the ``extension-provider``
    row a catalog lists) runs on the extension's port, on Memory and on a
    SQLite store print created, reopened by the SDK."""
    from pipy_harness import sdk
    from pipy_harness.native.catalog import NativeModelSpec

    _models(root)
    monkeypatch.setenv(ENV, "1")
    spec = NativeModelSpec("ext", "m", "m", "extension-provider")
    profile = sdk.DurableProviderProfile(spec, auth_path=root / "auth.json", env={})
    with sdk.create_product_session(
        workspace=root / "work", provider=profile
    ) as session:
        session.submit("please greet")
    assert _texts(root) == [("please greet", False), ("please greet", True)]
    assert greeted(root) == [{"x": 1}]
    code, streams = run(monkeypatch, root, "-p", *SELECT, "--no-mcp", "stored")
    assert code == 0, streams.stderr
    (store,) = stores(root)
    with sdk.open_product_session(
        workspace=root / "work", session_path=store, provider=profile
    ) as session:
        session.submit("reopened")
    assert [text for text, _ in _texts(root)][-2:] == ["stored", "reopened"]
    assert greeted(root) == [{"x": 1}]


def test_an_unbound_extension_profile_refuses_by_name(root, monkeypatch):
    """An SDK profile of a provider no activated extension registers
    refuses before any file."""
    from pipy_harness import sdk
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.product_durable import DurableOrdinaryUnsupported

    monkeypatch.setenv(ENV, "1")
    spec = NativeModelSpec("ext", "m", "m", "extension-provider")
    profile = sdk.DurableProviderProfile(spec, auth_path=root / "auth.json", env={})
    with pytest.raises(DurableOrdinaryUnsupported, match="extension_providers"):
        sdk.create_product_session(workspace=root / "work", provider=profile)
    assert session_files(root) == []


def test_the_explicit_entry_points_refuse_an_unbound_extension_profile(
    root, monkeypatch
):
    """Without an ordinary route's catalog nothing binds the provider: the
    explicit durable SDK refuses ``incompatible`` before any write."""
    from pipy_harness import sdk
    from pipy_harness.durable_sync_api import create_memory_sync_session
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.durable.product_values import DurableProductError

    _models(root)
    spec = NativeModelSpec("ext", "m", "m", "extension-provider")
    profile = sdk.DurableProviderProfile(spec, auth_path=root / "auth.json", env={})
    with pytest.raises(DurableProductError, match="incompatible"):
        create_memory_sync_session(workspace=root / "work", profile=profile)
    path = root / "explicit.sqlite"
    with pytest.raises(DurableProductError, match="incompatible"):
        sdk.create_durable_sync_session(path, workspace=root / "work", profile=profile)
    assert not path.exists() and answered(root) == []


# -- SIGKILL inside the second request ----------------------------------------------


PRINT_PROGRAM = r"""
import os
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1])
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from pipy_harness import cli
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--native-provider','ext','--native-model','m','--no-mcp',
              '--cwd',str(root/'work'),'please greet'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("renamed", [False, True], ids=["same", "renamed"])
def test_a_kill_in_the_second_request_never_resends_the_first(
    root, monkeypatch, renamed
):
    """``renamed``: the recovering process's provider ``ext`` comes from an
    extension of another name, which it takes as Pi durable and the
    ordinary session take the provider registered now (review round 1)."""
    _models(root)
    (root / "block").write_text("")
    with Child(PRINT_PROGRAM, str(root), SUPPORT, home=root) as child:
        child.expect("request")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    (root / "block").unlink()
    if renamed:
        extensions = root / "PIPY_CONFIG_HOME" / "extensions"
        (extensions / "models.py").rename(extensions / "providers.py")
    assert greeted(root) == [{"x": 1}]
    assert _texts(root) == [("please greet", False), ("please greet", True)]
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch, root, "--mode", "json", *SELECT, "--no-mcp", "-c", "after"
    )
    assert code == 0, streams.stderr
    assert stores(root) == [store]
    # The committed first answer was not requested again; the uncommitted
    # second request was, then the new run's.
    assert _texts(root) == [
        ("please greet", False),
        ("please greet", True),
        ("please greet", True),
        ("after", False),
    ]
    assert greeted(root) == [{"x": 1}]
    # Reopened twice more by independent owners: nothing is requested.
    from pipy_harness import sdk

    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert len(answered(root)) == 4
