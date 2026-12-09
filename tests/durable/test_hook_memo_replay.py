"""Pi 1.5 hook composition and memo replay across host death.

The Pi capture in ``tests/fixtures/durable/hook-memo-replay.expected.json``
comes from ``scripts/durable_reference/cases/hook-memo-replay.mts`` on Node
SQLite. Extensions ``a`` and ``b`` hook ``pi.tool`` and ``pi.generation``.
The first host dies inside ``b``'s ``afterTool`` after its first-writer memo
and before the commit that stores the result; the second host replays the
hooks. Native host death is a failed Session, as in the other recovery
comparisons: SQLite reopens its file, Memory keeps its last committed image.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from generation_support import admit, agent_of
from report_routes import (
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_de17_generation import cut
from test_tool_boundaries import isolated, run_idle
from test_tool_hooks import hooked, model, results
from tool_support import CountedWire, counts

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/hook-memo-replay.expected.json"
)


class Hosts:
    """Hook extensions whose behaviour depends on the current host."""

    def __init__(self) -> None:
        self.host = 0
        self.log: list[list[str]] = [[], []]
        self.reports: list[list[Any]] = []
        self.dying = threading.Event()
        self.gate = threading.Event()

    def say(self, line: str) -> None:
        self.log[self.host].append(line)

    def extensions(self) -> tuple[Extension[Any], Extension[Any]]:
        def a_before_tool(call: Any, api: Any, context: Any) -> Any:
            self.say(f"a:beforeTool x={call.arguments['x']}")
            return {"arguments": {"x": 2}}

        def a_after_tool(call: Any, result: Any, api: Any, context: Any) -> Any:
            self.say(f"a:afterTool {null(call.code)}")
            raise RuntimeError("a broke")

        def a_request(request: Any, api: Any, context: Any) -> None:
            self.say("a:beforeProviderRequest")

        def b_before_tool(call: Any, api: Any, context: Any) -> None:
            self.say(f"b:beforeTool x={call.arguments['x']}")

        async def b_after_tool(call: Any, result: Any, api: Any, context: Any) -> Any:
            candidate = "first" if self.host == 0 else "second"
            winner = await api.memo("decision", candidate)
            self.say(f"b:afterTool {null(call.code)} {winner}")
            if self.host == 0:
                self.dying.set()
                # Host death: the Session fails while the hook still runs, so
                # the commit that would store its result is refused.
                while not self.gate.is_set():
                    await asyncio.sleep(0.01)
            return ProductContent(f"{winner}: {result.content.value}")

        def b_request(request: Any, api: Any, context: Any) -> None:
            self.say("b:beforeProviderRequest")
            raise RuntimeError("b request")

        a: Extension[Any] = Extension(
            "a",
            hooks=(
                Hook(
                    "pi.tool", {"beforeTool": a_before_tool, "afterTool": a_after_tool}
                ),
                Hook("pi.generation", {"beforeProviderRequest": a_request}),
            ),
        )
        b: Extension[Any] = Extension(
            "b",
            hooks=(
                Hook(
                    "pi.tool", {"beforeTool": b_before_tool, "afterTool": b_after_tool}
                ),
                Hook("pi.generation", {"beforeProviderRequest": b_request}),
            ),
        )
        return a, b


def null(code: str | None) -> str:
    return "null" if code is None else code


def observe(backend: str, replay: str, root: Path) -> dict[str, Any]:
    memory = MemoryStorage()
    memory.close = lambda: None  # type: ignore[method-assign]
    path = str(root / "session.sqlite")
    hosts = Hosts()
    wire = CountedWire(root, ("keyed",))

    def open_host(mode: str) -> tuple[Session, Any, Any, Any]:
        reports: list[tuple[str, str]] = []
        generation, tool, snapshot = hooked(
            root,
            *hosts.extensions(),
            replay=replay,
            reports=reports,
            wire=wire,
        )
        store = memory if backend == "memory" else open_sqlite_storage(path, mode=mode)
        hosts.reports = reports  # type: ignore[assignment]
        return Session(store, on_report=route), generation, tool, snapshot

    session, generation, tool, snapshot = open_host("create")
    conversation, _, _ = admit(session, generation, snapshot)
    scheduler = TaskScheduler(session, [generation, tool], agent=agent_of([generation]))
    scheduler.open()
    scheduler.resume()
    assert hosts.dying.wait(10), (scheduler.inspect(), session.failure)
    first = {
        "log": list(hosts.log[0]),
        "reports": [list(each) for each in hosts.reports],
        "runs": counts(root)["calls"],
        "providerCalls": counts(root)["providers"],
    }
    cut(session, release=hosts.gate)

    hosts.host = 1
    session, generation, tool, _ = open_host("open")
    try:
        scheduler = run_idle(session, [generation, tool])
        (row,) = [
            r.to_tree()
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == "pi.generation"
        ]
        (entry,) = results(session, conversation)
    finally:
        session.close(timeout=10)
    message = model(entry)
    # An executed call stores its output; an interrupted one a receipt that
    # names its ending, which Pi records as the diagnostic code.
    receipt = entry["data"].get("nativeToolReceipt")
    codes = [] if receipt is None else [receipt["nativeToolOutput"]["ending"]]
    outcome = row["state"].get("outcome", {}).get("status")
    second = {
        "log": hosts.log[1],
        "reports": [list(each) for each in hosts.reports],
        "runs": counts(root)["calls"],
        "providerCalls": counts(root)["providers"],
        # Narrower than Pi: this native rig admits no submission, so the
        # completed generation stands for Pi's settled `done` submission.
        "status": "done" if outcome == "completed" else row["state"],
        "result": {
            "prefix": message.content.value.split(": ")[0],
            "isError": message.is_error,
            "codes": codes,
        },
    }
    return {"replay": replay, "first": first, "second": second}


@pytest.mark.parametrize("replay", ["unsafe", "safe"])
@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_hooks_compose_and_replay_with_the_memo_like_pi(
    backend: str, replay: str, tmp_path: Path, monkeypatch: Any
) -> None:
    isolated(monkeypatch, tmp_path)
    observed = observe(backend, replay, tmp_path)
    expected = {each["replay"]: each for each in json.loads(FIXTURE.read_text())}
    assert observed == expected[replay]
