"""DE33f: per-tool live output windows and Pi's ``truncated`` diagnostic.

Pi durable 1.5.0 (pin ``f9a26365``): ``harness/tool.ts`` ``outputLimits``
(``maxBytes`` 50 KiB, ``maxLines`` 2000, ``retain`` ``head`` by default),
``api.outputWindow`` (only for ``tail``), ``finalResult`` with
``boundContent`` and ``truncated``; ``@earendil-works/chord`` ``output.ts``
``boundOutput``, ``OutputBuffer`` and ``sanitizeOutput``. Ported cases of
``harness-tools.test.ts``: "uses retained output and the last details when
the result omits them, with diagnostics in order", "offers the tail window
with the configured pace, not a head window, and accepts skipped output",
"bounds explicit text content and keeps other content", "applies the
default output limits", "sanitizes running output but keeps explicit result
content as the tool returned it" and the coding-tools "answers a failing
command with its retained tail and diagnostics in order".

A registration opts into Pi's reporting with ``OutputLimits(pi=True)``; a
tool without it keeps native's tail window and ``[tool output truncated]``
notice (``test_tool_output_limits.py``, ``test_coding_tools_bash_receipt.py``).
"""

from __future__ import annotations

import json
import random
import threading
from dataclasses import replace

import pytest
from test_tool_adapters import (
    completed,
    run,
    session_fixture,  # noqa: F401 - the Memory and SQLite session fixture
    setup,
    tool_results,
)
from test_tool_boundaries import isolated
from test_tool_output_limits import stored_facts

from pipy_harness.native.agent.content import ImageContent, ProductContent, TextContent
from pipy_harness.native.durable.coding_tools.bash import create_bash_tool
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.types import ShellOutputSkip, ShellOutputWindow
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_output_values import (
    OutputLimits,
    check_limits,
    project_tool_output,
)
from pipy_harness.native.durable.tool_output_window import (
    OutputWindow,
    bound_output,
    sanitize_output,
)
from pipy_harness.native.durable.tool_progress_values import (
    PERIOD_BYTES_PER_SECOND,
    PERIOD_SECONDS,
    ProgressRefused,
    initial_progress,
    progress,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import (
    RETAINED_OUTPUT,
    ToolDefinition,
    ToolExecutionResult,
)

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}
PI = OutputLimits(pi=True)
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def window(max_bytes=50 * 1024, max_lines=2000, retain="head"):
    return OutputWindow(max_bytes, max_lines, retain)


# --- Pi's chord rules -------------------------------------------------------


def test_bound_output_keeps_whole_lines_and_the_final_newline():
    head = bound_output("l\n" * 2100, 50 * 1024, 2000, "head")
    assert (head.text, head.dropped_bytes, head.dropped_lines) == (
        "l\n" * 2000,
        200,
        100,
    )
    tail = bound_output("l\n" * 2100, 50 * 1024, 2000, "tail")
    assert (tail.text, tail.dropped_bytes, tail.dropped_lines) == (
        "l\n" * 2000,
        200,
        100,
    )
    # A text within the limits is kept exactly, also with 2000 newlines.
    assert bound_output("l\n" * 2000, 50 * 1024, 2000, "head").dropped_bytes == 0
    assert bound_output("a\nb", 50 * 1024, 1, "tail").text == "b"
    assert bound_output("a\nb\n", 50 * 1024, 1, "tail").text == "b\n"


def test_bound_output_cuts_one_long_line_on_a_character_boundary():
    text = "é" * 10
    head = bound_output(text, 5, 2000, "head")
    assert (head.text, head.bytes, head.dropped_bytes) == ("éé", 4, 16)
    tail = bound_output(text, 5, 2000, "tail")
    assert (tail.text, tail.bytes, tail.dropped_bytes) == ("éé", 4, 16)
    # The byte limit keeps the lines that fit, the first line starting in
    # the byte window for the tail.
    assert bound_output("aaa\nbbb\nccc\n", 9, 2000, "head").text == "aaa\nbbb\n"
    assert bound_output("aaa\nbbb\nccc\n", 9, 2000, "tail").text == "bbb\nccc\n"


def test_sanitize_output_drops_escapes_and_control_characters():
    assert sanitize_output("a\u0007b\r\n") == "ab\n"
    assert sanitize_output("\x1b[31mred\x1b[0m\tx\n") == "red\tx\n"
    assert sanitize_output("\x1b]0;title\x07ok") == "ok"
    assert sanitize_output("c￹d") == "cd"


@pytest.mark.parametrize("retain", ["head", "tail"])
def test_a_window_streamed_in_any_chunks_is_the_bound_of_the_whole(retain):
    rng = random.Random(33)
    alphabet = ["a", "b", "\n", "é", "😀", "\n\n"]
    for _ in range(60):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 400)))
        limits = (rng.randint(1, 60), rng.randint(1, 12), retain)
        current = window(*limits)
        position = 0
        while position < len(text):
            step = rng.randint(1, 40)
            current = current.append(text[position : position + step])
            position += step
        whole = bound_output(text, *limits)
        assert (current.text, current.dropped_bytes, current.dropped_lines) == (
            whole.text,
            whole.dropped_bytes,
            whole.dropped_lines,
        )


@pytest.mark.parametrize("retain", ["head", "tail"])
def test_a_window_keeps_bounded_memory(retain):
    current = window(100, 5, retain)
    for _ in range(5000):
        current = current.append("0123456789\n")
    assert len(current.stored) <= 2 * 100 + 11
    assert current.dropped_lines == 5000 - 5


def test_a_skip_counts_what_the_environment_omitted():
    # Pi: 8 bytes written, 8 skipped, then "x\n" dropped by the window.
    current = window(50 * 1024, 1, "tail").append("dropped\n")
    current = current.skip(8, 1, True).append("x\ny\n")
    assert (current.text, current.dropped_lines, current.dropped_bytes) == (
        "y\n",
        3,
        18,
    )
    assert window(retain="tail").skip(0, 0, False).append("a").text == "a"


def test_a_skip_needs_a_tail_window_and_valid_counts():
    with pytest.raises(ProgressRefused):
        window(retain="head").skip(8, 1, True)
    for size, newlines, ends in ((-1, 0, False), (2, 3, False), (0, 0, True)):
        with pytest.raises(ProgressRefused):
            window(retain="tail").skip(size, newlines, ends)
    with pytest.raises(ProgressRefused):
        window().append("\ud800")
    with pytest.raises(ProgressRefused):
        window().append(b"bytes")  # type: ignore[arg-type]


def test_a_window_s_text_is_sanitized():
    assert window().append("a\u0007b\r\n").text == "ab\n"


def test_pi_limits_store_their_rule_and_default_to_the_head():
    assert PI.tree() == {
        "maxBytes": 50 * 1024,
        "maxLines": 2000,
        "retain": "head",
        "bound": "pi",
    }
    tail = OutputLimits(retain="tail", pi=True).tree()
    assert tail == {
        "maxBytes": 50 * 1024,
        "maxLines": 2000,
        "retain": "tail",
        "bound": "pi",
    }
    assert check_limits(tail) == tail
    # Native limits stay as they were stored (DE24e2).
    assert OutputLimits(max_lines=3).tree() == {
        "maxBytes": 50 * 1024,
        "maxLines": 3,
        "retain": "tail",
    }
    with pytest.raises(ValueError):
        check_limits({**tail, "bound": "native"})
    with pytest.raises(ValueError):
        OutputLimits(pi=1)  # type: ignore[arg-type]


def test_progress_accepts_a_head_window():
    from pipy_harness.native.durable.generation_tasks import model_input

    tree = initial_progress(
        model_input(1, "c1", False), "key", attempts=1, restarts=None
    ).thaw()
    assert isinstance(tree, dict)
    # Pi's head window keeps the final newline of its 2000th line; native's
    # tail window does not. Both are within the stored bound.
    for output in ("l\n" * 2000, "l\n" * 1999 + "l"):
        tree["output"] = output
        assert progress(tree).thaw()["output"] == output
    for output in ("l\n" * 2001, "x" * (50 * 1024 + 1)):
        tree["output"] = output
        with pytest.raises(ProgressRefused):
            progress(tree)


# --- the durable host -------------------------------------------------------


class Scripted:
    def __init__(self, name, body):
        self.definition = ToolDefinition(name, name, SCHEMA)
        self.body = body

    def invoke(self, request, context):
        output, extra = self.body(context)
        return ToolExecutionResult(
            request.tool_request_id,
            output,
            provider_correlation_id=request.provider_correlation_id,
            **extra,
        )


def tool(name, body, limits=PI, replay="unsafe"):
    return executable_tool(
        ToolRegistration(Scripted(name, body), "fixture." + name, "1", replay, limits)
    )


def by_call(session, conversation):
    """The results' texts in call order (a parallel round's results are
    stored in completion order, DE25e)."""
    results = sorted(
        tool_results(session, conversation),
        key=lambda r: int(r.provider_correlation_id.split(":")[1]),
    )
    return [r.content.value for r in results]


def test_omitted_output_uses_the_head_window_with_diagnostics_in_order(
    session, tmp_path
):
    def body(context):
        context.output_sink("line 1\n")
        context.output_sink("line 2\nline 3\n")
        context.report_diagnostic(severity="info", message="from api")
        context.report_details({"step": 1})
        context.report_details({"step": 2})
        context.report_diagnostic(severity="warning", message="from result")
        return RETAINED_OUTPUT, {}

    tools = [tool("log", body, OutputLimits(max_lines=2, pi=True))]
    conversation, rows = run(session, tmp_path, tools, calls=("log",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.details == {"step": 2}
    assert result.content.value == (
        "line 1\nline 2\n\n<harness>\n[info] from api\n[warning] from result\n"
        "[warning (truncated)] Output truncated to its beginning: "
        "1 lines, 7 bytes dropped\n</harness>"
    )
    ((stored, _),) = stored_facts(session, conversation)
    assert [row.get("code") for row in stored["diagnostics"]] == [
        None,
        None,
        "truncated",
    ]


def test_the_tail_window_goes_to_the_environment_and_a_head_window_does_not(
    session, tmp_path
):
    windows = []

    def tailed(context):
        windows.append(context.output_window)
        context.output("dropped\n")
        context.output("x\ny\n", ShellOutputSkip(8, 1, True))
        return RETAINED_OUTPUT, {}

    def headed(context):
        windows.append(context.output_window)
        return RETAINED_OUTPUT, {}

    tools = [
        tool("tailed", tailed, OutputLimits(max_lines=1, retain="tail", pi=True)),
        tool("headed", headed, OutputLimits(max_lines=1, pi=True)),
    ]
    conversation, rows = run(session, tmp_path, tools, calls=("tailed", "headed"))
    assert completed(rows)
    # The two calls run beside each other, in any order (DE25e).
    assert sorted(windows, key=lambda window: window is None) == [
        ShellOutputWindow(50 * 1024, 1, PERIOD_SECONDS * 1000, PERIOD_BYTES_PER_SECOND),
        None,
    ]
    assert by_call(session, conversation)[0] == (
        "y\n\n<harness>\n[warning (truncated)] Output truncated to its end: "
        "3 lines, 18 bytes dropped\n</harness>"
    )


def test_explicit_text_is_bounded_with_the_diagnostic_and_other_content_kept(
    session, tmp_path
):
    text = "a\nb\nc\nd\n"

    def body(context):
        return text, {"blocks": (ImageContent(PNG, "image/png"), TextContent(text))}

    tools = [tool("big", body, OutputLimits(max_lines=2, retain="tail", pi=True))]
    conversation, rows = run(session, tmp_path, tools, calls=("big",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    notice = (
        "<harness>\n[warning (truncated)] Output truncated to its end: "
        "2 lines, 4 bytes dropped\n</harness>"
    )
    assert result.content.value == "c\nd\n\n" + notice
    assert "[tool output truncated]" not in result.content.value
    assert [type(b).__name__ for b in result.blocks] == [
        "ImageContent",
        "TextContent",
        "TextContent",
    ]
    assert [b.text for b in result.blocks[1:]] == ["c\nd\n", notice]
    ((stored, outcome),) = stored_facts(session, conversation)
    # The stored fact keeps the whole text and the limits with their rule.
    assert outcome.result.content.value == text
    assert stored["limits"]["bound"] == "pi"
    assert project_tool_output(stored, outcome).content.value == result.content.value


def test_the_default_limits_keep_the_beginning(session, tmp_path):
    def body(context):
        for index in range(1, 2501):
            context.output_sink(f"{index}\n")
        return RETAINED_OUTPUT, {}

    conversation, rows = run(session, tmp_path, [tool("lines", body)], calls=("lines",))
    assert completed(rows)
    (text,) = by_call(session, conversation)
    assert text.startswith("1\n2\n")
    assert text.endswith(
        "\n2000\n\n<harness>\n[warning (truncated)] Output truncated to its "
        "beginning: 500 lines, 2500 bytes dropped\n</harness>"
    )


def test_running_output_is_sanitized_and_explicit_content_is_not(session, tmp_path):
    seen = []

    def noisy(context):
        context.output_sink("a\u0007b\r\n")
        seen.append(context.retained_output().text)
        return RETAINED_OUTPUT, {}

    def explicit(context):
        return "c\u001bd", {}

    tools = [tool("noisy", noisy), tool("explicit", explicit)]
    conversation, rows = run(session, tmp_path, tools, calls=("noisy", "explicit"))
    assert completed(rows)
    assert seen == ["ab\n"]
    assert by_call(session, conversation) == ["ab\n", "c\u001bd"]


def test_a_calling_tool_reads_pi_s_bounded_output_without_the_notice(session, tmp_path):
    def body(context):
        return "".join(f"line {n}\n" for n in range(1, 11)), {}

    got = []

    def caller(context):
        result = context.nested_tools.execute("lines", {"x": 2})
        got.append((result.content, result.structured_content))
        return "called", {}

    tools = [
        tool("lines", body, OutputLimits(max_lines=2, pi=True)),
        tool("caller", caller),
    ]
    _conversation, rows = run(session, tmp_path, tools, calls=("caller",))
    assert completed(rows)
    ((content, structured),) = got
    assert structured == "line 1\nline 2\n"
    assert content == (
        "line 1\nline 2\n\n<harness>\n[warning (truncated)] Output truncated to "
        "its beginning: 8 lines, 57 bytes dropped\n</harness>"
    )


def test_native_limits_keep_the_tail_window_and_the_notice(session, tmp_path):
    windows = []

    def body(context):
        windows.append(context.output_window)
        for _ in range(2100):
            context.output_sink("l\n")
        return RETAINED_OUTPUT, {}

    tools = [tool("plain", body, None)]
    conversation, rows = run(session, tmp_path, tools, calls=("plain",))
    assert completed(rows)
    assert windows == [
        ShellOutputWindow(
            50 * 1024, 2000, PERIOD_SECONDS * 1000, PERIOD_BYTES_PER_SECOND
        )
    ]
    assert by_call(session, conversation) == [
        "l\n" * 1999 + "l\n<harness>\n[warning (truncated)] Output truncated to "
        "its end: 100 lines, 201 bytes dropped\n</harness>"
    ]


def test_a_pi_result_projects_the_same_after_a_reopen(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")

    def body(context):
        for _ in range(2100):
            context.output_sink("l\n")
        return RETAINED_OUTPUT, {}

    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        conversation, rows = run(session, tmp_path, [tool("l", body)], calls=("l",))
        assert completed(rows)
        (before,) = by_call(session, conversation)
    finally:
        session.close(timeout=10)
    assert before == (
        "l\n" * 2000 + "\n<harness>\n[warning (truncated)] Output truncated to "
        "its beginning: 100 lines, 200 bytes dropped\n</harness>"
    )
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert by_call(reopened, conversation) == [before]
        ((stored, outcome),) = stored_facts(reopened, conversation)
    finally:
        reopened.close(timeout=10)
    assert stored["limits"] == {**PI.tree()}
    assert project_tool_output(stored, outcome).content.value == before


def test_an_interrupted_head_window_is_kept_without_the_notice(tmp_path, monkeypatch):
    """A Session close cuts a running call whose committed progress holds a
    full head window; after the reopen the unsafe call ends interrupted
    with that window, bounded by Pi's rule (no second cut, no notice), and
    the slot's truncation rebuilt without the kept end (Pi
    ``afterHarnessResult``)."""
    from test_tool_adapters import drain

    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.tool_conversations import DurableToolApi

    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    started = threading.Event()

    def body(context):
        for _ in range(2100):
            context.output_sink("l\n")
        context.report_details({"phase": "running"})
        started.set()
        context.cancel_event.wait(30)
        raise RuntimeError("cut")

    assert DurableToolApi is not None
    tools = [tool("slow", body)]
    session = Session(open_sqlite_storage(path, mode="create"))
    generation, task, snapshot, source = setup(tmp_path, tools, calls=("slow",))
    from generation_support import admit

    conversation, _, _ = admit(session, generation, snapshot)
    scheduler = TaskScheduler(session, [generation, task], agent=source)
    scheduler.open()
    scheduler.resume()
    assert started.wait(20)
    session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        drain(reopened, [generation, task], source)
        (text,) = by_call(reopened, conversation)
    finally:
        reopened.close(timeout=10)
    # Pi rebuilds the slot's truncation without the kept end.
    assert text == "l\n" * 2000 + (
        "\n<harness>\n[warning (truncated)] Output truncated: 100 lines, "
        "200 bytes dropped\nTool execution interrupted; result is uncertain."
        "\n</harness>"
    )


LINES = "i=1; while [ $i -le 3000 ]; do echo line-$i; i=$((i + 1)); done"


class Bash:
    """The durable ``bash`` tool; ``{"x": 1}`` stands for the command."""

    def __init__(self, command):
        self.tool = create_bash_tool()
        self.definition = self.tool.definition
        self.command = command

    def prepare_arguments(self, raw):
        return {"command": self.command}

    def invoke(self, request, context):
        return self.tool.invoke(request, context)


def test_bash_with_its_tail_limits_answers_with_pi_s_retained_tail(session, tmp_path):
    Conversations(session, env=lambda target: LocalExecutionEnv(cwd=str(tmp_path)))
    tools = [
        executable_tool(
            ToolRegistration(
                Bash(LINES + "; exit 7"),
                "fixture.bash",
                "1",
                "unsafe",
                OutputLimits(retain="tail", pi=True),
            )
        )
    ]
    conversation, rows = run(session, tmp_path, tools, calls=("bash",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    text = result.content.value
    assert text.startswith("line-1001\n")
    assert "line-3000\n\n<harness>\n[info (full_output)] Full output: " in text
    assert text.endswith(
        "\n[error (exit_code)] Command exited with code 7\n"
        "[warning (truncated)] Output truncated to its end: 1000 lines, "
        "8893 bytes dropped\n</harness>"
    )
    ((stored, _),) = stored_facts(session, conversation)
    assert [row.get("code") for row in stored["diagnostics"]] == [
        "full_output",
        "exit_code",
        "truncated",
    ]
    assert json.dumps(stored["limits"]) == json.dumps(
        OutputLimits(retain="tail", pi=True).tree()
    )


def test_replace_keeps_a_window_immutable():
    first = window(retain="tail").append("a\n")
    second = first.append("b\n")
    assert first.text == "a\n" and second.text == "a\nb\n"
    assert replace(first) == first


def test_a_raising_tool_s_cut_window_says_so(session, tmp_path):
    """Pi turns a throw into an error result with the retained output and
    its ``truncated`` diagnostic (review round 1)."""

    def body(context):
        for _ in range(2100):
            context.output_sink("l\n")
        raise RuntimeError("boom")

    conversation, rows = run(session, tmp_path, [tool("fails", body)], calls=("fails",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    assert result.content.value == "l\n" * 2000 + (
        "\n<harness>\n[warning (truncated)] Output truncated to its beginning: "
        "100 lines, 200 bytes dropped\nTool failed (invocation_exception).\n</harness>"
    )


def test_a_settled_window_that_then_fails_says_it_once(session, tmp_path):
    """A result that omits its output and is then refused (``invalid_result``)
    keeps the one ``truncated`` row its window reported (review round 2)."""

    class Wrong:
        definition = ToolDefinition("wrong", "wrong", SCHEMA)

        def invoke(self, request, context):
            for _ in range(2100):
                context.output_sink("l\n")
            return ToolExecutionResult(
                request.tool_request_id,
                RETAINED_OUTPUT,
                provider_correlation_id="not-this-call",
            )

    tools = [
        executable_tool(ToolRegistration(Wrong(), "fixture.wrong", "1", "unsafe", PI))
    ]
    conversation, rows = run(session, tmp_path, tools, calls=("wrong",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.content.value == "l\n" * 2000 + (
        "\n<harness>\n[warning (truncated)] Output truncated to its beginning: "
        "100 lines, 200 bytes dropped\nTool failed (invalid_result).\n</harness>"
    )


def test_a_tool_s_own_truncated_code_does_not_hide_the_window_s(session, tmp_path):
    """Review round 3: only the Harness's own row suppresses another."""

    def body(context):
        context.report_diagnostic(severity="info", message="mine", code="truncated")
        for _ in range(2100):
            context.output_sink("l\n")
        raise RuntimeError("boom")

    conversation, rows = run(session, tmp_path, [tool("own", body)], calls=("own",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.content.value == "l\n" * 2000 + (
        "\n<harness>\n[info (truncated)] mine\n[warning (truncated)] Output "
        "truncated to its beginning: 100 lines, 200 bytes dropped\n"
        "Tool failed (invocation_exception).\n</harness>"
    )


def test_a_hook_that_replaces_a_raising_tool_s_output_drops_the_window_row(
    session, tmp_path
):
    """Decision 41 (DE33f review round 3, the test DE33g adds): the window's
    ``truncated`` row says what the retained output dropped, so it goes
    when an ``afterTool`` hook replaces that output, as Pi's ``finalResult``
    reports it only while the hooks keep the output."""

    def body(context):
        for _ in range(2100):
            context.output_sink("l\n")
        raise RuntimeError("boom")

    def replaced(call, result, api, context):
        return ProductContent("replaced by the hook")

    conversation, rows = run(
        session,
        tmp_path,
        [tool("fails", body)],
        calls=("fails",),
        hooks={"afterTool": replaced},
    )
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    assert result.content.value == (
        "replaced by the hook\n<harness>\nTool failed (invocation_exception).\n"
        "</harness>"
    )
