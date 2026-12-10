"""DE39f decision 8: the product hosts' content-free report line.

The headless (``pipy durable start``/``resume``) and TUI hosts give the
Session an ``on_report`` that writes one line per report to their notice
sink: kind, reason, task ID and kind, extension and callback, the task kind
and the extension resolved against the host's registry (else
``unresolved``), nothing from the exception. Every case raises an exception
whose message and class name are sentinels.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from generation_support import SPEC
from tool_support import CountedWire, database

from pipy_harness import durable_cli, durable_tui
from pipy_harness.durable_host_agent import HostAgent
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.report_lines import report_line, report_sink
from pipy_harness.native.durable.reports import Report, ReportFrom, ReportTask
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.tools.base import ToolDefinition
from pipy_harness.sdk import DurableProviderProfile

SECRET = "private-report-line-sentinel"
SECRET_CLASS = "PrivateReportLineSentinelError"
Sentinel = type(SECRET_CLASS, (RuntimeError,), {})


def _error() -> BaseException:
    return Sentinel(SECRET)


async def _noop(*_args: Any) -> None:
    return None


def _registry() -> Registry[Any]:
    registry: Registry[Any] = Registry()
    task: Any = define_task(
        "app.job", 1, lambda _input: {"phase": "run"}, {"run": _noop}, _noop
    )
    registry.install(
        Extension(
            "tools",
            tools=(DurableTool(ToolDefinition("echo", "echo", {"type": "object"})),),
            tasks=(task,),
        )
    )
    return registry


def _clean(line: str) -> str:
    assert SECRET not in line and SECRET_CLASS not in line
    assert "\n" not in line
    return line


def test_a_line_names_the_fixed_fields_and_nothing_of_the_exception():
    registry = _registry()
    line = report_line(
        Report(
            "task_faulted",
            _error(),
            task=ReportTask(7, "app.job", 3),
            extension="tools",
            reason="threw",
        ),
        registry,
    )
    assert _clean(line) == (
        "Durable report: task_faulted reason=threw task=7 kind=app.job extension=tools"
    )
    assert _clean(
        report_line(Report("host_error", _error(), callback="onWake"), registry)
    ) == ("Durable report: host_error callback=onWake")
    assert (
        _clean(
            report_line(
                Report(
                    "task_interrupted",
                    _error(),
                    task=ReportTask(2, "pi.tool", 1),
                    reason="restart_limit",
                    restarts=5,
                )
            )
        )
        == "Durable report: task_interrupted reason=restart_limit task=2 kind=pi.tool"
    )


def test_an_unregistered_task_kind_is_unresolved():
    """A stored task's kind is storage data: a ``task_faulted`` report of a
    task whose unregistered kind is a sentinel shows ``unresolved``."""
    report = Report(
        "task_faulted", _error(), task=ReportTask(9, SECRET, 1), reason="threw"
    )
    for registry in (_registry(), None):
        assert _clean(report_line(report, registry)) == (
            "Durable report: task_faulted reason=threw task=9 kind=unresolved"
        )


def test_a_caller_supplied_report_from_extension_is_unresolved():
    """``runtime.report(error, ReportFrom("extension", extension=...))``: the
    extension string is the caller's; one the registry lacks is
    ``unresolved``, one it has keeps its registered spelling."""
    seen: list[Report] = []

    async def run(_row, runtime, _context):
        runtime.report(_error(), ReportFrom("extension", extension=SECRET))
        runtime.report(_error(), ReportFrom("extension", extension="tools"))
        await runtime.commit(
            lambda _tx, _current: {
                "status": "terminal",
                "outcome": {"status": "completed", "result": None},
            }
        )

    from test_durable_reports import Host

    host = Host("memory", Path("."), sink=seen.append)
    try:
        definition = define_task(
            "app.reporting", 1, lambda _input: {"phase": "run"}, {"run": run}, _noop
        )
        host.registry.install(Extension("tools", tasks=(definition,)))
        _, task_id = host.create(definition)
        host.scheduler.resume()
        host.wait(task_id)
    finally:
        host.close()
    lines = [_clean(report_line(r, host.registry)) for r in seen]
    assert lines == [
        f"Durable report: extension_error task={task_id} kind=app.reporting "
        "extension=unresolved",
        f"Durable report: extension_error task={task_id} kind=app.reporting "
        "extension=tools",
    ]


class _Spoof(str):
    """Compares equal to anything and formats as other text."""

    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = str.__hash__

    def __format__(self, spec: str) -> str:
        return SECRET

    def __str__(self) -> str:
        return SECRET


def test_registered_names_are_escaped_into_one_line():
    """A name with a line break or a space stays one field of one line."""
    registry: Registry[Any] = Registry()
    name = "ext\nDurable report: forged x=1"
    task: Any = define_task(
        "app.\rjob", 1, lambda _input: {"phase": "run"}, {"run": _noop}, _noop
    )
    registry.install(Extension(name, tasks=(task,)))
    line = report_line(
        Report(
            "task_error", _error(), task=ReportTask(3, "app.\rjob", 1), extension=name
        ),
        registry,
    )
    assert line == (
        "Durable report: task_error task=3 kind=app.\\u000djob "
        "extension=ext\\u000aDurable\\u0020report:\\u0020forged\\u0020x=1"
    )
    assert len(line.splitlines()) == 1


def test_only_the_fixed_vocabulary_is_shown():
    """A kind, reason or callback that is a ``str`` subclass (equal to any
    value, formatting as other text) is ``unresolved``."""
    report = Report("host_error", _error(), callback="now")
    object.__setattr__(report, "callback", _Spoof("now"))
    assert (
        _clean(report_line(report)) == "Durable report: host_error callback=unresolved"
    )
    object.__setattr__(report, "kind", _Spoof("host_error"))
    assert _clean(report_line(report)).startswith("Durable report: unresolved ")
    faulted = Report(
        "task_faulted", _error(), task=ReportTask(1, "pi.tool", 1), reason="threw"
    )
    object.__setattr__(faulted, "reason", _Spoof("threw"))
    assert "reason=unresolved" in _clean(report_line(faulted))


def test_the_sink_writes_one_line_per_report():
    written: list[str] = []
    sink = report_sink(written.append)
    sink(Report("listener_error", _error()))
    sink(Report("storage_failed", _error()))
    assert written == [
        "Durable report: listener_error",
        "Durable report: storage_failed",
    ]


# -- the headless host ---------------------------------------------------------------


def _isolated(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        (root / name).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(root / name))
    database(root)


def _failing_section_agent() -> HostAgent:
    async def broken(_prompt: Any) -> str:
        raise _error()

    registry: Registry[DurableTool] = Registry()
    registry.install(Extension("sections", sections=(PromptSection("broken", broken),)))
    return HostAgent(agent=AgentSource(registry))


@pytest.mark.parametrize("output", ["text", "json"])
def test_headless_start_prints_one_content_free_report_line(
    tmp_path, monkeypatch, capsys, output
):
    """A failing extension section, whose exception's message and class
    name are sentinels: one ``extension_error`` line naming the extension,
    neither sentinel anywhere on stderr or stdout. ``--format json`` keeps
    stderr empty on success (headless-cli-v1)."""
    _isolated(tmp_path, monkeypatch)
    wire = CountedWire(tmp_path, ())
    monkeypatch.setattr(
        durable_cli,
        "build_profile",
        lambda _: DurableProviderProfile(
            SPEC,
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=wire,
        ),
    )
    monkeypatch.setattr(
        durable_cli, "open_agent", lambda *_a, **_k: _failing_section_agent()
    )
    code = durable_cli.durable_main(
        [
            "start",
            "--store",
            str(tmp_path / "run.sqlite"),
            "--workspace",
            str(tmp_path),
            "--provider",
            "openai",
            "--model",
            "gpt-test",
            "--prompt",
            "input",
            "--format",
            output,
        ]
    )
    out, err = capsys.readouterr()
    assert code == 0, err
    assert SECRET not in out + err and SECRET_CLASS not in out + err
    if output == "json":
        assert err == ""
        return
    lines = [line for line in err.splitlines() if "Durable report:" in line]
    assert lines == err.splitlines() and len(lines) == 1, err
    assert lines[0].startswith("pipy: Durable report: extension_error task=")
    assert lines[0].endswith(" kind=pi.generation extension=sections")


# -- the TUI host ------------------------------------------------------------------


def test_tui_shows_each_report_as_a_notice(tmp_path, monkeypatch):
    """The TUI passes the same line to its transcript's notices; RPC passes
    nothing (DE43)."""
    notices: list[str] = []
    given: dict[str, Any] = {}

    class _Transcript:
        def add_notice(self, text: str) -> None:
            notices.append(text)

    class _Product:
        async def observe_completed(self) -> None:
            return None

    async def factory(on_report: Any, *_args: Any, **_options: Any) -> _Product:
        given["sink"] = on_report
        return _Product()

    agent = _failing_section_agent()
    monkeypatch.setattr(durable_cli, "build_profile", lambda _: None)
    monkeypatch.setattr(durable_cli, "open_agent", lambda *_a, **_k: agent)
    monkeypatch.setattr(durable_tui, "create_reporting_product_session", factory)
    monkeypatch.setattr(durable_tui, "attach_transcript", lambda *_a: None)
    session = object.__new__(durable_tui.DurableTerminalSession)
    session._command = type(  # type: ignore[assignment]
        "Command",
        (),
        {"store": tmp_path / "run.sqlite", "no_tools": False, "restart_limit": 5},
    )()
    session._workspace = tmp_path  # type: ignore[assignment]
    session._transcript = _Transcript()  # type: ignore[assignment]
    session._sink = None  # type: ignore[assignment]
    asyncio.run(session._connect(True))
    sink = given["sink"]
    sink(Report("extension_error", _error(), extension="sections"))
    sink(Report("extension_error", _error(), extension=SECRET))
    sink(
        Report("task_faulted", _error(), task=ReportTask(4, SECRET, 1), reason="threw")
    )
    assert notices == [
        "Durable report: extension_error extension=sections",
        "Durable report: extension_error extension=unresolved",
        "Durable report: task_faulted reason=threw task=4 kind=unresolved",
    ]


def test_rpc_passes_no_report_sink():
    """DE43 decides what RPC carries: its product open passes no sink."""
    import inspect

    from pipy_harness import durable_rpc

    assert "reporting_product_session" not in inspect.getsource(durable_rpc)


@pytest.mark.parametrize("option", ["on_report", "_on_report"])
def test_the_sdks_add_no_report_option(tmp_path, option):
    """The report sink is the headless and TUI hosts' own: the SDKs export
    no reporting opener and refuse a sink as an unsupported option (DE43
    decides the SDKs')."""
    from pipy_harness import sdk
    from pipy_harness.durable_sync_api import (
        create_durable_sync_session,
        open_durable_sync_session,
    )
    from pipy_harness.native.durable.product_values import (
        UnsupportedDurableCapability,
    )

    assert not [name for name in dir(sdk) if "reporting" in name]
    for opener in (create_durable_sync_session, open_durable_sync_session):
        with pytest.raises(UnsupportedDurableCapability):
            opener(
                tmp_path / "run.sqlite",
                workspace=tmp_path,
                profile=None,  # type: ignore[arg-type]
                **{option: print},
            )
    for async_opener in (
        sdk.create_durable_product_session,
        sdk.open_durable_product_session,
    ):
        with pytest.raises(UnsupportedDurableCapability):
            asyncio.run(
                async_opener(
                    tmp_path / "run.sqlite",
                    workspace=tmp_path,
                    profile=None,  # type: ignore[arg-type]
                    **{option: print},
                )
            )
    assert not (tmp_path / "run.sqlite").exists()
