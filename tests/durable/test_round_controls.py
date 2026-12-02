"""DE25b2: a tool result's ``add_tools`` and ``handoff`` controls (U42).

Pi 1.5.0 (f9a26365) ``generation.ts`` ``finishToolRound`` with
``ToolControl.addTools``/``handoff`` and the tests ``harness-tools``
("applies addTools ...") , ``harness-inbox`` ("continues the run in a new
context when a tool requests a handoff"), ``harness-turn-limit`` ("writes a
handoff's reset before ending") and ``harness-after-run`` ("the run's last
entry ... its handoff's reset"), over Memory and SQLite: ``add_tools`` of
every result loads tools for the conversation's agent in call order; the
last handoff in call order writes a ``pi.reset`` entry whose user message
starts a new context, and the run continues there (or ends there when the
round terminates or reaches the turn limit).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_after_run import Probe
from test_round_settlement import assistants, completed_with, install_after_run
from test_tool_execution import KeyedTool
from test_tool_rounds import (
    NAMES,
    Rig,
    entries,
    record,
    session_fixture,  # noqa: F401 - the Memory/SQLite fixture
)

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentToolResultMessage, AgentUserMessage
from pipy_harness.native.durable.agent import AGENT_DOC, AgentChange
from pipy_harness.native.durable.canonical_codec import (
    CanonicalCodecError,
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.tools.base import ToolExecutionResult


class Controlled(KeyedTool):
    """A tool whose result carries the given controls."""

    def __init__(self, name, calls, **controls):
        super().__init__(name, calls)
        self.controls = controls

    def invoke(self, request, context):
        return replace(super().invoke(request, context), **self.controls)


def rig_with(tmp_path, rounds, controls: dict[str, dict[str, Any]], **kwargs) -> Rig:
    rig = Rig(tmp_path, rounds, **kwargs)
    for name in NAMES:
        if name in controls:
            rig.ports[name] = Controlled(name, rig.calls, **controls[name])
    rig.tool = define_tool_task(
        {
            name: ToolRegistration(port, "fixture", "1", "safe")
            for name, port in rig.ports.items()
        },
        workspace_root=tmp_path,
    )
    return rig


def wire_tools(wire, index) -> list[str]:
    body = wire.calls[index][1].get("json") or wire.calls[index][1].get("body")
    return [tool["function"]["name"] for tool in body.get("tools", [])]


def wire_messages(wire, index) -> list[tuple[str, str]]:
    body = wire.calls[index][1].get("json") or wire.calls[index][1].get("body")
    return [
        (m["role"], m["content"] if type(m["content"]) is str else "")
        for m in body["messages"]
        if m["role"] != "system"
    ]


def agent_doc(session, conversation) -> Any:
    found = session.snapshot(AGENT_DOC, conversation_id=conversation)
    return None if found is None else found.value.thaw()


def resets(session, conversation) -> list[dict[str, Any]]:
    return [e for e in entries(session, conversation) if e["kind"] == "pi.reset"]


def reset_text(entry) -> str:
    message = decode_canonical(entry["model"][0])
    assert isinstance(message, AgentUserMessage)
    return message.content.value


def test_add_tools_loads_tools_for_the_next_request(session, tmp_path):
    rig = rig_with(tmp_path, (("bash",), ()), {"bash": {"add_tools": ("edit", "read")}})
    conversation, parent = rig.run(session, AgentChange(tools=["read", "bash"]))
    # Appended to the stored tool list, skipping names it holds (Pi addTools).
    assert agent_doc(session, conversation)["tools"] == ["read", "bash", "edit"]
    assert "edit" not in wire_tools(rig.wire, 0)
    assert "edit" in wire_tools(rig.wire, 1)
    completed_with(parent, assistants(session, conversation)[-1])


def test_add_tools_of_every_result_apply_in_call_order_also_when_terminating(
    session, tmp_path
):
    rig = rig_with(
        tmp_path,
        (("read", "bash"), ()),
        {
            "read": {"add_tools": ("edit",), "terminate": True},
            "bash": {"add_tools": ("bash", "edit"), "terminate": True},
        },
    )
    conversation, parent = rig.run(session, AgentChange(tools=["read", "bash"]))
    assert agent_doc(session, conversation)["tools"] == ["read", "bash", "edit"]
    assert len(rig.wire.calls) == 1
    completed_with(parent, assistants(session, conversation)[0])


def test_a_handoff_continues_the_run_in_a_new_context(session, tmp_path):
    rig = rig_with(tmp_path, (("read",), ()), {"read": {"handoff": "continue here"}})
    conversation, parent = rig.run(session)
    (reset,) = resets(session, conversation)
    # A reset: its own head, its user message the handoff text.
    assert reset["head"] == reset["id"]
    assert reset_text(reset) == "continue here"
    found = entries(session, conversation)
    kinds = [e["kind"] for e in found if e["kind"] != "pi.system"]
    assert kinds[-3:] == ["pi.tool-result", "pi.reset", "pi.assistant"]
    # The next request starts at the reset: only the handoff's message.
    assert wire_messages(rig.wire, 1) == [("user", "continue here")]
    completed_with(parent, assistants(session, conversation)[-1])


def test_the_last_handoff_in_call_order_wins(session, tmp_path):
    rig = rig_with(
        tmp_path,
        (("read", "bash"), ()),
        {"read": {"handoff": "first"}, "bash": {"handoff": "second"}},
    )
    conversation, _ = rig.run(session)
    assert [reset_text(e) for e in resets(session, conversation)] == ["second"]
    assert wire_messages(rig.wire, 1) == [("user", "second")]


def test_a_terminated_run_ends_at_its_handoffs_reset(session, tmp_path):
    rig = rig_with(
        tmp_path,
        (("read",), ()),
        {"read": {"handoff": "fresh start", "terminate": True}},
    )
    probe = Probe()
    install_after_run(rig, probe)
    conversation, parent = rig.run(session)
    (reset,) = resets(session, conversation)
    assert len(rig.wire.calls) == 1
    (answer,) = assistants(session, conversation)
    # Pi: the run's last entry is the handoff's reset.
    assert [(run["reason"], run["answer"], run["last"]) for run in probe.asked] == [
        ("terminate", answer["id"], reset["id"])
    ]
    completed_with(parent, answer)


def test_a_handoff_at_the_turn_limit_writes_its_reset_before_ending(session, tmp_path):
    rig = rig_with(tmp_path, (("read",), ()), {"read": {"handoff": "fresh"}})
    conversation, parent = rig.run(session, AgentChange(max_turns=1))
    assert [reset_text(e) for e in resets(session, conversation)] == ["fresh"]
    assert len(rig.wire.calls) == 1
    completed_with(parent, assistants(session, conversation)[0])


def test_a_generation_without_an_agent_applies_a_handoff(session, tmp_path):
    from generation_support import admit, definition
    from test_tool_boundaries import MultiRound, run_idle

    calls: list[Any] = []
    port = Controlled("read", calls, handoff="again", add_tools=("x",))
    wire = MultiRound((("read",), ()))
    generation = definition(tmp_path, wire)
    tool = define_tool_task(
        {"read": ToolRegistration(port, "fixture", "1", "safe")},
        workspace_root=tmp_path,
    )
    rig = Rig(tmp_path, ((),))
    conversation, _, task = admit(
        session,
        generation,
        replace(rig.seed, request=replace(rig.seed.request)),
    )
    scheduler = run_idle(session, [generation, tool])
    assert [reset_text(e) for e in resets(session, conversation)] == ["again"]
    assert wire_messages(wire, 1) == [("user", "again")]
    # Without an agent nothing reads add_tools: no agent document is written.
    assert agent_doc(session, conversation) is None
    assert record(scheduler, task)["state"]["outcome"]["status"] == "completed"


def test_controls_are_stored_only_when_set():
    plain = AgentToolResultMessage("pipy-tool-x", "t", ProductContent("c"), "call:0")
    encoded = encode_canonical(plain)
    assert "add_tools" not in str(encoded) and "handoff" not in str(encoded)
    controlled = replace(plain, add_tools=("a", "b"), handoff="h")
    decoded = decode_canonical(encode_canonical(controlled))
    assert (decoded.add_tools, decoded.handoff) == (("a", "b"), "h")


@pytest.mark.parametrize("key", ["add_tools", "handoff"])
def test_an_explicit_empty_control_is_not_canonical(key):
    controlled = AgentToolResultMessage(
        "pipy-tool-x", "t", ProductContent("c"), "call:0", add_tools=("a",), handoff="h"
    )
    tree = encode_canonical(controlled)
    root = tree["nodes"][0]
    child = tree["nodes"][root["children"][root["keys"].index(key)]]
    # The codec omits an unset control; an explicit empty one is refused.
    if key == "add_tools":
        child["children"] = []
    else:
        child.clear()
        child.update({"tag": "scalar", "value": None})
    with pytest.raises(CanonicalCodecError):
        decode_canonical(tree)


@pytest.mark.parametrize(
    "controls",
    [{"add_tools": ["x"]}, {"add_tools": ("",)}, {"handoff": 1}],
)
def test_controls_are_validated(controls):
    with pytest.raises(ValueError):
        ToolExecutionResult("pipy-tool-x", "out", **controls)
    with pytest.raises(ValueError):
        AgentToolResultMessage(
            "pipy-tool-x", "t", ProductContent("c"), "call:0", **controls
        )


CHILD = r"""
import os, signal, sys, threading
sys.path[:0] = [{tests!r}]
from pathlib import Path
from test_round_controls import kill_before_settle
kill_before_settle(Path({root!r}), {db!r})
"""


def kill_before_settle(root: Path, db: str) -> None:
    """Run the round; SIGKILL when the generation would settle it."""
    import importlib

    generation = importlib.import_module("pipy_harness.native.durable.generation")
    original = generation.prepare_settlement

    async def killed(*args):
        os.kill(os.getpid(), signal.SIGKILL)
        import threading

        threading.Event().wait()
        return await original(*args)

    setattr(generation, "prepare_settlement", killed)
    rig = control_rig(root)
    session = Session(open_sqlite_storage(db, mode="open"))
    try:
        from test_tool_boundaries import run_idle

        run_idle(session, [rig.generation, rig.tool])
    finally:
        session.close(timeout=10)


def control_rig(root):
    return rig_with(
        root,
        (("read", "bash"), ()),
        {"read": {"add_tools": ("edit",)}, "bash": {"handoff": "resume here"}},
    )


def test_a_kill_before_the_round_settles_applies_its_controls_once(
    tmp_path, monkeypatch
):
    from test_tool_boundaries import isolated, run_idle

    isolated(monkeypatch, tmp_path)
    db = str(tmp_path / "session.sqlite")
    rig = control_rig(tmp_path)
    session = Session(open_sqlite_storage(db, mode="create"))
    try:
        conversation, task = rig.admit(session, AgentChange(tools=["read", "bash"]))
    finally:
        session.close(timeout=10)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD.format(tests=str(Path(__file__).parent), root=str(tmp_path), db=db),
        ],
        env={**os.environ},
        timeout=60,
        capture_output=True,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()[-2000:]
    session = Session(open_sqlite_storage(db, mode="open"))
    try:
        assert resets(session, conversation) == []
        rig = control_rig(tmp_path)
        rig.wire.rounds = ((),)
        scheduler = run_idle(session, [rig.generation, rig.tool])
        completed_with(record(scheduler, task), assistants(session, conversation)[-1])
        # Applied once, by the settling commit after the reopen.
        assert [reset_text(e) for e in resets(session, conversation)] == ["resume here"]
        assert agent_doc(session, conversation)["tools"] == ["read", "bash", "edit"]
        assert rig.calls == []  # no call ran again
        assert wire_messages(rig.wire, 0) == [("user", "resume here")]
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("terminate", [False, True])
def test_a_product_run_continues_or_ends_at_its_handoff(tmp_path, terminate):
    """A product run: the handoff's reset is committed context the completed
    projection reads, and the run settles done."""
    import asyncio

    from test_product_session import profile, tools
    from tool_support import CountedWire, Keyed, counts

    from pipy_harness.sdk import create_durable_product_session

    class HandingOff(Keyed):
        def invoke(self, request, context):
            result = super().invoke(request, context)
            return replace(result, handoff="carry on", terminate=terminate)

    class FirstOnly(CountedWire):
        # After the handoff the context holds no tool result: answer then.
        def post_json(self, url, **kwargs):
            response = super().post_json(url, **kwargs)
            self.names = ()
            return response

    registry = tools(tmp_path, port_type=HandingOff)
    wire = FirstOnly(tmp_path, ("keyed",))

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as product:
            admission = await product.submit("input")
            result = await product.resume()
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
            settled = await product.submission_status(admission.submission_id)
            assert settled.to_tree()["status"] == "done"
            texts = [m.decode().content.value for m in result.completed.messages]
            assert "carry on" in texts
            assert counts(tmp_path)["providers"] == (1 if terminate else 2)

    asyncio.run(asyncio.wait_for(scenario(), 15))


def test_a_handoff_is_bounded_as_the_user_message_it_becomes():
    from pipy_harness.native.agent._validation import HANDOFF_MAX_LENGTH
    from pipy_harness.native.agent.messages import AgentUserMessage

    assert HANDOFF_MAX_LENGTH == AgentUserMessage.CONTENT_MAX_LENGTH
    ToolExecutionResult("pipy-tool-x", "out", handoff="x" * HANDOFF_MAX_LENGTH)
    with pytest.raises(ValueError):
        ToolExecutionResult(
            "pipy-tool-x", "out", handoff="x" * (HANDOFF_MAX_LENGTH + 1)
        )
    with pytest.raises(ValueError):
        AgentToolResultMessage(
            "pipy-tool-x",
            "t",
            ProductContent("c"),
            "call:0",
            handoff="x" * (HANDOFF_MAX_LENGTH + 1),
        )


def test_an_oversized_handoff_fails_the_call_and_the_run_goes_on(session, tmp_path):
    from pipy_harness.native.agent._validation import HANDOFF_MAX_LENGTH

    class Oversized(KeyedTool):
        def invoke(self, request, context):
            return replace(
                super().invoke(request, context),
                handoff="x" * (HANDOFF_MAX_LENGTH + 1),
            )

    rig = Rig(tmp_path, (("read",), ()))
    rig.ports["read"] = Oversized("read", rig.calls)
    rig.tool = define_tool_task(
        {
            name: ToolRegistration(port, "fixture", "1", "safe")
            for name, port in rig.ports.items()
        },
        workspace_root=tmp_path,
    )
    conversation, parent = rig.run(session)
    assert resets(session, conversation) == []
    ((_, message),) = [
        (e, decode_canonical(e["model"][0]))
        for e in entries(session, conversation)
        if e["kind"] == "pi.tool-result"
    ]
    assert message.is_error and message.handoff is None
    completed_with(parent, assistants(session, conversation)[-1])
