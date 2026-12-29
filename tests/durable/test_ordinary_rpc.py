"""DE44e: ordinary ``--mode rpc`` under the durable session policy.

``pipy --mode rpc`` reads ``PIPY_DURABLE_DEFAULT`` once and asks the DE44a
selector before any host is built. A selection of a SQLite store (new under
``1``, or an existing durable identity under either value) or of Memory
(``--no-session`` under ``1``) is served by the DE43 durable RPC server; a
JSONL tree or no session keeps the ordinary server. What the durable route
cannot bind yet is refused by name before any store write. SQLite cuts run
in a child that SIGKILLs itself at the exact commit boundary and blocks.
"""

from __future__ import annotations

import io
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from generation_support import Wire
from test_busy_inputs import arm_cut
from test_durable_rpc import Client, TextWire, profile

from pipy_harness import (
    cli,
    durable_cli,
    ordinary_selection,
    ordinary_startup,
    rpc_durable,
)
from pipy_harness.durable_rpc import DurableRpcServer
from pipy_harness.native.durable import sqlite
from pipy_harness.native.session_discovery import create_session_store
from pipy_harness.native.session_policy import DurableDefaultInvalid
from pipy_harness.native.session_selection import SessionSelectionRefused
from pipy_harness.native.session_tree import (
    NativeSessionTree,
    default_native_session_dir,
    native_sessions_root,
)
from pipy_harness.ordinary_start import DurableOrdinaryUnsupported

ENV = "PIPY_DURABLE_DEFAULT"
SUPPORT = str(Path(__file__).parent)
BASE = (
    "--mode",
    "rpc",
    "--native-provider",
    "openai",
    "--native-model",
    "gpt-test",
    "--no-tools",
)
# DE44i: the ordinary default, the built-in tools.
TOOLS = BASE[:-1]
HEADLESS_PROFILE = ordinary_startup.startup_profile


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name, value in isolation(tmp_path).items():
        monkeypatch.setenv(name, value)
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    # ``use_wire`` replaces the profile builders; restore them after each test.
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", ordinary_startup.startup_profile
    )


def isolation(root: Path) -> dict[str, str]:
    values = {
        name: str(root / name)
        for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME")
    }
    values["PIPY_NATIVE_WRITER_LOCK_DIR"] = str(root / "locks")
    values["PIPY_NATIVE_SESSIONS_ROOT"] = str(root / "state")
    return values


def isolate(root: Path) -> None:
    """The fixture's isolation in a child process (which ends with the test)."""
    os.environ.update(isolation(root))


def work(root: Path) -> Path:
    path = root / "work"
    path.mkdir(exist_ok=True)
    return path.resolve()


def bucket(root: Path) -> Path:
    return default_native_session_dir(work(root), sessions_root=native_sessions_root())


def stores(root: Path) -> list[Path]:
    return sorted((root / "state").rglob("*.sqlite"))


def state_files(root: Path) -> list[str]:
    """Session files that hold state (a passive header read may leave
    SQLite's shared-memory index and an empty log, which hold none)."""
    return sorted(
        p.relative_to(root).as_posix()
        for p in (root / "state").rglob("*")
        if p.is_file()
        and not p.name.endswith("-shm")
        and (p.stat().st_size or not p.name.endswith("-wal"))
    )


def ends(count: int):
    """A predicate true at the ``count``-th final ``agent_end``."""
    seen = []

    def done(record) -> bool:
        if record.get("type") == "agent_end" and not record["willRetry"]:
            seen.append(record)
        return len(seen) == count

    return done


def parse(root: Path, *argv: str):
    """The ordinary command line as ``cli._main`` parses it."""
    raw = cli._bind_tool_modifier_values(
        cli.route_argv([*argv, "--cwd", str(work(root))], cli.KNOWN_SUBCOMMANDS)
    )
    args, unknown = cli.build_parser().parse_known_args(raw)
    args.extension_flag_tokens = tuple(unknown)
    return args


def use_wire(wire, root: Path) -> list:
    """Every profile the route builds is the fixture profile on ``wire``."""
    built = []

    def build(command, settings=None):
        built.append(command)
        return profile(root, wire)

    def ordinary(args, workspace, settings):
        # DE44m: the start resolves its profile as the print route does.
        built.append(
            SimpleNamespace(
                provider=args.native_provider,
                model=args.native_model,
                thinking=args.thinking,
            )
        )
        return profile(root, wire)

    durable_cli.build_profile = build
    ordinary_startup.startup_profile = ordinary
    return built


class Ordinary(Client):
    """One ordinary ``--mode rpc`` lifetime routed by ``run_if_durable`` over
    real OS pipes (the reading helpers are the durable RPC client's)."""

    def __init__(self, root: Path, *argv: str) -> None:
        self._args = parse(root, *(BASE if not argv else argv))
        stdin_r, stdin_w = os.pipe()
        stdout_r, stdout_w = os.pipe()
        self._stdin = os.fdopen(stdin_w, "w")
        self._stdout = os.fdopen(stdout_r, "rb")
        self._server_in = os.fdopen(stdin_r, "r")
        self._server_out = os.fdopen(stdout_w, "wb")
        self.errors = root / "rpc-errors.txt"
        self._error = self.errors.open("a")
        self.records: queue.Queue = queue.Queue()
        self.seen: list = []
        self.code: int | None = None
        self.routed: bool | None = None
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._reader.start()
        self._thread.start()

    def _run(self) -> None:
        try:
            code = rpc_durable.run_if_durable(
                self._args,
                None,
                stdin=self._server_in,
                stdout_buffer=self._server_out,
                error_stream=self._error,
            )
            self.routed = code is not None
            self.code = code
        finally:
            self._server_out.close()


def ask(rpc: Ordinary, command: dict) -> dict:
    rpc.send(command)
    return rpc.response(command["id"])


def roles_and_texts(messages: list[dict]) -> list[tuple[str, object]]:
    def text(message):
        content = message.get("content")
        if isinstance(content, list):
            return "".join(p.get("text", "") for p in content if p["type"] == "text")
        return content if content is not None else message.get("command")

    return [(m["role"], text(m)) for m in messages]


def legacy_tree(root: Path, sid: str) -> Path:
    tree = NativeSessionTree.create(
        work(root), session_dir=bucket(root), session_id=sid
    )
    tree.append_session_info(f"name {sid}")
    tree.close_writer()
    assert tree.path is not None
    return tree.path


# -- policy and selection -----------------------------------------------------


def test_invalid_switch_refuses_the_ordinary_rpc_before_any_file(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv(ENV, "yes")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = cli.main([*BASE, "--cwd", str(work(tmp_path))])
    assert code == 2
    assert "PIPY_DURABLE_DEFAULT must be 0 or 1" in capsys.readouterr().err
    assert state_files(tmp_path) == []
    with pytest.raises(DurableDefaultInvalid):
        ordinary_selection.select_durable_rpc(parse(tmp_path, *BASE), None)


@pytest.mark.parametrize(
    "flags", [(), ("--no-session",), ("-c",), ("-r",), ("--session-id", "abc")]
)
def test_legacy_policy_keeps_the_ordinary_server(tmp_path, monkeypatch, flags):
    # DE44h: only 0 keeps it; the variable absent is durable.
    monkeypatch.setenv(ENV, "0")
    assert (
        ordinary_selection.select_durable_rpc(parse(tmp_path, *BASE, *flags), None)
        is None
    )
    assert state_files(tmp_path) == []


def test_a_legacy_latest_under_the_durable_policy_needs_a_choice(tmp_path, monkeypatch):
    legacy_tree(tmp_path, "legacy-one")
    monkeypatch.setenv(ENV, "1")
    with pytest.raises(SessionSelectionRefused) as refused:
        ordinary_selection.select_durable_rpc(parse(tmp_path, *BASE, "-c"), None)
    assert refused.value.reason == "legacy_choice_required"
    # A deliberate selection of the tree keeps the ordinary server.
    args = parse(tmp_path, *BASE, "--session", "legacy-one")
    assert ordinary_selection.select_durable_rpc(args, None) is None


def test_the_cli_routes_a_durable_selection_to_the_durable_server(
    tmp_path, monkeypatch, capsys
):
    """``cli.main`` hands a durable selection to ``run_if_durable`` before any
    host construction; the ordinary server never starts."""
    monkeypatch.setenv(ENV, "1")
    wire = TextWire()
    use_wire(wire, tmp_path)
    lines = json.dumps({"id": "p", "type": "prompt", "message": "ROOT"}) + "\n"
    monkeypatch.setattr(sys, "stdin", io.StringIO(lines))
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out, write_through=True))
    started = []
    monkeypatch.setattr(
        "pipy_harness.native.automation.rpc.run_rpc_mode",
        lambda **kw: started.append(kw) or 0,
    )
    assert cli.main([*BASE, "--no-session", "--cwd", str(work(tmp_path))]) == 0
    records = [json.loads(x) for x in out.getvalue().decode().splitlines()]
    assert records[0]["command"] == "prompt" and records[0]["success"]
    assert [r["type"] for r in records].count("agent_end") == 1
    assert started == [] and len(wire.calls) == 1
    assert state_files(tmp_path) == []


# -- Memory and SQLite lifetimes ----------------------------------------------


def test_no_session_under_the_durable_policy_runs_on_memory(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    wire = TextWire()
    built = use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--no-session", "--thinking", "low")
    try:
        response = ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT words"})
        assert response["data"] == {"disposition": "started"}
        events = rpc.until(lambda r: r.get("type") == "agent_end")
        assert all("durableKey" in r for r in events)
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["sessionFile"] is None and state["messageCount"] == 2
        stats = ask(rpc, {"id": "t", "type": "get_session_stats"})["data"]
        assert stats["sessionFile"] is None
    finally:
        assert rpc.close() == 0
    assert rpc.routed is True
    assert [(c.provider, c.model, c.thinking) for c in built] == [
        ("openai", "gpt-test", "low")
    ]
    assert len(wire.calls) == 1 and state_files(tmp_path) == []
    # The request carries the ordinary system prompt (the DE44c composition).
    assert wire.calls[0][1]["body"]["messages"][0]["role"] == "system"


@pytest.mark.parametrize(
    "reopen", ["-c", "-r", "--session-id", "--session", "--session-path"]
)
def test_a_new_store_reopens_durably_under_the_legacy_policy(
    tmp_path, monkeypatch, reopen
):
    monkeypatch.setenv(ENV, "1")
    wire = TextWire()
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        first = rpc.until(lambda r: r.get("type") == "agent_end")
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
    finally:
        assert rpc.close() == 0
    (store,) = stores(tmp_path)
    assert store.parent == bucket(tmp_path)
    sid = store.stem.split("_", 1)[1]
    assert state["sessionFile"] == str(store) and state["sessionId"] == sid

    monkeypatch.setenv(ENV, "0")
    flags = {
        "-c": ("-c",),
        "-r": ("-r",),
        "--session-id": ("--session-id", sid),
        "--session": ("--session", sid[:8]),
        "--session-path": ("--session", str(store)),
    }[reopen]
    again = Ordinary(tmp_path, *BASE, *flags)
    try:
        replay = again.until(lambda r: r.get("type") == "agent_end")
        # A reconnecting client skips the keys it already has.
        assert replay == first
        resent = ask(again, {"id": "p", "type": "prompt", "message": "ROOT"})
        assert resent["data"] == {"disposition": "started"}
        messages = ask(again, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert roles_and_texts(messages) == [
            ("user", "ROOT"),
            ("assistant", "SEEN:ROOT"),
        ]
    finally:
        assert again.close() == 0
    assert again.routed is True and len(wire.calls) == 1
    assert stores(tmp_path) == [store]


# -- refusals by name -----------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "capability"),
    [
        # DE44l: tool selections bind the ordinary catalog
        # (test_ordinary_extension_catalog.py), code mode too since DE38c1
        # (test_durable_codemode_host.py).
        # DE44m: the tool budget, ``--api-key``, the prompt flags, skills and
        # templates, ``--models`` and the trust flags resolve as in the
        # ordinary startup (test_ordinary_start.py).
        (("--mode", "rpc", "--no-tools"), "provider"),
        (
            (
                "--mode",
                "rpc",
                "--no-tools",
                "--native-provider",
                "fake",
                "--native-model",
                "x",
            ),
            "provider",
        ),
        ((*BASE, "--thinking", "bogus"), "thinking"),
    ],
)
@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_unbound_capabilities_refuse_by_name_before_any_file(
    tmp_path, monkeypatch, argv, capability, flags
):
    monkeypatch.setenv(ENV, "1")
    built = use_wire(TextWire(), tmp_path)
    # The provider refusal is the ordinary resolution's own (DE44m).
    monkeypatch.setattr(ordinary_startup, "startup_profile", HEADLESS_PROFILE)
    args = parse(tmp_path, *argv, *flags)
    with pytest.raises(DurableOrdinaryUnsupported) as refused:
        rpc_durable.run_if_durable(
            args,
            None,
            stdin=io.StringIO(""),
            stdout_buffer=io.BytesIO(),
            error_stream=io.StringIO(),
        )
    assert refused.value.capability == capability
    assert built == [] and state_files(tmp_path) == []


def test_a_positional_prompt_refuses_as_the_ordinary_rpc(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    args = parse(tmp_path, *BASE, "hello")
    with pytest.raises(ValueError, match="does not accept a positional prompt"):
        rpc_durable.run_if_durable(args, None)
    assert state_files(tmp_path) == []


@pytest.mark.parametrize("value", ["0", "1"])
def test_a_fork_of_a_store_creates_a_named_child(tmp_path, monkeypatch, value):
    store = create_session_store(
        bucket(tmp_path),
        "store-one",
        workspace=work(tmp_path),
        profile=profile(tmp_path, TextWire()),
        tools={},
    )
    monkeypatch.setenv(ENV, value)
    use_wire(TextWire(), tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--fork", "store-one", "--name", "child")
    try:
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["sessionName"] == "child" and state["sessionFile"] != str(store)
    finally:
        assert rpc.close() == 0


def test_a_fork_of_a_tree_under_the_durable_policy_creates_a_child(
    tmp_path, monkeypatch
):
    legacy_tree(tmp_path, "legacy-one")
    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--fork", "legacy-one")
    try:
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["sessionId"] != "legacy-one" and state["sessionFile"].endswith(
            ".sqlite"
        )
    finally:
        assert rpc.close() == 0


def test_a_store_bound_with_tools_refuses_before_any_write(tmp_path, monkeypatch):
    from tool_support import Keyed

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    registry = {"keyed": ToolRegistration(Keyed(tmp_path), "fixture.keyed", "1")}
    store = create_session_store(
        bucket(tmp_path),
        "tooled",
        workspace=work(tmp_path),
        profile=profile(tmp_path, TextWire()),
        tools=registry,
    )
    before = store.read_bytes()
    use_wire(TextWire(), tmp_path)
    errors = io.StringIO()
    code = rpc_durable.run_if_durable(
        parse(tmp_path, *BASE, "--session", "tooled"),
        None,
        stdin=io.StringIO(""),
        stdout_buffer=io.BytesIO(),
        error_stream=errors,
    )
    assert code == 1
    assert "Durable command unavailable: tools" in errors.getvalue()
    assert store.read_bytes() == before


@pytest.mark.parametrize("flags", [("--no-session",), ()])
def test_each_report_is_one_content_free_line_on_stderr(tmp_path, monkeypatch, flags):
    """DE39f's report line: the route passes ``report_sink`` to the Memory
    create and the SQLite open; a report reaches stderr as one line without
    the exception's text, and stdout keeps the protocol only."""
    from test_report_lines import SECRET, SECRET_CLASS, _error

    from pipy_harness.native.durable.reports import Report

    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    sinks = []
    for name in ("create_memory_product_session", "open_reporting_product_session"):
        real = getattr(ordinary_startup, name)

        def record(*args, _real=real, **options):
            sinks.append(options.get("on_report") or args[0])
            return _real(*args, **options)

        monkeypatch.setattr(ordinary_startup, name, record)
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        (sink,) = sinks
        sink(Report("host_error", _error(), callback="now"))
    finally:
        assert rpc.close() == 0
    err = rpc.errors.read_text()
    assert err == "pipy: Durable report: host_error callback=now\n"
    out = json.dumps(rpc.seen)
    assert SECRET not in err + out and SECRET_CLASS not in err + out


def test_a_resent_committed_request_skips_the_input_check(tmp_path, monkeypatch):
    """A keyed input another surface committed with a file reference is
    answered with its submission on resend and gains no provider text; a
    new key with the same text resolves it (DE44t)."""
    from pipy_harness.sdk import open_durable_sync_session

    wire = TextWire()
    store = create_session_store(
        bucket(tmp_path),
        "store-one",
        workspace=work(tmp_path),
        profile=profile(tmp_path, wire),
        tools={},
    )
    with open_durable_sync_session(
        store, workspace=work(tmp_path), profile=profile(tmp_path, wire), tools={}
    ) as session:
        session.submit("read @notes.txt", request_id="k")
        session.resume()
    (work(tmp_path) / "notes.txt").write_text("NOTES-BODY")
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--session", "store-one")
    try:
        rpc.until(lambda r: r.get("type") == "agent_end")
        resent = ask(rpc, {"id": "k", "type": "prompt", "message": "read @notes.txt"})
        assert resent["data"] == {"disposition": "started"}
        fresh = ask(rpc, {"id": "n", "type": "prompt", "message": "read @notes.txt"})
        assert fresh["data"] == {"disposition": "started"}
        rpc.until(lambda r: r.get("type") == "agent_end")
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["messageCount"] == 4
    finally:
        assert rpc.close() == 0
    first, fresh_call = (
        [m["content"] for m in kwargs["body"]["messages"] if m["role"] == "user"]
        for _url, kwargs in wire.calls
    )
    # The explicit SDK reads no reference; the fresh input sends its excerpt.
    assert first == ["read @notes.txt"]
    assert fresh_call[0] == "read @notes.txt" and "NOTES-BODY" in fresh_call[1]


# -- the DE43 commands through the ordinary route --------------------------------


def test_busy_controls_settings_shell_and_refusals_through_the_ordinary_route(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path)
    try:
        wire.release.clear()
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        assert wire.entered.wait(10)
        steer = ask(rpc, {"id": "q", "type": "steer", "message": "second"})
        assert steer["data"]["disposition"] == "queued"
        mode = ask(rpc, {"id": "m1", "type": "set_follow_up_mode", "mode": "all"})
        assert mode["success"] is True
        thinking = ask(rpc, {"id": "t", "type": "set_thinking_level", "level": "low"})
        assert thinking["success"] is True
        busy = ask(rpc, {"id": "s1", "type": "get_state"})["data"]
        assert busy["isStreaming"] is True and busy["pendingMessageCount"] == 1
        assert busy["followUpMode"] == "all" and busy["thinkingLevel"] == "low"
        wire.release.set()
        # The steer is placed at the final boundary and starts the next run.
        rpc.until(ends(2))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert roles_and_texts(messages) == [
            ("user", "first"),
            ("assistant", "done"),
            ("user", "second"),
            ("assistant", "done"),
        ]
        shell = ask(rpc, {"id": "b", "type": "bash", "command": "echo hi"})
        assert shell["success"] is True and shell["data"]["output"] == "hi\n"
        shown = ask(rpc, {"id": "m2", "type": "get_messages"})["data"]["messages"]
        assert shown[-1]["role"] == "bashExecution"
        assert ask(rpc, {"id": "r", "type": "abort_retry"})["error"] == "incompatible"
        assert ask(rpc, {"id": "a", "type": "abort"})["success"] is True
        # DE44n: images are admitted under the ordinary limits
        # (test_ordinary_rpc_images.py); these bytes are no PNG.
        image = {"type": "image", "data": "AAAA", "mimeType": "image/png"}
        images = ask(
            rpc, {"id": "i", "type": "prompt", "message": "x", "images": [image]}
        )
        assert images["error"] == "images: unsupported_or_non_image_type"
        assert ask(rpc, {"id": "g", "type": "get_commands"})["data"] == {"commands": []}
        # DE44q: the tree lists the same records (test_ordinary_rpc_tree.py).
        tree = ask(rpc, {"id": "tree", "type": "get_tree"})["data"]
        assert tree["leafId"] is not None
    finally:
        wire.release.set()
        assert rpc.close() == 0
    assert len(wire.calls) == 2


def test_a_viewer_beside_the_live_ordinary_writer_refuses_writes(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path)
    try:
        wire.release.clear()
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        assert wire.entered.wait(10)
        (store,) = stores(tmp_path)
        lines = "".join(
            json.dumps(c) + "\n"
            for c in (
                {"id": "v", "type": "prompt", "message": "viewer"},
                {"id": "s", "type": "get_state"},
            )
        )
        viewer = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys;from pipy_harness.cli import main;sys.exit(main(sys.argv[1:]))",
                "durable",
                "rpc",
                "--read-only",
                "--store",
                str(store),
                "--workspace",
                str(work(tmp_path)),
            ],
            input=lines,
            capture_output=True,
            text=True,
            timeout=60,
            env=dict(os.environ),
            check=False,
        )
        assert viewer.returncode == 0, viewer.stderr
        records = [json.loads(x) for x in viewer.stdout.splitlines()]
        (refused,) = [r for r in records if r.get("id") == "v"]
        (state,) = [r for r in records if r.get("id") == "s"]
        assert refused["error"] == "read_only"
        assert state["data"]["isStreaming"] is True
    finally:
        wire.release.set()
        assert rpc.close() == 0
    assert len(wire.calls) == 1


# -- SIGKILL cuts and reconnect ---------------------------------------------------


def killed_prompt(root: Path, cut: str) -> None:
    """A child: the ordinary route on a new store, SIGKILLed on ``cut`` side
    of the prompt's admission commit (before its response is written)."""
    isolate(root)
    os.environ[ENV] = "1"
    use_wire(TextWire(), root)

    def stop(db):
        if db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] != 1:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

    setattr(sqlite, "_" + cut + "_commit", stop)
    r, w = os.pipe()
    os.write(
        w,
        (json.dumps({"id": "A", "type": "prompt", "message": "input"}) + "\n").encode(),
    )
    with (
        (root / "killed.jsonl").open("wb") as output,
        (root / "killed.err").open("w") as errors,
    ):
        rpc_durable.run_if_durable(
            parse(root, *BASE),
            None,
            stdin=os.fdopen(r, "r"),
            stdout_buffer=output,
            error_stream=errors,
        )
    raise AssertionError("required kill barrier absent")


def killed_steer(root: Path, cut: str) -> None:
    """A child: a run blocked in its provider call, then a keyed steer,
    SIGKILLed on ``cut`` side of the steer's commit."""
    isolate(root)
    os.environ[ENV] = "1"
    wire = Wire()
    use_wire(wire, root)
    rpc = Ordinary(root)
    wire.release.clear()
    assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
    arm_cut(wire, cut)
    rpc.send({"id": "q", "type": "steer", "message": "second"})
    threading.Event().wait(20)
    raise AssertionError("required kill barrier absent")


def run_child(function: str, root: Path, cut: str) -> None:
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
            f"from test_ordinary_rpc import {function};"
            f"{function}(Path(sys.argv[2]),sys.argv[3])",
            SUPPORT,
            str(root),
            cut,
        ],
        timeout=60,
        check=False,
        env=dict(os.environ),
    )
    assert child.returncode == -signal.SIGKILL


@pytest.mark.parametrize("cut", ["before", "after"])
def test_a_prompt_killed_at_its_commit_settles_once_after_a_keyed_resend(
    tmp_path, monkeypatch, cut
):
    run_child("killed_prompt", tmp_path, cut)
    # Killed before the response was written.
    assert (tmp_path / "killed.jsonl").read_bytes() == b""
    (store,) = stores(tmp_path)
    monkeypatch.setenv(ENV, "0")
    wire = TextWire()
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "-c")
    try:
        resent = ask(rpc, {"id": "A", "type": "prompt", "message": "input"})
        assert resent["data"] == {"disposition": "started"}
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert roles_and_texts(messages) == [
            ("user", "input"),
            ("assistant", "SEEN:input"),
        ]
    finally:
        assert rpc.close() == 0
    keyed = [r for r in rpc.seen if "durableKey" in r]
    # The third process runs nothing and replays the same keys once.
    again = Ordinary(tmp_path, *BASE, "--session", str(store))
    try:
        replay = again.until(lambda r: r.get("type") == "agent_end")
        resent = ask(again, {"id": "A", "type": "prompt", "message": "input"})
        assert resent["data"] == {"disposition": "started"}
    finally:
        assert again.close() == 0
    assert replay == keyed
    assert len(wire.calls) == 1


@pytest.mark.parametrize("cut", ["before", "after"])
def test_a_steer_killed_at_its_commit_is_placed_once_after_a_keyed_resend(
    tmp_path, monkeypatch, cut
):
    run_child("killed_steer", tmp_path, cut)
    monkeypatch.setenv(ENV, "0")
    wire = Wire()
    use_wire(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, "-c")
    try:
        # The startup resume runs the interrupted run again.
        assert wire.entered.wait(10)
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["pendingMessageCount"] == (1 if cut == "after" else 0)
        steer = ask(rpc, {"id": "q", "type": "steer", "message": "second"})
        assert steer["data"]["disposition"] == "queued"
        state = ask(rpc, {"id": "s2", "type": "get_state"})["data"]
        assert state["pendingMessageCount"] == 1
        wire.release.set()
        # The steer is placed at the final boundary and starts the next run.
        rpc.until(ends(2))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert roles_and_texts(messages) == [
            ("user", "first"),
            ("assistant", "done"),
            ("user", "second"),
            ("assistant", "done"),
        ]
    finally:
        wire.release.set()
        assert rpc.close() == 0


# -- DE44i: the built-in tools ---------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_the_ordinary_rpc_runs_the_builtin_tools(tmp_path, monkeypatch, flags):
    from test_ordinary_tool_stops import Script

    monkeypatch.setenv(ENV, "1")
    (work(tmp_path) / "notes.txt").write_text("hello\n")
    wire = Script((("ls", '{"path": "."}'),), ())
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path, *TOOLS, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "list"})["success"]
        rpc.until(ends(1))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [m["role"] for m in messages] == [
            "user",
            "assistant",
            "toolResult",
            "assistant",
        ]
        assert "notes.txt" in roles_and_texts(messages)[2][1]
        types = [r.get("type") for r in rpc.seen]
        assert "tool_execution_start" in types and "tool_execution_end" in types
    finally:
        assert rpc.close() == 0
    offered = sorted(t["function"]["name"] for t in wire.calls[0][1]["body"]["tools"])
    assert offered == sorted(["bash", "edit", "find", "grep", "ls", "read", "write"])
    if not flags:
        # DE44p: reopened without them, the store takes the empty catalog
        # at its next run (test_ordinary_catalog_drift.py).
        wire.rounds = [()]
        rpc = Ordinary(tmp_path, *BASE, "-c")
        try:
            assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})[
                "success"
            ]
            rpc.until(ends(1))
        finally:
            assert rpc.close() == 0
        assert not wire.calls[-1][1]["body"].get("tools")


def killed_tool(root: Path, cut: str) -> None:
    """A child: the ordinary route on a new store with the built-in tools,
    SIGKILLed during an active bash call, after its effect."""
    from test_ordinary_tool_stops import Script

    from pipy_harness.native.tools import bash

    isolate(root)
    os.environ[ENV] = "1"
    use_wire(
        Script((("bash", json.dumps({"command": "echo effect >> effect.txt"})),)), root
    )
    original = bash.BashTool.invoke

    def invoke(self, request, context):
        original(self, request, context)
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

    bash.BashTool.invoke = invoke  # type: ignore[method-assign]
    r, w = os.pipe()
    os.write(
        w,
        (json.dumps({"id": "A", "type": "prompt", "message": "input"}) + "\n").encode(),
    )
    with (
        (root / "killed.jsonl").open("wb") as output,
        (root / "killed.err").open("w") as errors,
    ):
        rpc_durable.run_if_durable(
            parse(root, *TOOLS),
            None,
            stdin=os.fdopen(r, "r"),
            stdout_buffer=output,
            error_stream=errors,
        )
    raise AssertionError("required kill barrier absent")


def test_a_kill_during_an_active_tool_settles_it_once_on_reconnect(
    tmp_path, monkeypatch
):
    """DE44e acceptance (limit 2), now reachable: SIGKILL the ordinary RPC
    writer inside a bash call after its effect. The reconnect (under the
    kill switch ``0``) settles the call without running it again and the
    run answers once; a keyed resend is acknowledged without a new run."""
    from test_ordinary_tool_stops import Script

    run_child("killed_tool", tmp_path, "tool")
    assert (work(tmp_path) / "effect.txt").read_text() == "effect\n"
    monkeypatch.setenv(ENV, "0")
    wire = Script(())
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path, *TOOLS, "-c")
    try:
        rpc.until(lambda r: r.get("type") == "agent_end")
        resent = ask(rpc, {"id": "A", "type": "prompt", "message": "input"})
        assert resent["data"] == {"disposition": "started"}
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [m["role"] for m in messages] == [
            "user",
            "assistant",
            "toolResult",
            "assistant",
        ]
        assert "result is uncertain" in roles_and_texts(messages)[2][1]
    finally:
        assert rpc.close() == 0
    assert (work(tmp_path) / "effect.txt").read_text() == "effect\n"
    assert len(wire.calls) == 1


@pytest.mark.parametrize("tools", [False, True])
def test_rpc_clone_and_switch_rebind_the_view(tmp_path, monkeypatch, tools):
    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    # With the built-in tools (DE44i) each child binds them too.
    rpc = Ordinary(tmp_path, *(TOOLS if tools else BASE))
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        rpc.until(ends(1))
        parent = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        reply = ask(rpc, {"id": "c", "type": "clone"})
        assert reply.get("data") == {"cancelled": False}, reply
        child = ask(rpc, {"id": "s2", "type": "get_state"})["data"]
        assert child["sessionId"] != parent["sessionId"] and child["messageCount"] == 2
        points = ask(rpc, {"id": "g", "type": "get_fork_messages"})["data"]["messages"]
        (point,) = points
        assert point["text"] == "ROOT"
        assert ask(rpc, {"id": "f", "type": "fork", "entryId": point["entryId"]})[
            "success"
        ]
        assert ask(rpc, {"id": "s3", "type": "get_state"})["data"]["messageCount"] == 1
        assert ask(
            rpc,
            {"id": "m", "type": "switch_session", "sessionPath": parent["sessionFile"]},
        )["success"]
        assert ask(rpc, {"id": "s4", "type": "get_state"})["data"] == parent
        assert ask(rpc, {"id": "n", "type": "new_session"})["success"]
        assert ask(rpc, {"id": "n2", "type": "set_session_name", "name": "fresh"})[
            "success"
        ]
        fresh = ask(rpc, {"id": "s5", "type": "get_state"})["data"]
        assert fresh["sessionName"] == "fresh" and fresh["messageCount"] == 0
    finally:
        assert rpc.close() == 0


def test_a_child_session_keeps_what_was_set_in_its_source(tmp_path, monkeypatch):
    """A client that switched paid summaries off does not get them back with
    a new, forked or cloned session; a switched-to session has its own."""
    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    rpc = Ordinary(tmp_path, *BASE)

    def state() -> tuple[bool, str, str]:
        data = ask(rpc, {"id": f"s{time.monotonic_ns()}", "type": "get_state"})["data"]
        return (
            data["autoCompactionEnabled"],
            data["steeringMode"],
            data["followUpMode"],
        )

    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        rpc.until(ends(1))
        first = ask(rpc, {"id": "f1", "type": "get_state"})["data"]["sessionFile"]
        default = (True, "one-at-a-time", "one-at-a-time")
        assert state() == default
        assert ask(rpc, {"id": "c1", "type": "clone"})["success"]
        assert state() == default
        for key, command in {
            "a": {"type": "set_auto_compaction", "enabled": False},
            "b": {"type": "set_steering_mode", "mode": "all"},
        }.items():
            assert ask(rpc, {"id": key, **command})["success"]
        changed = (False, "all", "one-at-a-time")
        assert ask(rpc, {"id": "c2", "type": "clone"})["success"]
        assert state() == changed
        points = ask(rpc, {"id": "g", "type": "get_fork_messages"})["data"]["messages"]
        fork = {"id": "f", "type": "fork", "entryId": points[0]["entryId"]}
        assert ask(rpc, fork)["success"]
        assert state() == changed
        assert ask(rpc, {"id": "n", "type": "new_session"})["success"]
        assert state() == changed
        back = {"id": "w", "type": "switch_session", "sessionPath": first}
        assert ask(rpc, back)["success"]
        assert state() == default
    finally:
        assert rpc.close() == 0


@pytest.mark.parametrize(
    ("command", "argv"),
    [
        ({"type": "bash", "command": "printf done"}, BASE),
        (
            {"type": "prompt", "message": "/mcp"},
            [flag for flag in BASE if flag not in ("-ne", "--no-tools")],
        ),
    ],
    ids=["bash", "mcp"],
)
def test_a_session_change_after_a_side_thread_s_response_is_not_busy(
    command, argv, tmp_path, monkeypatch
):
    """The client has the response before the thread that wrote it ends; a
    session change sent then waits for the thread instead of refusing."""
    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    respond = DurableRpcServer._respond

    def lingering(self, *args):
        respond(self, *args)
        if threading.current_thread().name.startswith("pipy-durable-rpc-"):
            time.sleep(0.5)

    monkeypatch.setattr(DurableRpcServer, "_respond", lingering)
    rpc = Ordinary(tmp_path, *argv)
    try:
        answered = ask(rpc, {"id": "a", **command})
        assert answered["success"], answered
        if command["type"] == "prompt":
            assert answered["data"] == {"disposition": "handled"}
        moved = ask(rpc, {"id": "n", "type": "new_session"})
        assert moved["success"], moved
    finally:
        assert rpc.close() == 0


def test_rpc_transitions_replay_nothing_and_scope_keys(tmp_path, monkeypatch):
    """A transition's target is its baseline (review round 1): its committed
    facts are not written as events, so keys of two stores never meet on
    one connection before the transition's response, and a switch back
    replays nothing."""
    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    rpc = Ordinary(tmp_path)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        rpc.until(ends(1))
        parent = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        mark = len(rpc.seen)
        assert ask(rpc, {"id": "c", "type": "clone"})["success"]
        assert ask(rpc, {"id": "s2", "type": "get_state"})["data"]["messageCount"] == 2
        assert [r for r in rpc.seen[mark:] if "durableKey" in r] == []
        assert ask(rpc, {"id": "p2", "type": "prompt", "message": "CHILD"})["success"]
        rpc.until(ends(1))
        mark = len(rpc.seen)
        assert ask(
            rpc,
            {"id": "w", "type": "switch_session", "sessionPath": parent["sessionFile"]},
        )["success"]
        assert ask(rpc, {"id": "s3", "type": "get_state"})["data"] == parent
        assert [r for r in rpc.seen[mark:] if "durableKey" in r] == []
        # New facts of the active session are written as usual.
        assert ask(rpc, {"id": "p3", "type": "prompt", "message": "AGAIN"})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0


def test_rpc_a_failed_source_close_still_completes_the_transition(
    tmp_path, monkeypatch
):
    from pipy_harness import durable_product_api

    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    original = durable_product_api.DurableProductSession.close
    armed = []

    async def close(self):
        await original(self)
        if armed:
            armed.clear()
            raise durable_product_api.DurableProductError("unavailable")

    monkeypatch.setattr(durable_product_api.DurableProductSession, "close", close)
    rpc = Ordinary(tmp_path)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        rpc.until(ends(1))
        parent = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        armed.append(True)
        # The transition completed: success, and one diagnostic line.
        assert ask(rpc, {"id": "c", "type": "clone"})["success"]
        assert "did not close cleanly" in rpc.errors.read_text()
        child = ask(rpc, {"id": "s2", "type": "get_state"})["data"]
        assert child["sessionId"] != parent["sessionId"]
        assert ask(rpc, {"id": "p2", "type": "prompt", "message": "CHILD"})["success"]
        rpc.until(ends(1))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [t for _, t in roles_and_texts(messages)] == [
            "ROOT",
            "SEEN:ROOT",
            "CHILD",
            "SEEN:CHILD",
        ]
    finally:
        assert rpc.close() == 0


def test_rpc_fork_points_list_every_user_message(tmp_path, monkeypatch):
    """A tool call no longer hides the fork points after it (DE44q): a fork
    after the round copies the call with its result."""
    from test_ordinary_tool_stops import Script

    monkeypatch.setenv(ENV, "1")
    use_wire(Script((), (("ls", '{"path": "."}'),), ()), tmp_path)
    rpc = Ordinary(tmp_path, *TOOLS)
    try:
        for index, text in enumerate(("FIRST", "LIST", "LAST")):
            reply = ask(rpc, {"id": f"p{index}", "type": "prompt", "message": text})
            assert reply["success"]
            rpc.until(ends(1))
        points = ask(rpc, {"id": "g", "type": "get_fork_messages"})["data"]["messages"]
        assert [p["text"] for p in points] == ["FIRST", "LIST", "LAST"]
        reply = ask(rpc, {"id": "f", "type": "fork", "entryId": points[2]["entryId"]})
        assert reply["success"], reply
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [role for role, _ in roles_and_texts(messages)] == [
            "user",
            "assistant",
            "user",
            "assistant",
            "toolResult",
            "assistant",
            "user",
        ]
    finally:
        assert rpc.close() == 0


def test_rpc_a_failed_close_diagnostic_does_not_hide_the_transition(
    tmp_path, monkeypatch
):
    """A broken diagnostic stream after a failed source close neither fails
    the completed transition nor the binding to its target (DE44a2 rebase
    review 3)."""
    from pipy_harness import durable_product_api, durable_rpc
    from pipy_harness.ordinary_session_transition import CLOSE_FAILED

    monkeypatch.setenv(ENV, "1")
    use_wire(TextWire(), tmp_path)
    original = durable_product_api.DurableProductSession.close
    notice = durable_rpc.DurableRpcServer._notice
    armed = []

    async def close(self):
        await original(self)
        if armed:
            armed.clear()
            raise durable_product_api.DurableProductError("unavailable")

    def broken(self, text):
        if text == CLOSE_FAILED:
            raise BrokenPipeError
        notice(self, text)

    monkeypatch.setattr(durable_product_api.DurableProductSession, "close", close)
    monkeypatch.setattr(durable_rpc.DurableRpcServer, "_notice", broken)
    rpc = Ordinary(tmp_path)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "ROOT"})["success"]
        rpc.until(ends(1))
        parent = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        armed.append(True)
        assert ask(rpc, {"id": "c", "type": "clone"})["success"]
        child = ask(rpc, {"id": "s2", "type": "get_state"})
        assert child["success"] and child["data"]["sessionId"] != parent["sessionId"]
    finally:
        assert rpc.close() == 0


class SlowProvider(BaseHTTPRequestHandler):
    """Holds each model request until the test releases it, then asks for a
    ``write``."""

    requests = 0
    entered: threading.Event
    release: threading.Event

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        type(self).requests += 1
        self.entered.set()
        self.release.wait(30)
        function = {
            "name": "write",
            "arguments": json.dumps({"path": "late.txt", "content": "x"}),
        }
        call = {"id": "c1", "type": "function", "function": function}
        choice = {
            "index": 0,
            "finish_reason": "tool_calls",
            "message": {"role": "assistant", "content": None, "tool_calls": [call]},
        }
        body = json.dumps({"id": "x", "model": "m", "choices": [choice]}).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the client is gone


@pytest.mark.parametrize(
    ("sent", "during"),
    [
        (signal.SIGTERM, "run"),
        (signal.SIGTERM, "eof"),
        (signal.SIGTERM, "command"),
        (signal.SIGHUP, "run"),
    ],
    ids=["term", "term-draining", "term-command", "hup"],
)
def test_a_termination_signal_ends_the_run(tmp_path, sent, during):
    """As the ordinary server: the run in flight is cut, not finished, also
    while EOF drains it or an extension command runs beside it."""
    state = {"entered": threading.Event(), "release": threading.Event()}
    handler = type("Handler", (SlowProvider,), state)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    config = Path(os.environ["PIPY_CONFIG_HOME"])
    config.mkdir()
    lab = {
        "baseUrl": f"http://127.0.0.1:{server.server_port}/v1",
        "api": "openai-completions",
        "apiKey": "synthetic",
        "models": [{"id": "m", "name": "m"}],
    }
    (config / "models.json").write_text(json.dumps({"providers": {"lab": lab}}))
    (config / "extensions").mkdir()
    (config / "extensions" / "hang.py").write_text(
        "import pathlib, threading, time\n"
        "ended = threading.Event()\n"
        "def hang(ctx, args):\n"
        f"    pathlib.Path({str(tmp_path / 'hanging')!r}).touch()\n"
        "    ended.wait(60)\n"
        "def shut(event, ctx):\n"
        "    ended.set()\n"
        "    time.sleep(0.5)  # The command answers while the server ends.\n"
        "def activate(api):\n"
        "    api.on('session_shutdown', shut)\n"
        "    api.register_command('hang', 'Hang', hang)\n"
    )
    argv = ["--mode", "rpc", "--native-provider", "lab", "--native-model", "m"]
    child = subprocess.Popen(
        [sys.executable, "-m", "pipy_harness.cli", *argv, "--cwd", str(work(tmp_path))],
        env={**os.environ, ENV: "1"},
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        assert child.stdin is not None and child.stderr is not None
        child.stdin.write(b'{"id": "1", "type": "prompt", "message": "go"}\n')
        child.stdin.flush()
        assert handler.entered.wait(30)
        if during == "command":
            child.stdin.write(b'{"id": "2", "type": "prompt", "message": "/hang"}\n')
            child.stdin.flush()
            deadline = time.monotonic() + 30
            while not (tmp_path / "hanging").exists():
                assert time.monotonic() < deadline
                time.sleep(0.02)
        if during == "eof":
            child.stdin.close()
            with pytest.raises(subprocess.TimeoutExpired):
                child.wait(1)  # EOF alone lets the run finish.
        child.send_signal(sent)
        assert child.wait(10) == 128 + sent
        assert child.stderr.read() == b""
    finally:
        child.kill()
        child.wait()
        child.stderr.close()
        state["release"].set()
        server.shutdown()
        server.server_close()
    assert handler.requests == 1
    assert not (work(tmp_path) / "late.txt").exists()
