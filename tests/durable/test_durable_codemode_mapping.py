"""DE37b: what a durable codemode script gets for a tool call, and the
call rows of its stored outcome.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``outcomeOf``, ``textOf``, ``started``, ``finishRow``, ``details``):

- **The mapping (DE37 decision 6).** A structured tool resolves with its
  value, also on an error result that carries one; a schema-less tool with
  its text without images, bounded by its stored output limits. Any other
  error rejects with the Harness's reason (a call-phase rejection, an
  argument refusal, an ending other than ``completed``, a call without a
  stored output), else the schema-less tool's text, else its error
  diagnostics, else ``Tool <name> failed``. ``returned()`` reads these from
  the stored nested output, so live and replayed calls map alike.
- **Properties (decision 7).** A schema-less tool's error carries its text
  as ``ToolError.structured_output`` (``""`` for a Harness error); the
  reply holds it within ``reply_bytes``; a submitted call's every
  ``.result()`` raises with the same attribute.
- **Rows (decision 8).** Every stored outcome has ``details.calls``.
- **Module version 2 (decision 5).**

Memory and SQLite; the script-level cases run live, and once more replayed
after a SIGKILL that cuts the call after its script ended (the hook blocks
after the kill): the rerun replays every journaled call from its stored
output and hands the script the same values.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import JumpClock
from test_durable_codemode_tool import (
    Echo,
    codemode_result,
    needs_runtime,
    nested_keys,
    runtime_paths,
    tool_of,
)
from test_durable_tool_search import DONE, Host, call, entries, tool_results
from test_tool_boundaries import isolated

from pipy_harness.native.agent.content import (
    NO_STRUCTURED_CONTENT,
    ImageContent,
    ProductContent,
    TextContent,
)
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.messages import AgentToolCall
from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
from pipy_harness.native.codemode import host as codemode_host
from pipy_harness.native.codemode import prelude
from pipy_harness.native.codemode.deterministic import (
    HostCall,
    Outcome,
    ScriptRun,
    _reply_frame,
)
from pipy_harness.native.codemode.outcome import ScriptLimits
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_docs import CODEMODE_MODULE_VERSION
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    codemode_extension,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_nested import (
    fallback_result,
    held_result,
    returned,
)
from pipy_harness.native.durable.tool_output_values import (
    INTERRUPTED_TEXT,
    OutputLimits,
    restart_limit_text,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.durable.tool_structured import harness_error_diagnostic
from pipy_harness.native.durable.tool_values import native_tool_output
from pipy_harness.native.tools.base import (
    NestedToolResult,
    ToolArgumentError,
    ToolDefinition,
    ToolExecutionResult,
)

TESTS_DIR = Path(__file__).parent
PNG = ImageContent("aGVsbG8=", "image/png")
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
CALL = AgentToolCall("c/c1", "plain", ProductContent("{}"))
TAIL4 = OutputLimits(max_bytes=4, retain="tail")


# -- the stored output as a script reads it ------------------------------------------


def stored(
    text: str = "",
    *,
    error: bool = False,
    blocks: tuple[Any, ...] = (),
    value: Any = NO_STRUCTURED_CONTENT,
    **output: Any,
) -> NestedToolResult:
    result = ToolExecutor({}).error_result(CALL, text)
    result = replace(result, is_error=error, blocks=blocks, structured_content=value)
    tree = native_tool_output(
        ToolExecutionOutcome(result, execution_seconds=None), NOW, **output
    )
    return returned({"output": tree}, "c/c1", {}, None)


def blocked(reason: str) -> dict[str, Any]:
    return harness_error_diagnostic("blocked", "Tool call blocked: " + reason)


def test_returned_reads_the_text_bounded_and_without_images():
    plain = stored("plain text")
    assert (plain.disposition, plain.script_text) == ("ok", "plain text")
    images = stored(
        "abcd\nwxyz", blocks=(TextContent("abcd"), PNG, TextContent("wxyz"))
    )
    assert images.script_text == "abcd\nwxyz"
    cut = stored(
        "abcd\nwxyz",
        error=True,
        blocks=(TextContent("abcd"), PNG, TextContent("wxyz")),
        limits=TAIL4.tree(),
    )
    assert (cut.disposition, cut.script_text, cut.error_messages) == (
        "error",
        "wxyz",
        (),
    )


def test_returned_tells_the_harness_reason_from_an_ordinary_error():
    diagnostic = {"severity": "error", "message": "tool said no", "code": None}
    ordinary = stored("", error=True, diagnostics=[diagnostic])
    assert (ordinary.disposition, ordinary.error_messages) == (
        "error",
        ("tool said no",),
    )
    # A tool may report the same code as the Harness: only ``rejection`` says.
    lookalike = stored("", error=True, diagnostics=[blocked("x")])
    assert lookalike.disposition == "error"
    rejection = blocked("x")
    rejected = stored(
        "",
        error=True,
        diagnostics=[diagnostic, rejection],
        rejection={"code": "blocked", "message": rejection["message"]},
    )
    assert (rejected.disposition, rejected.error_messages) == (
        "harness",
        # The reason first, then every error diagnostic as stored (review
        # round 1: a tool's own diagnostic is never dropped).
        ("Tool call blocked: x", "tool said no", "Tool call blocked: x"),
    )
    # A result a hook made a success is ``ok`` whatever was recorded.
    assert stored("ok").disposition == "ok"
    ended = stored(
        "progress",
        error=True,
        ended={"code": "aborted", "message": "Tool plain was aborted"},
    )
    assert (ended.disposition, ended.error_messages) == (
        "harness",
        ("Tool plain was aborted",),
    )
    failed = stored("progress", error=True, failure="invocation_exception")
    assert failed.error_messages == ("Tool failed (invocation_exception).",)
    interrupted = stored(
        "",
        error=True,
        interrupted={"reason": "interrupted", "attempts": 1, "restarts": 1},
    )
    assert interrupted.error_messages == (INTERRUPTED_TEXT,)
    limit = stored(
        "",
        error=True,
        interrupted={"reason": "restart_limit", "attempts": 1, "restarts": 3},
    )
    assert limit.error_messages == (restart_limit_text(3),)
    # The model reads none of it: its text is the projection as before.
    assert "Tool plain was aborted" not in ended.content


def test_a_stored_cause_is_checked():
    with pytest.raises(ValueError):
        stored("", error=True, rejection={"code": "aborted", "message": "x"})
    with pytest.raises(ValueError):
        stored("", error=True, ended={"code": "aborted"})


def test_calls_without_a_stored_output_carry_their_reason():
    faulted = fallback_result(
        "c/c1", "plain", {"status": "faulted", "error": {"message": "boom"}}
    )
    orphaned = fallback_result(
        "c/c1", "plain", {"status": "orphaned", "reason": "gone"}
    )
    held = held_result("c/c1", "plain")
    for result, reason in (
        (faulted, "Tool plain failed: boom"),
        (orphaned, "Tool plain could not resume: gone"),
        (held, "Tool plain is held and cannot run"),
    ):
        assert (result.disposition, result.error_messages) == ("harness", (reason,))
        for structured, properties in ((False, {"structuredOutput": ""}), (True, None)):
            outcome = codemode_journal._outcome_of("plain", structured, result)
            assert outcome == Outcome.error(reason, properties)


def mapped(result: NestedToolResult, structured: bool) -> Outcome:
    return codemode_journal._outcome_of("plain", structured, result)


def test_outcome_of_follows_pis_order():
    denied = stored("permission denied", error=True)
    assert mapped(denied, False) == Outcome.error(
        "permission denied", {"structuredOutput": "permission denied"}
    )
    assert mapped(stored("bad", error=True, value={"n": 2}), True) == Outcome.of(
        {"n": 2}
    )
    diagnostic = {"severity": "error", "message": "typed refused", "code": None}
    assert mapped(stored("bad", error=True, diagnostics=[diagnostic]), True) == (
        Outcome.error("typed refused")
    )
    assert mapped(stored("", error=True), True) == Outcome.error("Tool plain failed")
    assert mapped(stored("", error=True), False) == Outcome.error(
        "Tool plain failed", {"structuredOutput": ""}
    )
    assert mapped(stored("text"), True) == Outcome.of(None)
    assert mapped(stored("text", value={"n": 1}), True) == Outcome.of({"n": 1})
    # A Harness error never resolves and drops the text as the property.
    raised = stored(
        "progress", error=True, value={"n": 9}, failure="invocation_exception"
    )
    assert mapped(raised, True) == Outcome.error("Tool failed (invocation_exception).")
    assert mapped(raised, False) == Outcome.error(
        "Tool failed (invocation_exception).", {"structuredOutput": ""}
    )


# -- the wire and the guest ---------------------------------------------------------------


def test_the_reply_carries_the_properties_within_its_limit():
    host_call = HostCall(1, "tool", "plain", {})
    outcome = Outcome.error("x" * 100, {"structuredOutput": "x" * 100})
    line = _reply_frame(host_call, 1, outcome, 1000)
    reply = json.loads(line.split(b"\n", 1)[1])
    assert reply["properties"] == {"structuredOutput": "x" * 100}
    # Fits alone, not with its copy: the size-limit error, without properties.
    line = _reply_frame(host_call, 1, outcome, 200)
    reply = json.loads(line.split(b"\n", 1)[1])
    assert "properties" not in reply
    assert reply["error"].startswith('Tool "plain" returned a result of ')
    # A global's error has none.
    line = _reply_frame(HostCall(2, "global", "describe_tool", {}), 2, outcome, 1000)
    assert "properties" not in json.loads(line.split(b"\n", 1)[1])


def test_the_guest_error_carries_structured_output_on_every_result():
    def value(reply: dict[str, Any]) -> Any:
        return prelude.Wire._call_value(None, "plain", reply)  # type: ignore[arg-type]

    with pytest.raises(prelude.ToolError) as caught:
        value(
            {"ok": False, "error": "no", "properties": {"structuredOutput": {"n": 1}}}
        )
    assert caught.value.structured_output == {"n": 1}  # type: ignore[attr-defined]
    with pytest.raises(prelude.ToolError) as caught:
        value({"ok": False, "error": "no"})
    assert not hasattr(caught.value, "structured_output")
    for reply in (
        {"ok": False, "error": "no", "properties": {"structuredOutput": None}},
        {"ok": False, "error": "no"},
    ):
        pending = prelude.PendingCall("plain", lambda reply=reply: value(reply))
        seen = []
        for _ in range(2):
            with pytest.raises(prelude.ToolError) as caught:
                pending.result()
            seen.append(
                (str(caught.value), getattr(caught.value, "structured_output", "-"))
            )
        assert seen[0] == seen[1] == ("no", None if "properties" in reply else "-")


# -- the script-level cases ------------------------------------------------------------------

TYPED_SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}}


class Plain:
    """A schema-less tool; ``mode`` picks its result."""

    name = "plain"
    output_schema: dict[str, Any] | None = None

    def __init__(self) -> None:
        self.definition = ToolDefinition(
            self.name,
            "A fixture tool",
            {"type": "object"},
            schema_mode="foreign",
            output_schema=self.output_schema,
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        mode = request.arguments.get("mode")
        if mode == "raise":
            context.output("progress so far")
            raise RuntimeError("the tool broke")
        if mode == "argerr":
            raise ToolArgumentError(self.name, f"{self.name} refused its arguments")
        if mode in ("error", "error-diag"):
            context.report_diagnostic(
                severity="error", message=f"{self.name} refused", code=None
            )
        text, error, value, blocks = {
            "denied": ("permission denied", True, NO_STRUCTURED_CONTENT, ()),
            "bare": ("", True, NO_STRUCTURED_CONTENT, ()),
            "error": ("", True, NO_STRUCTURED_CONTENT, ()),
            "error-diag": ("bad", True, NO_STRUCTURED_CONTENT, ()),
            "error-value": ("bad", True, {"n": 2}, ()),
            "value": ("good", False, {"n": 1}, ()),
            "text": ("plain text", False, NO_STRUCTURED_CONTENT, ()),
            "text-error": ("plain error", True, NO_STRUCTURED_CONTENT, ()),
            "long": ("0123456789", False, NO_STRUCTURED_CONTENT, ()),
            "long-value": ("0123456789", False, {"n": 1}, ()),
            "pics": ("look", False, NO_STRUCTURED_CONTENT, (TextContent("look"), PNG)),
            "pics-error": (
                "look",
                True,
                NO_STRUCTURED_CONTENT,
                (TextContent("look"), PNG),
            ),
            "multi": (
                "abcd\nwxyz",
                True,
                NO_STRUCTURED_CONTENT,
                (TextContent("abcd"), PNG, TextContent("wxyz")),
            ),
            "huge": ("e" * 3000, True, NO_STRUCTURED_CONTENT, ()),
        }.get(mode, ("ok", False, NO_STRUCTURED_CONTENT, ()))
        return ToolExecutionResult(
            request.tool_request_id,
            text,
            is_error=error,
            provider_correlation_id=request.provider_correlation_id,
            structured_content=value,
            blocks=blocks,
        )


class Typed(Plain):
    name = "typed"
    output_schema = TYPED_SCHEMA


class Cut(Plain):
    name = "cut"

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        if request.arguments.get("spill"):
            context.report_diagnostic(
                severity="info", message="Full output: /tmp/cut.txt", code="full_output"
            )
        return super().invoke(request, context)


class TypedCut(Typed):
    name = "typed_cut"


class Hidden(Plain):
    name = "hidden"


def before(call: Any, api: Any, context: Any) -> Any:
    if "/" in call.id and call.arguments.get("block"):
        return {"block": call.arguments["block"]}
    return None


def after(call: Any, result: Any, api: Any, context: Any) -> Any:
    mode = call.arguments.get("after") if "/" in call.id else None
    if mode == "rewrite":
        return AgentToolResultTransform(ProductContent("hook text"), is_error=True)
    if mode == "succeed":
        return AgentToolResultTransform(ProductContent("hook ok"), is_error=False)
    if mode in ("value", "value-ok"):
        return AgentToolResultTransform(
            ProductContent("hook text"),
            structured_content={"n": 9},
            is_error=mode == "value",
        )
    return None


def mapping_registry(root: Path, reply_bytes: int | None = None) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    for port, bound in (
        (Plain(), None),
        (Typed(), None),
        (Cut(), TAIL4),
        (TypedCut(), TAIL4),
    ):
        registration = ToolRegistration(
            port, "fixture." + port.name, "1", "safe", output_limits=bound
        )
        value.install(
            Extension(f"tool:{port.name}", tools=(executable_tool(registration),))
        )
    value.install(
        Extension(
            "audit",
            hooks=(Hook("pi.tool", {"beforeTool": before, "afterTool": after}),),
        )
    )
    limits = None if reply_bytes is None else ScriptLimits(reply_bytes=reply_bytes)
    options = CodemodeToolOptions(paths=runtime_paths(root), limits=limits)
    value.install(codemode_extension(options))
    return value


def mapping_host(
    session: Session, root: Path, code: str, reply_bytes: int | None = None
) -> Host:
    return Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}), DONE],
        mapping_registry(root, reply_bytes),
    )


SHOW = """\
import json
def show(label, fn):
    try:
        print(json.dumps([label, "ok", fn()]))
    except ToolError as error:
        output = getattr(error, "structured_output", "<absent>")
        print(json.dumps([label, "error", str(error), output]))
"""
CASES = [
    ("denied", "plain", {"mode": "denied"}),
    ("text", "plain", {"mode": "text"}),
    ("text-error", "plain", {"mode": "text-error"}),
    ("plain-bare", "plain", {"mode": "bare"}),
    ("pics", "plain", {"mode": "pics"}),
    ("pics-error", "plain", {"mode": "pics-error"}),
    ("cut", "cut", {"mode": "long"}),
    ("cut-error", "cut", {"mode": "multi"}),
    ("typed", "typed", {"mode": "value"}),
    ("typed-error-value", "typed", {"mode": "error-value"}),
    ("typed-error", "typed", {"mode": "error"}),
    ("typed-bare", "typed", {"mode": "bare"}),
    ("block-plain", "plain", {"block": "r" * 400}),
    ("block-typed", "typed", {"block": "r" * 400}),
    ("block-huge", "plain", {"block": "h" * 20000}),
    ("block-rewrite-plain", "plain", {"block": "no", "after": "rewrite"}),
    ("block-rewrite-typed", "typed", {"block": "no", "after": "rewrite"}),
    ("block-succeed-plain", "plain", {"block": "no", "after": "succeed"}),
    ("block-succeed-typed", "typed", {"block": "no", "after": "value-ok"}),
    ("raise-typed", "typed", {"mode": "raise", "after": "value"}),
    ("error-typed-hook", "typed", {"mode": "error-diag", "after": "value"}),
    ("raise-plain", "plain", {"mode": "raise"}),
    ("argerr-typed", "typed", {"mode": "argerr", "after": "value"}),
    ("argerr-succeed", "typed", {"mode": "argerr", "after": "value-ok"}),
    # Refused by their arguments alone, before any admission: a Harness
    # error (review round 1 of the rebase onto DE37c).
    ("refused-plain", "plain", {"v": 2**53 + 1}),
    ("refused-typed", "typed", {"v": 2**53 + 1}),
]
MAPPING = (
    SHOW
    + "".join(
        f"show({label!r}, lambda: tools.{tool}({json.dumps(args)}))\n"
        for label, tool, args in CASES
    )
    + """\
for name, args in (("echo", {"v": "fail"}), ("typed", {"mode": "error"})):
    pending = tools[name].submit(args)
    show("submitted-" + name, pending.result)
    show("submitted-" + name, pending.result)
"""
)
BLOCKED = "Tool call blocked: "
FAILED = "Tool failed (invocation_exception)."
ARGERR = "typed refused its arguments"
EXPECTED: dict[str, list[Any]] = {
    "denied": ["error", "permission denied", "permission denied"],
    "text": ["ok", "plain text"],
    "text-error": ["error", "plain error", "plain error"],
    "plain-bare": ["error", "Tool plain failed", ""],
    "pics": ["ok", "look"],
    "pics-error": ["error", "look", "look"],
    "cut": ["ok", "6789"],
    "cut-error": ["error", "wxyz", "wxyz"],
    "typed": ["ok", {"n": 1}],
    "typed-error-value": ["ok", {"n": 2}],
    "typed-error": ["error", "typed refused", "<absent>"],
    "typed-bare": ["error", "Tool typed failed", "<absent>"],
    "block-plain": ["error", BLOCKED + "r" * 400, ""],
    "block-typed": ["error", BLOCKED + "r" * 400, "<absent>"],
    "block-rewrite-plain": ["error", BLOCKED + "no", ""],
    "block-rewrite-typed": ["error", BLOCKED + "no", "<absent>"],
    "block-succeed-plain": ["ok", "hook ok"],
    "block-succeed-typed": ["ok", None],
    "raise-typed": ["error", FAILED, "<absent>"],
    "error-typed-hook": ["ok", {"n": 9}],
    "raise-plain": ["error", FAILED, ""],
    "argerr-succeed": ["ok", {"n": 9}],
}


def shown(result: Any) -> dict[str, list[list[Any]]]:
    rows: dict[str, list[list[Any]]] = {}
    for line in result.content.value.splitlines():
        if line.startswith('["'):
            label, *rest = json.loads(line)
            rows.setdefault(label, []).append(rest)
    return rows


def check_mapping(rows: dict[str, list[list[Any]]]) -> None:
    for label, expected in EXPECTED.items():
        assert rows[label] == [expected], label
    (huge,) = rows["block-huge"]
    # Past a diagnostic's room the reason is the stored diagnostic's.
    assert huge[0] == "error" and huge[2] == ""
    assert huge[1].startswith(BLOCKED + "hhh") and huge[1].endswith("…")
    (argerr,) = rows["argerr-typed"]
    assert argerr[0] == "error" and ARGERR in argerr[1] and argerr[2] == "<absent>"
    assert "hook text" not in argerr[1]
    (plain,) = rows["refused-plain"]
    (typed,) = rows["refused-typed"]
    assert plain[0] == typed[0] == "error"
    assert plain[1] == typed[1] == "JSON number has no exact finite binary64 value"
    assert (plain[2], typed[2]) == ("", "<absent>")
    assert rows["submitted-echo"] == [["error", "echo refused", "echo refused"]] * 2
    assert rows["submitted-typed"] == [["error", "typed refused", "<absent>"]] * 2


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture(name="session")
def session_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


def run_live(session: Session, root: Path, code: str, **options: Any) -> Any:
    host = mapping_host(session, root, code, **options)
    cid = host.create()
    host.submit(cid)
    return codemode_result(session, cid)


@needs_runtime
def test_a_script_gets_pis_values_for_each_tool_result(session, tmp_path):
    result = run_live(session, tmp_path, MAPPING)
    assert not result.is_error, result.content.value
    check_mapping(shown(result))


@needs_runtime
def test_an_error_with_its_copy_past_the_reply_limit_has_no_property(session, tmp_path):
    code = SHOW + 'show("huge", lambda: tools.plain({"mode": "huge"}))\n'
    result = run_live(session, tmp_path, code, reply_bytes=4096)
    ((kind, message, output),) = shown(result)["huge"]
    assert kind == "error" and output == "<absent>"
    assert message.startswith('Tool "plain" returned a result of ')


# -- cut text (Pi 1.8) ----------------------------------------------------------------------


def warnings_of(result: Any) -> str:
    return str(result.content.value).partition("<harness>\n")[2]


@needs_runtime
def test_a_cut_text_is_warned_about_outside_the_script_value(session, tmp_path):
    """Pi "reports schema-less truncation and a supplied spill path outside
    the script value": the script keeps the cut text, the model is told."""
    code = 'v = tools.cut({"mode": "long", "spill": True})\ntext(str(len(v)))\n'
    result = run_live(session, tmp_path, code)
    assert not result.is_error
    assert "Output:\n\n4\n<harness>\n" in result.content.value
    assert warnings_of(result) == (
        "[warning (nested_output_truncated)] tools.cut: Output truncated to its "
        "end\nFull output: /tmp/cut.txt\n</harness>"
    )


@needs_runtime
def test_a_structured_tools_cut_preview_is_not_warned_about(session, tmp_path):
    code = 'text(str(tools.typed_cut({"mode": "long-value"})))\n'
    result = run_live(session, tmp_path, code)
    assert result.content.value.endswith("Output:\n\n{'n': 1}")


@needs_runtime
def test_cut_texts_of_many_calls_are_counted_after_the_first_five(session, tmp_path):
    code = (
        'pending = [tools.cut.submit({"mode": "long"}) for _ in range(12)]\n'
        "for each in pending:\n    each.result()\n"
    )
    shown = warnings_of(run_live(session, tmp_path, code))
    assert shown.count("tools.cut: Output truncated") == 5
    assert "Additional nested calls with truncated output: 7." in shown


# -- a direct call of a tool only scripts may call (Pi 1.11) ---------------------------------


@needs_runtime
@pytest.mark.parametrize("offered", [True, False], ids=["codemode", "no-codemode"])
def test_a_direct_call_of_a_script_only_tool_says_how_to_reach_it(
    session, tmp_path, offered
):
    value = mapping_registry(tmp_path)
    only = ToolRegistration(Hidden(), "fixture.hidden", "1", "safe")
    value.install(
        Extension("tool:hidden", tools=(executable_tool(only, callers=("tools",)),))
    )
    if not offered:
        value.uninstall("codemode")
    responses = [call("hidden", {}), call("absent", {}), DONE]
    host = Host(session, tmp_path, responses, value)
    cid = host.create()
    host.submit(cid)
    hidden, absent = (r.content.value for r in tool_results(entries(session, cid)))
    hint = (
        " as a direct tool call: call it from a codemode script, as "
        "`tools.hidden(args)`"
    )
    assert f"Tool hidden is not available{hint if offered else ''}\n" in hidden
    assert "Tool absent is not available\n" in absent


# -- the rows ---------------------------------------------------------------------------------

ROWS = """\
tools.echo({"v": 1})
try:
    tools.echo({"v": "fail"})
except ToolError:
    pass
try:
    tools.echo({"v": 2**53 + 1})
except ToolError:
    pass
describe_tool("echo")
tools.echo.submit({"v": "late"})
"""


def check_rows(details: Any) -> None:
    calls = details["calls"]
    assert [(row["id"], row["name"], row["status"]) for row in calls] == [
        (1, "echo", "ok"),
        (2, "echo", "error"),
        (3, "echo", "error"),
        (5, "echo", "cancelled"),
    ]
    assert [row["args"] for row in calls] == [
        '{"v":1}',
        '{"v":"fail"}',
        '{"v":9007199254740993}',
        '{"v":"late"}',
    ]
    assert calls[1]["error"] == "echo refused"
    assert calls[2]["error"]
    assert "error" not in calls[0] and "error" not in calls[3]
    # A call without a result has no time (Pi 1.12).
    assert "durationMs" not in calls[3]
    assert all(
        type(row["durationMs"]) is int and row["durationMs"] >= 0 for row in calls[:3]
    )


@needs_runtime
def test_the_stored_outcome_lists_the_scripts_tool_calls(
    session, tmp_path, monkeypatch
):
    stored_results: list[Any] = []
    monkeypatch.setattr(
        codemode_journal,
        "_observe",
        lambda event, value: (
            stored_results.append(value) if event == "result" else None
        ),
    )
    result = run_live(session, tmp_path, ROWS)
    assert not result.is_error, result.content.value
    (outcome,) = stored_results
    check_rows(outcome["details"])
    # The tool result carries them (Pi's ``details``); the late call has no child.
    assert result.details == outcome["details"]
    assert nested_keys(session) == ["c1", "c2"]


@needs_runtime
def test_a_timed_out_script_lists_its_queued_call_cancelled(
    session, tmp_path, monkeypatch
):
    stored_results: list[Any] = []
    monkeypatch.setattr(
        codemode_journal,
        "_observe",
        lambda event, value: (
            stored_results.append(value) if event == "result" else None
        ),
    )
    # The deadline passes once the host has taken the call.
    clock = JumpClock()
    monkeypatch.setattr(codemode_host, "time", clock)
    take = ScriptRun._issued

    def issued(run: ScriptRun, call: HostCall) -> None:
        take(run, call)
        clock.advance(60)

    monkeypatch.setattr(ScriptRun, "_issued", issued)
    code = (
        '// @options: {"timeout_ms": 60000}\n'
        'tools.echo.submit({"v": 1})\nwhile True:\n    pass\n'
    )
    result = run_live(session, tmp_path, code)
    assert result.is_error and "timed out" in result.content.value
    (outcome,) = stored_results
    ((row),) = outcome["details"]["calls"]
    assert (row["id"], row["name"], row["status"]) == (1, "echo", "cancelled")
    assert nested_keys(session) == []


@needs_runtime
def test_a_failed_scripts_call_summary_is_its_rows(session, tmp_path, monkeypatch):
    """Pi ``complete``: ``formatResult`` lists ``details.calls``, so a
    structured tool's error result that resolved with its value is an
    ``error`` row in the summary too, and a call the run never answered
    is ``cancelled``; the stored ``details`` are those rows."""
    stored_results: list[Any] = []
    monkeypatch.setattr(
        codemode_journal,
        "_observe",
        lambda event, value: (
            stored_results.append(value) if event == "result" else None
        ),
    )
    code = (
        'assert tools.typed({"mode": "error-value"}) == {"n": 2}\n'
        'tools.echo.submit({"v": "late"})\n'
        'raise ValueError("stop")\n'
    )
    result = run_live(session, tmp_path, code)
    assert result.is_error
    (outcome,) = stored_results
    rows = outcome["details"]["calls"]
    assert [(row["name"], row["status"]) for row in rows] == [
        ("typed", "error"),
        ("echo", "cancelled"),
    ]
    assert outcome["details"] == {"calls": rows}
    assert result.content.value.endswith(
        "ValueError: stop\n\nTool calls made before the failure (they are not "
        "undone): typed (error), echo (cancelled)"
    ), result.content.value


# -- replayed after a SIGKILL ---------------------------------------------------------------

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
root, code = Path(sys.argv[2]), sys.argv[3]
reply_bytes = int(sys.argv[4]) if sys.argv[4] else None
from test_durable_codemode_mapping import mapping_host
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

# Cut after the script ended, before its outcome is stored: every call is
# journaled, and the rerun replays them all from their stored outputs.
async def complete(self, outcome):
    die()

codemode_journal.CodemodeCall._complete = complete
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = mapping_host(session, root, code, reply_bytes)
host.submit(host.create())
raise AssertionError("the cut was not reached")
"""


def run_child(root: Path, code: str, reply_bytes: int | None = None) -> None:
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(TESTS_DIR),
            str(root),
            code,
            "" if reply_bytes is None else str(reply_bytes),
        ],
        timeout=180,
        env={**os.environ},
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def resume(root: Path, code: str, reply_bytes: int | None = None) -> Any:
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        host = mapping_host(session, root, code, reply_bytes)
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 120))
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed"
        return codemode_result(session, tree["conversationId"])
    finally:
        session.close(timeout=10)


HUGE = SHOW + 'show("huge", lambda: tools.plain({"mode": "huge"}))\n'
REPLAYED = {"mapping": (MAPPING, None), "rows": (ROWS, None), "huge": (HUGE, 4096)}


@needs_runtime
@pytest.mark.parametrize("script", sorted(REPLAYED))
def test_a_replay_hands_the_script_the_same_values(tmp_path, monkeypatch, script):
    isolated(monkeypatch, tmp_path)
    code, reply_bytes = REPLAYED[script]
    run_child(tmp_path, code, reply_bytes)
    replayed: list[Any] = []
    monkeypatch.setattr(
        codemode_journal,
        "_observe",
        lambda event, value: (
            replayed.append((event, value)) if event in ("result", "launch") else None
        ),
    )
    # The reply limit is the one the start pinned, whatever is configured now.
    result = resume(tmp_path, code)
    assert not result.is_error, result.content.value
    # Nothing ran again: every call was replayed from its stored output.
    assert [value for event, value in replayed if event == "launch"] == []
    if script == "mapping":
        check_mapping(shown(result))
    elif script == "huge":
        ((kind, message, output),) = shown(result)["huge"]
        assert kind == "error" and output == "<absent>"
        assert message.startswith('Tool "plain" returned a result of ')
    else:
        (outcome,) = [value for event, value in replayed if event == "result"]
        check_rows(outcome["details"])


# -- the module version -----------------------------------------------------------------------


def test_the_module_version_is_3():
    """DE37b raised it to 2, DE38a1 to 3 (declared host globals)."""
    assert CODEMODE_MODULE_VERSION == 3
