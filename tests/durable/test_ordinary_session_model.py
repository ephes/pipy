"""The model an ordinary start continues an existing durable session with.

A store is bound to one model. Without a model on the command line a start
takes the store's, not the settings' default; a model named on the command
line switches the session; a session whose model is gone names it and the
way out. The profiles come from a real ``models.json`` with two models of a
loopback provider, so nothing here replaces the profile the route builds.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_ordinary_headless import run
from test_ordinary_rpc import Ordinary, ask, ends, isolated, stores, work  # noqa: F401

from pipy_harness import (
    cli,
    durable_tui,
    ordinary_selection,
    ordinary_startup,
    sdk,
    tui_durable,
)
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.durable.product_values import DurableProviderProfile
from pipy_harness.native.session_selection import Selection

ENV = "PIPY_DURABLE_DEFAULT"
PRINT = ("-p", "--no-tools", "-ne")
M2 = ("--native-provider", "lab", "--native-model", "m2")


class Lab(BaseHTTPRequestHandler):
    """Answers ``done``; records the model of each request."""

    models: list[str]

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.models.append(request["model"])
        message = {"role": "assistant", "content": "done"}
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        body = json.dumps({"id": "x", "choices": [choice]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Setup:
    def __init__(self, port: int, requested: list[str]) -> None:
        self.port, self.requested = port, requested
        self.config = Path(os.environ["PIPY_CONFIG_HOME"])
        self.config.mkdir()
        self.use("m", "m", "m2")

    def use(self, default: str, *models: str) -> None:
        lab = {
            "baseUrl": f"http://127.0.0.1:{self.port}/v1",
            "api": "openai-completions",
            "apiKey": "synthetic",
            "models": [{"id": name, "name": name} for name in models],
        }
        (self.config / "models.json").write_text(
            json.dumps({"providers": {"lab": lab}})
        )
        (self.config / "settings.json").write_text(
            json.dumps({"defaultProvider": "lab", "defaultModel": default})
        )


@pytest.fixture
def lab(isolated, monkeypatch):  # noqa: F811
    monkeypatch.setenv(ENV, "1")
    handler = type("Handler", (Lab,), {"models": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        yield Setup(server.server_port, handler.models)
    finally:
        server.shutdown()
        server.server_close()


def test_a_changed_default_keeps_the_session_s_model(tmp_path, monkeypatch, lab):
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    lab.use("m2", "m", "m2")
    code, streams = run(monkeypatch, work(tmp_path), *PRINT, "-c", "two")
    assert code == 0, streams.stderr
    assert lab.requested == ["m", "m"] and len(stores(tmp_path)) == 1


def test_a_named_model_switches_the_session(tmp_path, monkeypatch, lab):
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    for extra in (M2, ()):
        code, streams = run(monkeypatch, work(tmp_path), *PRINT, "-c", *extra, "more")
        assert code == 0, streams.stderr
    # The switch is the session's: the next start keeps it.
    assert lab.requested == ["m", "m2", "m2"] and len(stores(tmp_path)) == 1


def test_a_removed_model_is_named_with_the_way_out(tmp_path, monkeypatch, lab):
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    lab.use("m2", "m2")
    code, streams = run(monkeypatch, work(tmp_path), *PRINT, "-c", "two")
    assert code != 0 and streams.stdout == ""
    assert "lab/m is not available" in streams.stderr
    assert "--native-model" in streams.stderr and lab.requested == ["m"]
    code, streams = run(monkeypatch, work(tmp_path), *PRINT, "-c", *M2, "two")
    assert code == 0, streams.stderr
    assert lab.requested == ["m", "m2"]


def test_an_unfinished_run_keeps_its_model(tmp_path, monkeypatch, lab):
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    (store,) = stores(tmp_path)

    async def admit():
        product = await sdk.open_durable_product_session(
            store,
            workspace=work(tmp_path),
            profile=DurableProviderProfile(
                NativeModelSpec(
                    "lab",
                    "m",
                    "m",
                    "openai-completions",
                    base_url=f"http://127.0.0.1:{lab.port}/v1",
                ),
                auth_path=tmp_path / "auth.json",
                env={},
                runtime_api_key="synthetic",
            ),
            tools={},
        )
        try:
            await product.submit("two")
        finally:
            await product.close()

    asyncio.run(admit())
    code, streams = run(monkeypatch, work(tmp_path), *PRINT, "-c", *M2, "three")
    assert code != 0 and lab.requested == ["m"]
    assert "unfinished run needs this session's model lab/m" in streams.stderr


def test_the_terminal_continues_and_switches_like_the_print_run(
    tmp_path, monkeypatch, lab
):
    """The terminal's binding opens the store with the stored model, or the
    one named on the command line."""
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    lab.use("m2", "m", "m2")
    opened = []

    def drive(binding, **_kwargs):
        async def model():
            product, _ = await binding.open(lambda _line: None)
            opened.append(product._config.profile._selection[1])
            await product.close()

        asyncio.run(model())
        return 0

    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    monkeypatch.setattr(ordinary_selection, "_stderr_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(durable_tui, "run_terminal", drive)
    for extra in ((), M2, (), ("--native-model", "m")):
        if extra == ("--native-model", "m"):
            # No default provider: the terminal infers it from the model.
            (lab.config / "settings.json").write_text("{}")
        monkeypatch.setattr("sys.stderr", io.StringIO())
        argv = ["-c", "--no-tools", "-ne", *extra, "--cwd", str(work(tmp_path))]
        assert cli.main(argv) == 0
    assert opened == ["m", "m2", "m2", "m"]


def test_rpc_continues_and_switches_like_the_print_run(tmp_path, monkeypatch, lab):
    """The RPC route's binding opens the store with the stored model, or the
    one named on the command line."""
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    (store,) = stores(tmp_path)
    lab.use("m2", "m", "m2")
    opened = []
    for extra in ((), M2, ()):
        rpc = Ordinary(tmp_path, "--mode", "rpc", "--no-tools", "-ne", "-c", *extra)
        try:
            state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
            assert state["sessionFile"] == str(store)
            opened.append(state["model"]["id"])
        finally:
            assert rpc.close() == 0
    assert opened == ["m", "m2", "m2"]


def test_rpc_switches_between_sessions_of_different_models(tmp_path, lab):
    argv = ("--mode", "rpc", "--no-tools", "-ne")
    rpc = Ordinary(tmp_path, *argv)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "one"})["success"]
        rpc.until(ends(1))
        first = ask(rpc, {"id": "s", "type": "get_state"})["data"]["sessionFile"]
        assert ask(rpc, {"id": "n", "type": "new_session"})["success"]
        chosen = {"id": "m", "type": "set_model", "provider": "lab", "modelId": "m2"}
        assert ask(rpc, chosen)["success"]
        back = {"id": "b", "type": "switch_session", "sessionPath": first}
        reply = ask(rpc, back)
        assert reply["success"], reply
        state = ask(rpc, {"id": "s2", "type": "get_state"})["data"]
        assert state["sessionFile"] == first and state["model"]["id"] == "m"
        assert ask(rpc, {"id": "p2", "type": "prompt", "message": "two"})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert lab.requested == ["m", "m"]
    # A session whose model is gone is named, and the current one stays.
    lab.use("m2", "m2")
    rpc = Ordinary(tmp_path, *argv)
    try:
        current = ask(rpc, {"id": "s", "type": "get_state"})["data"]["sessionFile"]
        reply = ask(rpc, {"id": "b", "type": "switch_session", "sessionPath": first})
        assert not reply["success"] and "lab/m" in reply["error"], reply
        state = ask(rpc, {"id": "s2", "type": "get_state"})["data"]
        assert state["sessionFile"] == current
    finally:
        assert rpc.close() == 0


def test_a_start_without_a_model_never_undoes_another_process_s_switch(
    tmp_path, monkeypatch, lab
):
    """The session is switched after the start read its model: the start
    refuses and names the new one instead of switching back."""
    assert run(monkeypatch, work(tmp_path), *PRINT, "one")[0] == 0
    assert run(monkeypatch, work(tmp_path), *PRINT, "-c", *M2, "two")[0] == 0
    monkeypatch.setattr(ordinary_startup, "stored_model", lambda *_a: ("lab", "m"))
    code, streams = run(monkeypatch, work(tmp_path), *PRINT, "-c", "three")
    assert code != 0 and "now uses lab/m2" in streams.stderr
    monkeypatch.undo()
    assert lab.requested == ["m", "m2"]


def test_a_migrated_session_keeps_its_model(tmp_path, monkeypatch, isolated):  # noqa: F811
    """A model change would commit to the store before a prompt ran and end
    the reverse migration."""
    selection = Selection(
        action="open",
        kind="sqlite",
        bucket=tmp_path,
        workspace=tmp_path,
        path=tmp_path / "s.sqlite",
        generation=1,
    )

    class Profile:
        _selection = ("lab", "m", "openai-completions")

    monkeypatch.setattr(ordinary_startup, "route_profile", lambda *_a: Profile())
    monkeypatch.setattr(ordinary_startup, "stored_model", lambda *_a: ("lab", "m"))
    for model in (None, "m2"):
        args = SimpleNamespace(native_provider=None, native_model=model)
        _, switch = ordinary_startup.session_profile(
            args, selection, tmp_path, None, None
        )
        assert switch == "no"
        _, switch = ordinary_startup.session_profile(
            args, replace(selection, generation=None), tmp_path, None, None
        )
        assert switch == ("model" if model else "api")
