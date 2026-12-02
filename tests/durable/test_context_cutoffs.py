"""Pi 1.5 context derivation at every cutoff across store reopen (P14, DE20).

The Pi capture in ``tests/fixtures/durable/context-cutoffs.expected.json``
comes from ``scripts/durable_reference/cases/context-cutoffs.mts`` on Node
SQLite (pin ``f9a26365``). One root conversation receives interleaved tool
rounds, a ``pi.system`` entry, two edits, a reset, a second system entry and a
compaction summary over three close/reopen stages. Each stage's current view,
the view at every entry after the last reopen and the raw history must match
Pi's, with entry IDs replaced by their labels on both sides. SQLite reopens its
file; Memory keeps its committed image under a fresh Session.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.messages import AgentSystemMessage
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.context import (
    ContextView,
    read_context,
    read_session_context,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/context-cutoffs.expected.json"
)


def user(text: str) -> AgentUserMessage:
    return AgentUserMessage(ProductContent(text))


def assistant(text: str, *calls: str) -> AgentAssistantMessage:
    return AgentAssistantMessage(
        ProductContent(text),
        tool_calls=tuple(
            AgentToolCall(id, f"tool-{id}", ProductContent("{}")) for id in calls
        ),
    )


def tool_result(id: str) -> AgentToolResultMessage:
    return AgentToolResultMessage(
        f"pipy-tool-{id}", f"tool-{id}", ProductContent(f"result {id}"), id, False
    )


def system(**sections: str | None) -> AgentSystemMessage:
    return AgentSystemMessage(sections=tuple(sections.items()))


def describe(message: object) -> str:
    """The driver's ``describe`` for native messages."""

    if isinstance(message, AgentUserMessage):
        return f"user:{message.content.value}"
    if isinstance(message, AgentAssistantMessage):
        calls = ",".join(call.provider_correlation_id for call in message.tool_calls)
        return f"assistant:{message.content.value}:calls={calls}"
    if isinstance(message, AgentToolResultMessage):
        details = message.details
        reason = details.get("reason") if isinstance(details, Mapping) else None
        return (
            f"result:{message.provider_correlation_id}:{message.tool_name}:"
            f"{'error' if message.is_error else 'ok'}:{message.content.value}"
            + ("" if reason is None else f":{reason}")
        )
    assert isinstance(message, AgentSystemMessage)
    return "system:" + ",".join(
        f"{name}={'-' if value is None else value}" for name, value in message.sections
    )


class Host:
    """One store reopened by successive Session owners."""

    def __init__(
        self, backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.backend, self.path = backend, str(tmp_path / "context.sqlite")
        self.memory = MemoryStorage()
        # Replacement owners over the retained last committed Memory image.
        monkeypatch.setattr(self.memory, "close", lambda: None)
        self.opened = 0
        self.labels: dict[int, str] = {}
        self.ids: dict[str, int] = {}
        self.storage: Any = None
        self.session: Session | None = None
        self.cid = 0

    def open(self) -> None:
        if self.backend == "memory":
            self.storage = self.memory
        else:
            self.storage = open_sqlite_storage(
                self.path, mode="open" if self.opened else "create"
            )
        self.session = Session(self.storage)
        if not self.opened:
            self.cid = self.session.commit(
                lambda tx: tx.create_conversation({"kind": "ownerless"})
            ).id
        self.opened += 1

    def close(self) -> None:
        assert self.session is not None
        self.session.close()
        if self.backend != "memory":
            self.storage.close()
        self.session = None

    def append(self, name: str, draft: dict[str, Any]) -> int:
        assert self.session is not None
        entry = self.session.commit(lambda tx: tx.append_entry(self.cid, draft))
        self.labels[entry.id] = name
        self.ids[name] = entry.id
        return entry.id

    def message(self, name: str, message: object, kind: str) -> int:
        return self.append(name, {"kind": kind, "model": [encode_canonical(message)]})

    def observe(self, view: ContextView) -> dict[str, Any]:
        return {
            "head": None if view.head is None else self.labels[view.head.id],
            "entries": [self.labels[entry.id] for entry in view.entries],
            "contributions": [
                [describe(m) for m in part] for part in view.contributions
            ],
            "messages": [describe(m) for m in view.messages],
        }

    def current(self, at: int | None = None) -> dict[str, Any]:
        assert self.session is not None
        return self.observe(read_session_context(self.session, self.cid, at))


def run(
    backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    host = Host(backend, tmp_path, monkeypatch)
    current: dict[str, Any] = {}

    # Stage 1: two tool rounds, the second cut short by a user message.
    host.open()
    for name, message, kind in (
        ("one", user("one"), "pi.user"),
        ("system", system(preamble="P", style="terse"), "pi.system"),
        ("round1", assistant("round 1", "a", "b"), "pi.assistant"),
        ("resultB", tool_result("b"), "pi.tool-result"),
        ("steer", user("steer"), "pi.user"),
        ("resultA", tool_result("a"), "pi.tool-result"),
        ("round2", assistant("round 2", "c"), "pi.assistant"),
        ("cut", user("cut short"), "pi.user"),
    ):
        host.message(name, message, kind)
    current["stage1"] = host.current()
    host.close()

    # Stage 2: the late result, an edit replacing "steer" and one omitting "cut".
    host.open()
    host.message("resultC", tool_result("c"), "pi.tool-result")
    host.append(
        "editSteer",
        {
            "kind": "edit",
            "edits": [
                {
                    "target": host.ids["steer"],
                    "action": "replace",
                    "messages": [encode_canonical(user("steer v2"))],
                }
            ],
        },
    )
    host.append(
        "omitCut",
        {"kind": "edit", "edits": [{"target": host.ids["cut"], "action": "omit"}]},
    )
    current["stage2"] = host.current()
    host.close()

    # Stage 3: a reset, a second system entry, a summary heading round 2, a tail.
    host.open()
    host.append(
        "reset",
        {"kind": "reset", "head": "self", "model": [encode_canonical(user("again"))]},
    )
    host.message("system2", system(preamble="P2", style=None), "pi.system")
    host.append(
        "summary",
        {
            "kind": "summary",
            "head": host.ids["round2"],
            "model": [encode_canonical(user("summary"))],
        },
    )
    host.message("tail", user("tail"), "pi.user")
    current["stage3"] = host.current()
    host.close()

    # After the last reopen: the context at every entry and the raw history.
    host.open()
    cutoffs = {name: host.current(id) for name, id in host.ids.items()}
    assert host.current() == current["stage3"]
    # A plain Storage read of the reopened store agrees with the Session line.
    for name, id in host.ids.items():
        assert host.observe(read_context(host.storage, host.cid, id)) == cutoffs[name]
    page = host.storage.scan_entries(EntryQuery({"conversationId": host.cid}), 1000)
    assert page.next is None
    history = [host.labels[entry.id] for entry in reversed(page.items)]
    host.close()
    return {"current": current, "cutoffs": cutoffs, "history": history}


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_context_at_every_cutoff_matches_pi(
    backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = json.loads(FIXTURE.read_text())
    observed = run(backend, tmp_path, monkeypatch)
    assert observed["history"] == expected["history"]
    assert observed["current"] == expected["current"]
    assert list(observed["cutoffs"]) == list(expected["cutoffs"])
    for name, view in expected["cutoffs"].items():
        assert observed["cutoffs"][name] == view, name
