"""DE24e2d: Harness results as Pi diagnostics.

Pi durable 1.5.0 (pin ``f9a26365``) ``harness/tool.ts`` ``harnessError``,
``afterHarnessResult``, ``nestedResult`` and ``appendToolResult``, and
``generation.ts``'s abort: a result the Harness writes itself
(``tool_unavailable``, ``invalid_arguments``, ``blocked``, ``aborted``) has
no output and one ``error`` diagnostic with its code. The model reads it in
a ``<harness>`` block after the (empty) output; a nested caller gets it with
its code. Native renders the code in the block (``[error (<code>)]``, as for
every diagnostic since DE13b); Pi renders ``[error]`` (a declared
difference, see ``test_tool_callers_structured.py``).

Real generations and tool tasks over Memory and SQLite; the SQLite
transcript is read again after a reopen.
"""

from __future__ import annotations

import re

from generation_support import admit
from test_tool_adapters import SCHEMA, drain, ext, setup, tool_results
from test_tool_boundaries import run_idle
from test_tool_hooks import (
    model,
    results,
    run,
    sent_results,
    session_fixture,
    tool_hooks,
)
from test_tool_rounds import Rig
from tool_support import Keyed, counts

from pipy_harness.native.agent.content import (
    NO_STRUCTURED_CONTENT,
    ProductContent,
)
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.messages import AgentToolCall
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.durable.agent import AgentChange
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_progress_values import DIAGNOSTIC_CHARACTERS
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

__all__ = ["session_fixture"]


def block(code: str, message: str) -> str:
    return f"<harness>\n[error ({code})] {message}\n</harness>"


def stored(entry) -> dict:
    """The stored native tool output of a result entry."""
    data = entry["data"]
    receipt = data.get("nativeToolReceipt")
    return (receipt or data)["nativeToolOutput"]


def outcome_text(output) -> str:
    from pipy_harness.native.durable.tool_values import read_native_tool_output

    return read_native_tool_output(output)[1].result.content.value


def is_sqlite(tmp_path) -> bool:
    return (tmp_path / "session.sqlite").exists()


def reread(session, tmp_path, conversation):
    """The SQLite transcript read again from a fresh Session."""
    session.close(timeout=10)
    again = Session(open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open"))
    try:
        return [(model(e), stored(e)) for e in results(again, conversation)]
    finally:
        again.close(timeout=10)


# -- model-issued calls -----------------------------------------------------------


def test_a_blocked_call_is_an_empty_output_with_a_coded_diagnostic(session, tmp_path):
    seen = []

    def observe(call, result, api, context):
        seen.append(
            (
                call.code,
                call.message,
                result.content.value,
                result.is_error,
                result.details,
            )
        )

    conversation, record, _ = run(
        session,
        tmp_path,
        tool_hooks(beforeTool=lambda *_: {"block": "no"}, afterTool=observe),
    )
    assert record["state"]["outcome"]["status"] == "completed"
    (entry,) = results(session, conversation)
    message = model(entry)
    assert message.content.value == block("blocked", "Tool call blocked: no")
    assert message.is_error is True
    assert message.details is NO_TOOL_DETAILS
    output = stored(entry)
    assert output["version"] == 2 and output["ending"] == "completed"
    assert output["diagnostics"] == [
        {"severity": "error", "message": "Tool call blocked: no", "code": "blocked"}
    ]
    assert outcome_text(output) == ""
    # afterTool sees Pi's shape: no output, the code and the message.
    assert seen == [("blocked", "Tool call blocked: no", "", True, NO_TOOL_DETAILS)]
    # The model reads the block.
    assert [m["content"] for m in sent_results(tmp_path)] == [
        block("blocked", "Tool call blocked: no")
    ]
    assert counts(tmp_path)["calls"] == 0
    if is_sqlite(tmp_path):
        ((again, again_output),) = reread(session, tmp_path, conversation)
        assert again.content.value == message.content.value
        assert again_output == output


def test_invalid_arguments_are_an_empty_output_with_a_coded_diagnostic(
    session, tmp_path
):
    seen = []

    def observe(call, result, api, context):
        seen.append((call.code, call.message, result.content.value))

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks(
            beforeTool=lambda *_: {"arguments": {"x": "two"}}, afterTool=observe
        ),
    )
    (entry,) = results(session, conversation)
    text = model(entry).content.value
    found = re.fullmatch(
        r"<harness>\n\[error \(invalid_arguments\)\] (.+)\n</harness>", text, re.S
    )
    assert found is not None, text
    assert seen == [("invalid_arguments", found.group(1), "")]
    assert stored(entry)["diagnostics"][0]["code"] == "invalid_arguments"
    assert outcome_text(stored(entry)) == ""
    assert counts(tmp_path)["calls"] == 0


def test_an_unoffered_call_is_an_empty_output_with_a_coded_diagnostic(
    session, tmp_path
):
    rig = Rig(tmp_path, (("bash", "read"), ()))
    conversation, parent = rig.run(session, AgentChange(model_tools=["read"]))
    assert parent["state"]["outcome"]["status"] == "completed", parent
    from test_tool_rounds import results as round_results
    from test_tool_rounds import sent

    (bash, bash_message), (_, read_message) = round_results(session, conversation)
    unavailable = block("tool_unavailable", "Tool bash is not available")
    assert bash_message.content.value == unavailable
    assert bash_message.is_error is True
    assert stored(bash)["diagnostics"] == [
        {
            "severity": "error",
            "message": "Tool bash is not available",
            "code": "tool_unavailable",
        }
    ]
    assert rig.after[0] == ("bash", "tool_unavailable", "")
    assert [content for _, content in sent(rig.wire, 1)] == [
        unavailable,
        "actual:read",
    ]


def test_a_hook_that_keeps_the_error_keeps_the_diagnostic(session, tmp_path):
    def note(call, result, api, context):
        return ProductContent("see policy")

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks(beforeTool=lambda *_: {"block": "no"}, afterTool=note),
    )
    (entry,) = results(session, conversation)
    message = model(entry)
    assert message.is_error is True
    assert message.content.value == "see policy\n" + block(
        "blocked", "Tool call blocked: no"
    )


def test_a_hook_that_makes_a_success_drops_the_diagnostic(session, tmp_path):
    def converts(call, result, api, context):
        return AgentToolResultTransform(ProductContent("converted"), is_error=False)

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks(beforeTool=lambda *_: {"block": "no"}, afterTool=converts),
    )
    (entry,) = results(session, conversation)
    message = model(entry)
    assert (message.content.value, message.is_error) == ("converted", False)
    assert stored(entry)["version"] == 1


def test_a_later_error_after_a_success_keeps_no_diagnostic(session, tmp_path):
    """Once a hook made the result a success, a later hook's error is its
    own: the Harness's diagnostic does not come back (review round 1), and
    hooks after the success see no message, while ``code`` still names the
    Harness's result (review round 2)."""
    seen = []

    def converts(call, result, api, context):
        seen.append(("a", call.code, call.message))
        return AgentToolResultTransform(ProductContent("converted"), is_error=False)

    def fails(call, result, api, context):
        seen.append(("b", call.code, call.message))
        return AgentToolResultTransform(ProductContent("own error"), is_error=True)

    def observe(call, result, api, context):
        seen.append(("c", call.code, call.message))

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=lambda *_: {"block": "no"}, afterTool=converts),
        tool_hooks("b", afterTool=fails),
        tool_hooks("c", afterTool=observe),
    )
    assert seen == [
        ("a", "blocked", "Tool call blocked: no"),
        ("b", "blocked", None),
        ("c", "blocked", None),
    ]
    (entry,) = results(session, conversation)
    message = model(entry)
    assert (message.content.value, message.is_error) == ("own error", True)
    assert stored(entry)["version"] == 1


def test_a_long_block_reason_is_shortened_to_the_diagnostic_budget(session, tmp_path):
    seen = []

    def observe(call, result, api, context):
        seen.append(call.message)

    conversation, record, _ = run(
        session,
        tmp_path,
        tool_hooks(beforeTool=lambda *_: {"block": "r" * 70_000}, afterTool=observe),
    )
    assert record["state"]["outcome"]["status"] == "completed"
    (entry,) = results(session, conversation)
    (diagnostic,) = stored(entry)["diagnostics"]
    text = diagnostic["message"]
    assert text.startswith("Tool call blocked: rrr") and text.endswith("…")
    assert len(text) + len("blocked") <= DIAGNOSTIC_CHARACTERS
    assert seen == [text]
    assert model(entry).content.value == block("blocked", text)


def test_a_long_argument_error_is_shortened_to_the_diagnostic_budget(
    session, tmp_path, monkeypatch
):
    """A ``prepare_arguments`` error beyond the output bound settles as
    ``invalid_arguments`` with its message shortened to the diagnostic
    budget, as a long block reason does (review round 1 after the rebase)."""
    from pipy_harness.native.tools.base import ToolArgumentError

    def refuse(self, arguments):
        raise ToolArgumentError("keyed", "r" * 70_000, qualified=False)

    monkeypatch.setattr(Keyed, "prepare_arguments", refuse, raising=False)
    seen = []

    def observe(call, result, api, context):
        seen.append((call.code, call.message))

    conversation, record, _ = run(session, tmp_path, tool_hooks(afterTool=observe))
    assert record["state"]["outcome"]["status"] == "completed"
    (entry,) = results(session, conversation)
    (diagnostic,) = stored(entry)["diagnostics"]
    text = diagnostic["message"]
    assert diagnostic["code"] == "invalid_arguments"
    assert text.startswith("rrr") and text.endswith("…")
    assert len(text) + len("invalid_arguments") <= DIAGNOSTIC_CHARACTERS
    assert seen == [("invalid_arguments", text)]
    assert model(entry).content.value == block("invalid_arguments", text)
    assert outcome_text(stored(entry)) == ""
    assert counts(tmp_path)["calls"] == 0


# -- nested calls -----------------------------------------------------------------


class Caller:
    """Calls ``(name, arguments)`` as nested calls and keeps what it got."""

    def __init__(self, calls, received):
        self.calls, self.received = calls, received
        self.definition = ToolDefinition("probe", "probe", SCHEMA)

    def invoke(self, request, context):
        for name, arguments in self.calls:
            result = context.nested_tools.execute(name, arguments)
            self.received.append(
                (name, result.is_error, result.content, result.structured_content)
            )
        return ToolExecutionResult(
            request.tool_request_id,
            "probed",
            provider_correlation_id=request.provider_correlation_id,
        )


def test_a_nested_caller_gets_each_harness_result_with_its_code(session, tmp_path):
    received: list = []

    def before(call, api, context):
        if call.parent is not None and call.name == "guarded":
            return {"block": "nested"}
        return None

    tools = [
        ext(Keyed(tmp_path, "keyed")),
        ext(Keyed(tmp_path, "guarded")),
        ext(Keyed(tmp_path, "hidden"), callers=("model",)),
        ext(
            Caller(
                (
                    ("hidden", {}),
                    ("keyed", {"x": "two"}),
                    ("guarded", {"x": 1}),
                    ("keyed", {"x": 1}),
                ),
                received,
            )
        ),
    ]
    generation, tool, snapshot, source = setup(
        tmp_path, tools, hooks={"beforeTool": before}
    )
    conversation, _, _ = admit(session, generation, snapshot)
    drain(session, [generation, tool], source)
    codes = [
        re.findall(r"\[error \(([a-z_]+)\)\]", content) for _, _, content, _ in received
    ]
    assert codes == [["tool_unavailable"], ["invalid_arguments"], ["blocked"], []]
    assert [r[1] for r in received] == [True, True, True, False]
    assert received[0][2] == block("tool_unavailable", "Tool hidden is not available")
    assert received[2][2] == block("blocked", "Tool call blocked: nested")
    # A Harness result gives a nested caller no value (Pi ``nestedResult``).
    assert [r[3] is NO_STRUCTURED_CONTENT for r in received[:3]] == [True] * 3
    (result,) = tool_results(session, conversation)
    assert result.content.value == "probed"


# -- aborted ----------------------------------------------------------------------


def _call(name: str) -> AgentToolCall:
    return AgentToolCall("call:" + name, name, ProductContent("{}"))


def test_unstarted_calls_of_an_aborted_round_are_harness_results():
    from pipy_harness.native.durable.tool_rounds import unstarted_result

    aborted = unstarted_result(_call("bash"), {})
    assert aborted.content.value == block("aborted", "Tool bash was aborted")
    assert (aborted.is_error, aborted.details) == (True, {"code": "aborted"})
    unoffered = unstarted_result(_call("edit"), {"unoffered": True})
    assert unoffered.content.value == block(
        "tool_unavailable", "Tool edit is not available"
    )
    assert unoffered.details == {"code": "tool_unavailable"}


def test_an_aborted_call_without_a_result_is_an_aborted_harness_result():
    """Pi's tool ``abort`` handler: ``Tool <name> was aborted``. A call that
    may have run, or that ended otherwise, keeps native's text (DE24e2d
    covers the four Harness codes)."""
    from pipy_harness.native.durable.tool_rounds import ended_result

    aborted = ended_result(_call("bash"), {"status": "aborted"})
    assert aborted.content.value == block("aborted", "Tool bash was aborted")
    assert aborted.details == {"code": "aborted"}
    uncertain = ended_result(
        _call("bash"), {"status": "aborted", "reason": "interrupted"}
    )
    assert uncertain.details == {"code": "interrupted"}
    assert "<harness>" not in uncertain.content.value
    faulted = ended_result(_call("bash"), {"status": "faulted"})
    assert faulted.content.value == "Tool call ended without a result"
    assert faulted.details == {"code": "faulted"}


def test_an_abort_writes_harness_results_for_calls_never_started(
    session, tmp_path, monkeypatch
):
    import asyncio

    from test_tool_rounds import record, tool_rows
    from test_tool_rounds import results as round_results

    from pipy_harness.native.durable import generation
    from pipy_harness.native.durable.generation import _close_aborted_round
    from pipy_harness.native.durable.scheduler import TaskTx

    async def stopped(tx, frame):
        held = frame.to_tree()
        held["phase"] = "blocked"
        return {"status": "pending", "checkpoint": held}

    monkeypatch.setattr(generation, "start_next", stopped)
    rig = Rig(tmp_path, (("read", "bash", "edit"), ()), sequential=("read",))
    conversation, task = rig.admit(session, AgentChange(model_tools=["read", "bash"]))
    scheduler = run_idle(session, [rig.generation, rig.tool])
    assert record(scheduler, task)["state"]["checkpoint"]["phase"] == "blocked"
    assert len(tool_rows(scheduler)) == 1

    async def close(tx):
        current = {**(await tx.task(task)).to_tree(), "abortRequested": True}
        await _close_aborted_round(TaskTx(tx, conversation, task), current)

    asyncio.run(session.acommit(close))
    tail = [m.content.value for _, m in round_results(session, conversation)][-2:]
    assert tail == [
        block("aborted", "Tool bash was aborted"),
        block("tool_unavailable", "Tool edit is not available"),
    ]
