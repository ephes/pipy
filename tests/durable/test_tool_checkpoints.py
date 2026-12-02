"""DE24a: the model-issued tool call's final-argument checkpoint.

Pi 1.5.0 ``tool.ts`` (pin ``f9a26365``): the ``call`` phase repairs
(``prepareArguments``), validates, runs ``beforeTool`` and validates again,
then commits the final arguments as the intent; the ``execute`` phase, which
only recovery reaches, runs from that intent without repairing again or
running ``beforeTool`` again. A result the Harness writes itself
(``invalid_arguments``, ``blocked``, ``interrupted``, ``restart_limit``)
keeps no structured output after the ``afterTool`` hooks
(``afterHarnessResult``, bridge U45).
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from test_tool_boundaries import isolated, run_idle
from test_tool_hooks import hooked, model, results, run, session_fixture, tool_hooks
from tool_support import counts

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT, ProductContent
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage

__all__ = ["session_fixture"]

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import admit, agent_of
from test_tool_hooks import hooked, tool_hooks
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def replace_args(call, api, context):
    with open(root / "hook-effects.txt", "a") as effects:
        effects.write("before child\n")
    return {"arguments": {"x": 7}}

def at(connection):
    rows = [sqlite._decode(r[0]) for r in connection.execute("SELECT record FROM tasks")]
    tool = next((r for r in rows if r["kind"] == "pi.tool"), None)
    if tool is not None and tool["state"].get("checkpoint", {}).get("phase") == "execute":
        os.kill(os.getpid(), signal.SIGKILL)
        # Stay in the commit hook until the kernel delivers the signal.
        threading.Event().wait(30)
        raise AssertionError("SIGKILL was not delivered")

sqlite._after_commit = at
generation, tool, snapshot = hooked(
    root, tool_hooks(beforeTool=replace_args), replay=sys.argv[3]
)
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, generation, snapshot)
scheduler = TaskScheduler(session, [generation, tool], agent=agent_of([generation]))
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the intent was not committed")
"""


def cut_after_intent(root, replay):
    """A real process killed right after the intent commit, whose
    ``beforeTool`` replaced the arguments with ``{"x": 7}``."""
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(root), replay],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        rows = [_decode(row[0]) for row in db.execute("SELECT record FROM tasks")]
    (tool,) = [r for r in rows if r["kind"] == "pi.tool"]
    intent = tool["state"]["checkpoint"]["intent"]
    # The stored final arguments are the hook's, validated, not repaired again.
    assert intent["arguments"] == {"x": 7}
    assert counts(root)["calls"] == 0


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_execute_recovery_runs_the_stored_final_arguments_without_before_tool(
    tmp_path, monkeypatch, replay
):
    isolated(monkeypatch, tmp_path)
    cut_after_intent(tmp_path, replay)
    effects = tmp_path / "hook-effects.txt"
    assert effects.read_text() == "before child\n"
    prepared = counts(tmp_path)["prepares"]
    after = []

    def again(call, api, context):
        with open(effects, "a") as out:
            out.write("before parent\n")
        return {"arguments": {"x": 99}}

    def observe(call, result, api, context):
        after.append((call.code, call.arguments))

    generation, tool, _ = hooked(
        tmp_path, tool_hooks(beforeTool=again, afterTool=observe), replay=replay
    )
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        scheduler = run_idle(session, [generation, tool])
        conversation = next(
            r.to_tree()["conversationId"]
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == "pi.generation"
        )
        (entry,) = results(session, conversation)
    finally:
        session.close(timeout=10)
    # beforeTool and the repair ran once, in the call phase before the cut.
    assert effects.read_text() == "before child\n"
    assert counts(tmp_path)["prepares"] == prepared
    with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db:
        args = [json.loads(r[0]) for r in db.execute("SELECT args FROM calls")]
    if replay == "safe":
        # The safe call runs again with the stored final arguments.
        assert args == [{"x": 7}]
        assert after == [(None, {"x": 7})]
        assert model(entry).is_error is False
    else:
        # The unsafe call never runs again; afterTool sees the intent's arguments.
        assert args == []
        assert after == [("interrupted", {"x": 7})]
        assert model(entry).is_error is True


@pytest.mark.parametrize("code", ["blocked", "invalid_arguments"])
def test_a_harness_result_keeps_no_structured_output_after_the_hooks(
    session, tmp_path, code
):
    seen = []

    def before(call, api, context):
        if code == "blocked":
            return {"block": "no"}
        return {"arguments": {"x": "not a number"}}

    def converts(call, result, api, context):
        seen.append(call.code)
        # A hook turns the Harness's error result into a success with a value.
        return AgentToolResultTransform(
            ProductContent("converted"), structured_content={"a": 1}, is_error=False
        )

    conversation, record, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=before, afterTool=converts),
    )
    assert seen == [code]
    assert record["state"]["outcome"]["status"] == "completed"
    (entry,) = results(session, conversation)
    message = model(entry)
    assert message.content.value == "converted"
    assert message.is_error is False
    assert message.structured_content is NO_STRUCTURED_CONTENT
    assert counts(tmp_path)["calls"] == 0


def test_an_executed_result_keeps_the_hooks_structured_output(session, tmp_path):
    def converts(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent("converted"), structured_content={"a": 1}
        )

    # The tool declares an output schema the value matches (DE24d).
    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks("a", afterTool=converts),
        output={"type": "object"},
    )
    (entry,) = results(session, conversation)
    assert model(entry).structured_content == {"a": 1}


def test_an_interrupted_result_keeps_no_structured_output(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    cut_after_intent(tmp_path, "unsafe")

    def converts(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent("converted"), structured_content={"a": 1}
        )

    generation, tool, _ = hooked(
        tmp_path, tool_hooks(afterTool=converts), replay="unsafe"
    )
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        scheduler = run_idle(session, [generation, tool])
        conversation = next(
            r.to_tree()["conversationId"]
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == "pi.generation"
        )
        (entry,) = results(session, conversation)
    finally:
        session.close(timeout=10)
    stored = model(entry)
    assert stored.is_error is True
    assert stored.structured_content is NO_STRUCTURED_CONTENT


def test_a_harness_result_takes_a_hook_change_whose_structured_output_is_unstorable(
    session, tmp_path
):
    def converts(call, result, api, context):
        # The structured content is outside the durable JSON domain; it is
        # dropped anyway, so the text and status change still apply.
        return AgentToolResultTransform(
            ProductContent("converted"),
            structured_content={"id": 2**53 + 1},
            is_error=False,
        )

    seen = []

    def observe(call, result, api, context):
        # Later hooks see the value although the stored output cannot hold it.
        seen.append((result.content.value, result.structured_content))

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=lambda *_: {"block": "no"}, afterTool=converts),
        tool_hooks("b", afterTool=observe),
    )
    assert seen == [("converted", {"id": 2**53 + 1})]
    (entry,) = results(session, conversation)
    message = model(entry)
    assert message.content.value == "converted"
    assert message.is_error is False
    assert message.structured_content is NO_STRUCTURED_CONTENT


def test_later_hooks_see_the_structured_output_of_earlier_ones(session, tmp_path):
    def first(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent("fallback"), structured_content={"v": "rendered"}
        )

    def second(call, result, api, context):
        # Renders the value the first hook added (Pi keeps it through the
        # chain and drops it only from the stored Harness result).
        value = result.structured_content
        if type(value) is dict and "v" in value:
            return AgentToolResultTransform(
                ProductContent(value["v"]), structured_content=value, is_error=False
            )
        return None

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=lambda *_: {"block": "no"}, afterTool=first),
        tool_hooks("b", afterTool=second),
    )
    (entry,) = results(session, conversation)
    message = model(entry)
    assert message.content.value == "rendered"
    assert message.is_error is False
    assert message.structured_content is NO_STRUCTURED_CONTENT


def test_a_later_hook_renders_an_unstorable_value_of_an_earlier_one(session, tmp_path):
    def first(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent("fallback"), structured_content={"id": 2**53 + 1}
        )

    def second(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent(str(result.structured_content["id"])), is_error=False
        )

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=lambda *_: {"block": "no"}, afterTool=first),
        tool_hooks("b", afterTool=second),
    )
    (entry,) = results(session, conversation)
    assert model(entry).content.value == str(2**53 + 1)


def test_a_hook_cannot_change_an_accepted_value_by_mutation(session, tmp_path):
    returned = {"v": "a"}

    def first(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent("fallback"), structured_content=returned
        )

    def middle(call, result, api, context):
        # The first hook's own object, changed after it was returned.
        returned["v"] = "mutated"

    def last(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent(result.structured_content["v"]), is_error=False
        )

    conversation, _, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=lambda *_: {"block": "no"}, afterTool=first),
        tool_hooks("b", afterTool=middle),
        tool_hooks("c", afterTool=last),
    )
    (entry,) = results(session, conversation)
    assert model(entry).content.value == "a"
