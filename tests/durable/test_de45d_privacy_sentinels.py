"""DE45d: planted synthetic sentinels and private file modes.

The DE45 preregistration (``privacy_sentinels``) asks DE45d to inspect the
DB/WAL, attachments, spill and staging permissions and to show that planted
secret, prompt and output sentinels stay out of reports, telemetry, workflow
events and evidence artifacts. The sentinels here are synthetic strings,
never real credentials: the secret is the provider credential the transport
sends, the prompt is the user's input and the output is what the model and
a tool return.

Telemetry is DE39's (``test_durable_telemetry_phase``); these tests cover
the product routes: the headless CLI with a failing extension section (one
report), and a product session whose tool returns the output sentinel with
an image attachment.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import stat
from pathlib import Path
from typing import Any

import pytest
from generation_support import SPEC
from test_durable_telemetry_phase import _reply
from test_report_lines import _failing_section_agent, _isolated
from test_tool_execution import KeyedTool

from pipy_harness import durable_cli
from pipy_harness.durable_product_api import create_reporting_product_session
from pipy_harness.native.agent.content import ImageContent, TextContent
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import Ok
from pipy_harness.native.durable.env.types import ShellSpillOptions
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.report_lines import report_line
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolExecutionResult
from pipy_harness.sdk import DurableProviderProfile

SECRET = "de45d-secret-sentinel"
PROMPT = "de45d-prompt-sentinel"
OUTPUT = "de45d-output-sentinel"
PLANTED = {"secret": SECRET, "prompt": PROMPT, "output": OUTPUT}
# The attachment's payload: distinctive, so a copy outside the store shows.
PAYLOAD = "de45d-image-payload"
IMAGE = base64.b64encode(PAYLOAD.encode()).decode()
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/durable"
STORE_SUFFIXES = ("", "-wal", "-shm", "-wal-shm", "-journal", ".lock")


class SentinelWire:
    """Answers the first request with a call of ``planted`` (when offered)
    and every other one with the output sentinel; records each request."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def post_json(self, url: str, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        body = kwargs["body"]
        offered = [tool["function"]["name"] for tool in body.get("tools", [])]
        answered = any(m["role"] == "tool" for m in body["messages"])
        if "planted" in offered and not answered:
            return _reply("", (("planted", {"x": 1}, "call-1"),))
        return _reply(OUTPUT + " answer", ())


class PlantedTool(KeyedTool):
    """Returns the output sentinel beside an image attachment."""

    def __init__(self) -> None:
        super().__init__("planted", [])

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        self.calls.append(request)
        return ToolExecutionResult(
            request.tool_request_id,
            OUTPUT,
            provider_correlation_id=request.provider_correlation_id,
            blocks=(TextContent(OUTPUT), ImageContent(IMAGE, "image/png")),
        )


def _profile(root: Path, wire: SentinelWire) -> DurableProviderProfile:
    return DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key=SECRET,
        http_client=wire,
    )


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def _store_files(store: Path) -> list[Path]:
    return [
        store.with_name(store.name + suffix)
        for suffix in STORE_SUFFIXES
        if store.with_name(store.name + suffix).exists()
    ]


def _forms(value: str) -> tuple[bytes, ...]:
    """The value as the store could hold it: raw, as canonical strings are
    stored (hex of the UTF-8 bytes, either case) and as base64."""
    raw = value.encode()
    return (
        raw,
        raw.hex().encode(),
        raw.hex().upper().encode(),
        base64.b64encode(raw).rstrip(b"="),
    )


def _check_store(store: Path, *, live: bool = False) -> None:
    """DB/WAL: every store file is the owner's only; the credential is in
    no byte of them in any form, while the transcript the store exists for
    is (the positive control that the scan reads what is stored). ``live``:
    the store is open and its WAL, which holds the latest commits, must be
    there and is scanned too."""
    files = _store_files(store)
    assert store in files
    if live:
        wal = store.with_name(store.name + "-wal")
        assert wal in files and wal.stat().st_size > 0, files
    for path in files:
        assert _mode(path) == 0o600, path
    stored = b"".join(path.read_bytes() for path in files)
    for form in _forms(SECRET):
        assert form not in stored
    assert any(form in stored for form in _forms(PROMPT))
    assert any(form in stored for form in _forms(OUTPUT))


def _check_no_other_file(root: Path, store: Path, *extra: str) -> None:
    """Workflow events, archives and any stray copy: no file under the
    isolated home, state, config and workspace other than the store holds a
    sentinel or one of the ``extra`` values, in any form ``_forms`` names
    (pipy-session's workflow archive lives under XDG_STATE_HOME)."""
    store_files = set(_store_files(store))
    forms = [form for value in (*PLANTED.values(), *extra) for form in _forms(value)]
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink() and path not in store_files:
            data = path.read_bytes()
            for form in forms:
                assert form not in data, (form, path)


def test_headless_cli_keeps_planted_sentinels_out_of_reports_and_files(
    tmp_path, monkeypatch, capsys
):
    """The headless CLI run reports one failing extension section; its
    report line, every file but the private store, and the store's bytes
    (for the credential) hold no sentinel; the answer is the product's
    output on stdout."""
    _isolated(tmp_path, monkeypatch)
    wire = SentinelWire()
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: _profile(tmp_path, wire)
    )
    monkeypatch.setattr(
        durable_cli, "open_agent", lambda *_a, **_k: _failing_section_agent()
    )
    store = tmp_path / "state" / "run.sqlite"
    store.parent.mkdir(mode=0o700)
    code = durable_cli.durable_main(
        [
            "start",
            "--store",
            str(store),
            "--workspace",
            str(tmp_path),
            "--provider",
            "openai",
            "--model",
            "gpt-test",
            "--prompt",
            PROMPT,
        ]
    )
    out, err = capsys.readouterr()
    assert code == 0, err
    # The sentinels reached the transport: the credential in its header,
    # the prompt in its body.
    assert SECRET in repr(wire.calls) and PROMPT in repr(wire.calls)
    assert OUTPUT in out
    # Reports: the one report line names the extension and nothing else.
    (line,) = [x for x in err.splitlines() if "extension_error" in x]
    for value in PLANTED.values():
        assert value not in err
    assert "sections" in line
    _check_store(store)
    assert _mode(store.parent) == 0o700
    _check_no_other_file(tmp_path, store)


def _sentinel_agent(port: PlantedTool) -> AgentSource:
    """The planted tool and a prompt section that fails with every
    sentinel in its error: the turn goes on and the Session reports the
    failed section."""

    async def broken(_prompt: Any) -> str:
        raise RuntimeError(" ".join(PLANTED.values()))

    registry: Registry[Any] = Registry()
    registry.install(Extension("sections", sections=(PromptSection("broken", broken),)))
    registration = ToolRegistration(port, "fixture.planted", "1", "safe")
    registry.install(Extension("tool:planted", tools=(executable_tool(registration),)))
    return AgentSource(registry)


def test_a_product_turn_keeps_its_attachment_inside_the_private_store(
    tmp_path, monkeypatch
):
    """Attachments: a tool's image block is stored inside the private store
    (scanned live, WAL included, and after close) and no file beside it
    holds the image or a sentinel in any stored form, while the session is
    open or after; the report line the turn raises, whose
    error carries every sentinel, holds none of them."""
    _isolated(tmp_path, monkeypatch)
    wire = SentinelWire()
    port = PlantedTool()
    reports: list[Any] = []
    store = tmp_path / "product.sqlite"

    async def scenario() -> None:
        product = await create_reporting_product_session(
            reports.append,
            store,
            workspace=tmp_path,
            profile=_profile(tmp_path, wire),
            tools={},
            agent=_sentinel_agent(port),
        )
        try:
            await product.submit(PROMPT)
            result = await product.resume()
            assert result.status == "terminal", result.inspection
            assert result.inspection.outcome == "completed", result.inspection
            _check_store(store, live=True)
            live = b"".join(p.read_bytes() for p in _store_files(store))
            assert any(form in live for form in _forms(IMAGE))
            _check_no_other_file(tmp_path, store, IMAGE, PAYLOAD)
        finally:
            await product.close()

    asyncio.run(asyncio.wait_for(scenario(), 20))
    assert len(port.calls) == 1 and len(wire.calls) == 2
    # The in-process callback receives the error object itself, as Pi's
    # onReport does; the report line, what leaves the process, holds none
    # of the sentinels its error carries.
    assert reports and all(SECRET in str(r.error) for r in reports)
    rendered = "\n".join(report_line(r) for r in reports)
    assert "extension_error" in rendered
    for value in PLANTED.values():
        assert value not in rendered
    _check_store(store)
    stored = b"".join(p.read_bytes() for p in _store_files(store))
    assert any(form in stored for form in _forms(IMAGE))
    _check_no_other_file(tmp_path, store, IMAGE, PAYLOAD)


def test_a_spill_file_is_private(tmp_path, monkeypatch):
    """Spill: the command output past the window goes to a file in a fresh
    directory only its owner can enter, and the file is not writable by
    anyone else."""
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(temp))
    os.umask(old := os.umask(0o022))
    env = LocalExecutionEnv(cwd=str(tmp_path))
    try:
        result = env.exec(
            f"i=0; while [ $i -lt 200 ]; do echo {OUTPUT}-$i; i=$((i+1)); done",
            spill=ShellSpillOptions(after_bytes=64, after_lines=10),
        )
        assert isinstance(result, Ok), result
        spill = Path(result.value.spill_path or "")
        assert spill.is_file() and spill.parent.parent == temp
        assert OUTPUT.encode() in spill.read_bytes()
        assert _mode(spill.parent) == 0o700
        assert _mode(spill) & 0o022 == 0
    finally:
        env.cleanup()
        os.umask(old)


SENTINEL_LITERAL = re.compile(r"[\"']([a-z0-9][a-z0-9-]*-sentinel)[\"']")


def _planted_by_tests() -> set[str]:
    """Every sentinel string a durable test plants (a quoted literal
    ending in ``-sentinel``), and these three."""
    found = set(PLANTED.values())
    for path in Path(__file__).parent.glob("*.py"):
        found.update(SENTINEL_LITERAL.findall(path.read_text()))
    return found


def test_no_planted_sentinel_reaches_a_committed_evidence_artifact():
    """Evidence artifacts: the committed audit receipts, the inventory,
    the baselines and the comparison manifests hold no sentinel a test
    plants (the fixtures and captures that pin a sentinel on purpose are
    inputs, not evidence, and stay out of this scan)."""
    planted = _planted_by_tests()
    assert {SECRET, PROMPT, OUTPUT} <= planted and len(planted) > 10
    artifacts = [
        *FIXTURES.glob("*receipt*.json"),
        *FIXTURES.glob("*.manifest.json"),
        FIXTURES / "parity-inventory-v1.json",
        FIXTURES / "budget-baselines-v1.json",
        FIXTURES / "budget-baselines-v1.samples.jsonl",
        FIXTURES / "coverage.json",
    ]
    assert len(artifacts) > 30
    for path in artifacts:
        text = path.read_text()
        for value in planted:
            assert value not in text, (value, path.name)


@pytest.mark.parametrize("name", sorted(PLANTED))
def test_the_sentinels_are_synthetic(name):
    assert PLANTED[name] == f"de45d-{name}-sentinel"
