"""DE43c5: configuration through ``pipy durable rpc`` and SIGKILL around the
``configure`` commit.

RPC's configuration commands take the ordinary arguments and errors and
call the product's ``configure`` while a run executes and while idle;
``get_state`` reports the effective configuration. The cuts (SQLite, the
hook blocks after the kill) fall on both sides of the commit that stores
``followUpMode: all`` while a run holds two follow-ups, through RPC and the
sync SDK: before it the next process places them one at a time, after it
both at once.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import SPEC, Wire
from test_durable_rpc import Client, TextWire, profile
from test_sync_product_session import texts

from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import (
    DurableProviderProfile,
    create_durable_sync_session,
    open_durable_product_session,
)

OTHER = replace(SPEC, model_id="gpt-other", display_name="Other")


class Models:
    """A model source of two fixture models on one wire."""

    def __init__(self, root, wire):
        self.root, self.wire = root, wire

    def profile(self, provider, model):
        spec = {"gpt-test": SPEC, "gpt-other": OTHER}.get(model)
        if provider != "openai" or spec is None:
            return None
        return DurableProviderProfile(
            spec,
            auth_path=self.root / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=self.wire,
        )

    def available(self):
        return [("openai", "gpt-test"), ("openai", "gpt-other")]


def ok(rpc, rid, command, data=None, *, null=False):
    expected = {"id": rid, "type": "response", "command": command, "success": True}
    if data is not None or null:
        expected["data"] = data
    assert rpc.response(rid) == expected


def refused(rpc, rid, command, error):
    assert rpc.response(rid) == {
        "id": rid,
        "type": "response",
        "command": command,
        "success": False,
        "error": error,
    }


def test_rpc_settings_while_running_and_idle(tmp_path):
    wire = TextWire()
    wire.release.clear()
    rpc = Client(tmp_path, wire)
    try:
        rpc.send({"id": "s0", "type": "get_state"})
        state = rpc.response("s0")["data"]
        assert (
            state["steeringMode"],
            state["followUpMode"],
            state["thinkingLevel"],
            state["autoCompactionEnabled"],
            state["model"],
        ) == (
            "one-at-a-time",
            "one-at-a-time",
            "off",
            False,
            {"provider": "openai", "id": "gpt-test"},
        )
        rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
        assert rpc.response("p")["success"]
        assert wire.entered.wait(10)
        for rid, word in (("a", "ALPHA"), ("b", "BETA")):
            rpc.send({"id": rid, "type": "follow_up", "message": word})
            assert rpc.response(rid)["success"]
        # While the run executes.
        rpc.send({"id": "f", "type": "set_follow_up_mode", "mode": "all"})
        ok(rpc, "f", "set_follow_up_mode")
        rpc.send({"id": "s1", "type": "get_state"})
        assert rpc.response("s1")["data"]["followUpMode"] == "all"
        wire.release.set()
        # The run and its successor (the two follow-ups) each end.
        rpc.until(lambda r: r.get("type") == "agent_end")
        rpc.until(lambda r: r.get("type") == "agent_end")
        rpc.send({"id": "m", "type": "get_messages"})
        messages = rpc.response("m")["data"]["messages"]
        # Both follow-ups reached one request: one answer for them.
        assert [m["role"] for m in messages] == [
            "user",
            "assistant",
            "user",
            "user",
            "assistant",
        ]
        # Idle.
        for rid, command in (
            ("st", {"type": "set_steering_mode", "mode": "all"}),
            ("ac", {"type": "set_auto_compaction", "enabled": True}),
            ("ar", {"type": "set_auto_retry", "enabled": False}),
        ):
            rpc.send({"id": rid, **command})
            ok(rpc, rid, command["type"])
        rpc.send({"id": "t", "type": "set_thinking_level", "level": "high"})
        written = rpc.until(lambda r: r.get("type") == "thinking_level_changed")
        assert written[-2:] == [
            {
                "id": "t",
                "type": "response",
                "command": "set_thinking_level",
                "success": True,
            },
            {"type": "thinking_level_changed", "level": "high"},
        ]
        # A model without reasoning has nothing to cycle.
        rpc.send({"id": "c", "type": "cycle_thinking_level"})
        ok(rpc, "c", "cycle_thinking_level", None, null=True)
        rpc.send({"id": "s2", "type": "get_state"})
        state = rpc.response("s2")["data"]
        assert (
            state["steeringMode"],
            state["followUpMode"],
            state["thinkingLevel"],
            state["autoCompactionEnabled"],
        ) == ("all", "all", "high", True)
        # The ordinary argument errors, before any write.
        for rid, command, error in (
            ("e1", {"type": "set_steering_mode", "mode": "x"}, "invalid steering mode"),
            ("e2", {"type": "set_follow_up_mode"}, "invalid follow-up mode"),
            (
                "e3",
                {"type": "set_auto_compaction", "enabled": 1},
                "enabled must be a boolean",
            ),
            (
                "e4",
                {"type": "set_auto_retry", "enabled": "no"},
                "set_auto_retry requires an exact boolean enabled",
            ),
            (
                "e5",
                {"type": "set_thinking_level", "level": "x"},
                "unknown thinking level: x",
            ),
            (
                "e6",
                {"type": "set_model", "provider": "openai"},
                "unknown provider/model",
            ),
        ):
            rpc.send({"id": rid, **command})
            refused(rpc, rid, command["type"], error)
        # Without a model source nothing is known and nothing cycles.
        rpc.send(
            {
                "id": "e7",
                "type": "set_model",
                "provider": "openai",
                "modelId": "gpt-other",
            }
        )
        refused(rpc, "e7", "set_model", "unknown provider/model")
        rpc.send({"id": "cm", "type": "cycle_model"})
        ok(rpc, "cm", "cycle_model", None, null=True)
    finally:
        wire.release.set()
        assert rpc.close() == 0
    assert len(wire.calls) == 2
    assert not rpc.errors.read_text()

    async def reopened():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            return await product.configuration()

    configured = asyncio.run(asyncio.wait_for(reopened(), 30))
    assert (
        configured.steering_mode,
        configured.follow_up_mode,
        configured.thinking,
        configured.auto_compaction,
        configured.auto_retry,
    ) == ("all", "all", "high", True, False)


class ThinkingModels(Models):
    """The fixture models with the startup's ``--thinking high`` (each
    profile's own level): ``gpt-test`` without reasoning, ``gpt-other``
    with it."""

    def profile(self, provider, model):
        spec = {
            "gpt-test": SPEC,
            "gpt-other": replace(OTHER, reasoning=True),
        }.get(model)
        if provider != "openai" or spec is None:
            return None
        return DurableProviderProfile(
            spec,
            auth_path=self.root / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=self.wire,
            thinking="high",
        )


def test_rpc_set_model_carries_the_clamped_thinking_level(tmp_path):
    """Pi ``setModel`` re-applies the current level clamped to the new
    model: from the non-reasoning start (``off``) a switch to a reasoning
    model carries ``off``, not that profile's own ``high`` (DE44zh review
    round 2)."""
    wire = TextWire()
    rpc = Client(tmp_path, wire, models=ThinkingModels(tmp_path, wire))
    try:
        rpc.send({"id": "s0", "type": "get_state"})
        assert rpc.response("s0")["data"]["thinkingLevel"] == "off"
        rpc.send(
            {
                "id": "m",
                "type": "set_model",
                "provider": "openai",
                "modelId": "gpt-other",
            }
        )
        assert rpc.response("m")["success"]
        rpc.send({"id": "s1", "type": "get_state"})
        state = rpc.response("s1")["data"]
        assert state["model"]["id"] == "gpt-other"
        assert state["thinkingLevel"] == "off"
    finally:
        rpc.close()


def test_rpc_set_model_and_cycle_model(tmp_path):
    wire = TextWire()
    rpc = Client(tmp_path, wire, models=Models(tmp_path, wire))
    try:
        rpc.send(
            {
                "id": "m1",
                "type": "set_model",
                "provider": "openai",
                "modelId": "gpt-other",
            }
        )
        ok(rpc, "m1", "set_model", {"provider": "openai", "id": "gpt-other"})
        rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
        assert rpc.response("p")["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert wire.calls[-1][1]["body"]["model"] == "gpt-other"
        rpc.send({"id": "c", "type": "cycle_model"})
        ok(
            rpc,
            "c",
            "cycle_model",
            {
                "model": {"provider": "openai", "id": "gpt-test"},
                "thinkingLevel": "off",
                "isScoped": False,
            },
        )
        rpc.send({"id": "s", "type": "get_state"})
        assert rpc.response("s")["data"]["model"] == {
            "provider": "openai",
            "id": "gpt-test",
        }
        rpc.send(
            {"id": "u", "type": "set_model", "provider": "openai", "modelId": "nope"}
        )
        refused(rpc, "u", "set_model", "unknown provider/model")
        # While a run executes the model stays: ``busy``.
        wire.release.clear()
        rpc.send({"id": "q", "type": "prompt", "message": "AGAIN"})
        assert rpc.response("q")["success"]
        assert wire.entered.wait(10)
        rpc.send(
            {
                "id": "b",
                "type": "set_model",
                "provider": "openai",
                "modelId": "gpt-other",
            }
        )
        refused(rpc, "b", "set_model", "busy")
        rpc.send({"id": "bc", "type": "cycle_model"})
        refused(rpc, "bc", "cycle_model", "busy")
        wire.release.set()
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert wire.calls[-1][1]["body"]["model"] == "gpt-test"
    finally:
        wire.release.set()
        assert rpc.close() == 0
    assert not rpc.errors.read_text()


def arm_settings_cut(cut):
    def stop(db):
        if not db.execute(
            "SELECT COUNT(*) FROM documents WHERE kind='\"pipy.product.settings\"'"
        ).fetchone()[0]:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

    setattr(sqlite, "_" + cut + "_commit", stop)


def exercise_configure(root, surface, cut):
    """Admit ``first``, block its provider request, queue two follow-ups and
    store ``followUpMode: all``; the armed hook kills the process at that
    commit."""
    wire = Wire()
    wire.release.clear()
    if surface == "rpc":
        rpc = Client(root, wire)
        rpc.send({"id": "p", "type": "prompt", "message": "first"})
        assert rpc.response("p")["success"]
        assert wire.entered.wait(10)
        for rid, text in (("a", "a"), ("b", "b")):
            rpc.send({"id": rid, "type": "follow_up", "message": text})
            assert rpc.response(rid)["success"]
        arm_settings_cut(cut)
        rpc.send({"id": "x", "type": "set_follow_up_mode", "mode": "all"})
        threading.Event().wait(20)
        raise AssertionError("the configure commit was not cut")
    with create_durable_sync_session(
        root / "product.sqlite",
        workspace=root,
        profile=profile(root, wire),
        tools={},
    ) as session:
        session.submit("first")
        runner = threading.Thread(target=session.resume, daemon=True)
        runner.start()
        assert wire.entered.wait(10)
        session.follow_up("a")
        session.follow_up("b")
        arm_settings_cut(cut)
        session.configure(follow_up_mode="all")
        raise AssertionError("the configure commit was not cut")


@pytest.mark.parametrize("surface", ["rpc", "sync"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_sigkill_at_the_configure_commit(tmp_path, surface, cut):
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_product_configure_modes import exercise_configure
exercise_configure(Path(sys.argv[2]), *sys.argv[3:])
""",
            str(Path(__file__).parent),
            str(tmp_path),
            surface,
            cut,
        ],
        timeout=60,
        check=False,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert child.returncode == -signal.SIGKILL

    async def recover():
        wire = Wire()
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
        ) as product:
            configured = await product.configuration()
            result = await product.resume()
            assert result.inspection.outcome == "completed"
            if cut == "after":
                assert configured.follow_up_mode == "all"
                assert texts(result.completed) == ["first", "done", "a", "b", "done"]
                assert len(wire.calls) == 2
            else:
                assert configured.follow_up_mode == "one-at-a-time"
                assert texts(result.completed) == [
                    "first",
                    "done",
                    "a",
                    "done",
                    "b",
                    "done",
                ]
                assert len(wire.calls) == 3

    asyncio.run(asyncio.wait_for(recover(), 30))
