"""DE29i: Pi 1.5 compaction traces against the native product (P30/P18/P19).

The Pi capture in ``tests/fixtures/durable/harness-compaction.expected.json``
comes from ``scripts/durable_reference/cases/harness-compaction.mts`` (Pi
durable 1.5.0, pin ``f9a26365``): manual compaction through
``Conversation.compact()`` in the scenarios of Pi's
``harness-compaction.test.ts`` (idle placement with instructions, nothing
to compact, a retried summarization, a failed one and the summary after it,
a second compaction over the first summary, an overflow compaction that
retries the same attempt, a blocking and a background threshold
compaction). Pi gives the same trace on MemoryStorage, on
Node SQLite and on Node SQLite closed and reopened before every step.

Native drives the same steps through the product session: ``submit()`` and
``resume()`` for a turn, ``compact()`` for a compaction, its ``settings``
getter for a policy change; on Memory and SQLite, each with and without a
close and reopen of the product before every step. The trace holds every
entry (kind, head as a position, ``reason``, role and text of each message,
error answers marked), every summarization request (system prompt and the
serialized prompt), every generation request (its non-system messages),
each compaction's outcome, and after each step the live compaction status
and failure and the usage ledger. Every answer of both wires carries 20
input and 10 output tokens, an error answer none, so the ledger counts
answers. Declared differences (``_masked``), each with its owner:

- ``pi.system`` entries: Pi's Harness appends the conversation's system
  baseline before a request (an empty agent included); the product session
  runs without an agent and appends none (DE29g decision 3, DE42). They are
  dropped from the Pi entries, and heads are positions after the drop.
- A non-retryable summarizer error's text: Pi's faux answer carries its
  ``errorMessage``; the native OpenAI adapter gives its sanitized HTTP
  status text (no response body reaches a durable record, DE17). Both are
  ``Summarization failed: <error>``; the comparison keeps the prefix.
- ``pi.usage`` field spelling: native stores ``cache_read``,
  ``cache_write`` and ``total_tokens`` where Pi stores ``cacheRead``,
  ``cacheWrite`` and ``totalTokens`` (and a ``settlements`` ledger, DE18).
  The trace compares the values; the stored spelling stays open under P19.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from compaction_task_support import MANUAL, error
from test_compaction_overflow import ENABLED, overflow
from test_initial_submission_identity import stores  # noqa: F401
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.compaction import SUMMARIZATION_SYSTEM_PROMPT
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.inspection_read import entries, peek_document
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.submissions import LIVE
from pipy_harness.native.http import JsonResponse

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/harness-compaction.expected.json"
)
RETRY = {"enabled": True, "maxRetries": 2, "baseDelayMs": 1}
# Thresholds for the 128000-token window: blocking above 500 estimated
# tokens; background above 500, below blocking at 2000.
BLOCKING = {**ENABLED, "reserveTokens": 127_500}
BACKGROUND = {**ENABLED, "reserveTokens": 126_000, "backgroundTokens": 1500}
USAGE = {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}
FAILED = "Summarization failed: "


def text(label: str, tokens: int) -> str:
    """Pi ``text``: about ``tokens`` estimated tokens, starting with ``label``."""

    return f"{label} {'x' * max(0, tokens * 4 - len(label) - 1)}"


def short(value: str) -> str:
    """Long filler runs as ``<xN>``, as the capture writes them."""

    return re.sub(r"x{10,}", lambda run: f"<x{len(run.group())}>", value)


def _content(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return content if isinstance(content, str) else ""


class Trace:
    def __init__(self) -> None:
        self.summary_requests: list[dict[str, str]] = []
        self.agent_requests: list[list[list[str]]] = []
        self.outcomes: list[Any] = []
        self.live: list[Any] = []
        self.usage: list[Any] = []


class Wire:
    """One OpenAI-compatible wire for the profile: summarization requests
    (the summarization system prompt) answer from ``summaries``, every
    other request from ``agent``. An answer is a text, an ``error`` HTTP
    response or a raised exception."""

    def __init__(self, trace: Trace) -> None:
        self.trace = trace
        self.agent: list[Any] = []
        self.summaries: list[Any] = []

    def post_json(self, url: str, **kwargs: Any) -> JsonResponse:
        messages = kwargs["body"]["messages"]
        if messages and messages[0].get("content") == SUMMARIZATION_SYSTEM_PROMPT:
            self.trace.summary_requests.append(
                {
                    "system": messages[0]["content"],
                    "prompt": short(_content(messages[1])),
                }
            )
            answer = self.summaries.pop(0)
        else:
            self.trace.agent_requests.append(
                [
                    [m["role"], short(_content(m))]
                    for m in messages
                    if m["role"] != "system"
                ]
            )
            answer = self.agent.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, JsonResponse):
            return answer
        return JsonResponse(
            200,
            {
                "choices": [{"message": {"content": answer}, "finish_reason": "stop"}],
                "usage": USAGE,
            },
        )


class Chat:
    def __init__(self, path: Path, wire: Wire) -> None:
        self.path = path
        self.wire = wire
        self.policy: dict[str, Any] = dict(MANUAL)
        self.product: Any = None

    def settings(self) -> HarnessSettings:
        return HarnessSettings(compaction=dict(self.policy), retry=RETRY)

    async def open(self, *, create: bool) -> None:
        factory = (
            api.create_durable_product_session
            if create
            else api.open_durable_product_session
        )
        self.product = await factory(
            self.path,
            workspace=self.path.parent,
            profile=profile(self.path.parent, self.wire),
            tools={},
            settings=self.settings,
        )

    async def read(self, reader: Callable[[Any, int], Any]) -> Any:
        p = self.product

        def call() -> Any:
            return reader(p._session._owner.storage, p._conversation_id)

        return await p._read(call)


Step = Callable[[Chat], Any]


def turn(user: str, *replies: Any) -> Step:
    async def step(chat: Chat) -> None:
        chat.wire.agent.extend(replies)
        await chat.product.submit(user)
        result = await chat.product.resume()
        assert result.inspection.outcome == "completed"

    return step


def compact(*summaries: Any, instructions: str | None = None) -> Step:
    async def step(chat: Chat) -> None:
        chat.wire.summaries.extend(summaries)
        result = await chat.product.compact(instructions)

        def row(storage: Any, _: int) -> Any:
            page = storage.scan_tasks(TaskQuery({}), 100)
            [found] = [r.to_tree() for r in page.items if r.id == result.task_id]
            return found["state"]["outcome"]

        chat.wire.trace.outcomes.append(outcome_tree(await chat.read(row)))

    return step


def policy(value: dict[str, Any]) -> Step:
    async def step(chat: Chat) -> None:
        chat.policy = dict(value)

    return step


def outcome_tree(outcome: dict[str, Any]) -> dict[str, Any]:
    if outcome["status"] == "completed":
        return {"status": "completed", "result": sorted(outcome.get("result") or {})}
    error_ = outcome.get("error") or {}
    return {
        "status": outcome["status"],
        "reason": (error_.get("detail") or {}).get("reason"),
        "message": error_.get("message"),
    }


def live_tree(value: dict[str, Any] | None) -> dict[str, Any]:
    value = value or {}
    tree: dict[str, Any] = {
        "compactions": [s["trigger"] for s in (value.get("compactions") or {}).values()]
    }
    if "compactionFailure" in value:
        tree["compactionFailure"] = value["compactionFailure"]["error"]
    return tree


def _message_tree(arena: Any) -> list[str]:
    message = decode_canonical(arena)
    role = {"AgentUserMessage": "user", "AgentAssistantMessage": "assistant"}.get(
        type(message).__name__, type(message).__name__
    )
    body = message.content.value  # type: ignore[attr-defined]
    tree = [role, short(body)]
    if getattr(message, "stop_reason", None) == "error":
        tree.append("error")
    return tree


def entries_tree(storage: Any, cid: int) -> list[dict[str, Any]]:
    records = sorted(entries(storage, cid).items())
    index = {eid: position for position, (eid, _) in enumerate(records)}
    result = []
    for _, record in records:
        tree: dict[str, Any] = record.to_tree()
        item: dict[str, Any] = {"kind": tree["kind"]}
        if tree.get("head") is not None:
            item["head"] = index[tree["head"]]
        reason = (tree.get("data") or {}).get("reason")
        if reason is not None:
            item["reason"] = reason
        item["texts"] = [_message_tree(arena) for arena in tree.get("model", [])]
        result.append(item)
    return result


async def observe(chat: Chat) -> None:
    def read(storage: Any, cid: int) -> tuple[Any, Any]:
        live = peek_document(storage, LIVE, cid)
        usage = peek_document(storage, USAGE_DOC, cid)
        return (
            None if live is None else live["value"],
            {} if usage is None else usage["value"]["models"],
        )

    live, models = await chat.read(read)
    chat.wire.trace.live.append(live_tree(live))
    chat.wire.trace.usage.append(
        [[u["input"], u["output"], u["total_tokens"]] for u in models.values()]
    )


def overflowing() -> Step:
    """A turn whose first answer overflows: the compaction summarizes and
    the same attempt is retried."""

    async def step(chat: Chat) -> None:
        chat.wire.summaries.append("SUMMARY")
        await turn(text("u4", 100), overflow(OVERFLOW), "fits")(chat)

    return step


def large() -> Step:
    """A turn with an input of about 686 estimated tokens: above the
    threshold of the policy set before it. A product ``resume()`` returns
    once the background compaction its run started is terminal (DE29e
    decision 5); Pi's capture waits for it."""

    async def step(chat: Chat) -> None:
        chat.wire.summaries.append("SUMMARY")
        await turn(text("u4", 600), "fits")(chat)

    return step


HISTORY = [turn(text(f"u{n}", 100), text(f"a{n}", 100)) for n in ("1", "2", "3")]
OVERFLOW = "prompt is too long: 213462 tokens > 200000 maximum"
SCENARIOS: dict[str, list[Step]] = {
    "manual": [
        *HISTORY,
        compact("SUMMARY", instructions="focus on files"),
        turn("next", "done"),
    ],
    "nothing": [turn("u1", "a1"), compact()],
    "retried": [*HISTORY, compact(error(503, "overloaded"), "SUMMARY")],
    "failed": [*HISTORY, compact(error(400, "bad request")), compact("SUMMARY")],
    "second": [
        *HISTORY,
        compact("FIRST"),
        turn(text("u4", 100), text("a4", 100)),
        turn(text("u5", 100), text("a5", 100)),
        compact("SECOND"),
    ],
    "overflow": [*HISTORY, policy(ENABLED), overflowing()],
    "blocking": [*HISTORY, policy(BLOCKING), large()],
    "background": [*HISTORY, policy(BACKGROUND), large()],
}


async def run(path: Path, steps: list[Step], reopen: bool) -> dict[str, Any]:
    trace = Trace()
    chat = Chat(path, Wire(trace))
    await chat.open(create=True)
    try:
        for step in steps:
            if reopen:
                await chat.product.close()
                await chat.open(create=False)
            await step(chat)
            await observe(chat)
        found = await chat.read(entries_tree)
    finally:
        await chat.product.close()
    return {
        "entries": found,
        "summaryRequests": trace.summary_requests,
        "agentRequests": trace.agent_requests,
        "outcomes": trace.outcomes,
        "live": trace.live,
        "usage": trace.usage,
    }


def _masked(expected: dict[str, Any]) -> dict[str, Any]:
    """The Pi trace with the declared differences applied."""

    trace = json.loads(json.dumps(expected))
    kept = [e for e in trace["entries"] if e["kind"] != "pi.system"]
    position = {
        old: new
        for new, old in enumerate(
            i for i, e in enumerate(trace["entries"]) if e["kind"] != "pi.system"
        )
    }
    for item in kept:
        if "head" in item:
            item["head"] = position[item["head"]]
    trace["entries"] = kept
    return trace


def _error_prefix(trace: dict[str, Any]) -> dict[str, Any]:
    def cut(value: Any) -> Any:
        if isinstance(value, str) and value.startswith(FAILED):
            return FAILED + "<error>"
        return value

    for outcome in trace["outcomes"]:
        if "message" in outcome:
            outcome["message"] = cut(outcome["message"])
    for live in trace["live"]:
        if "compactionFailure" in live:
            live["compactionFailure"] = cut(live["compactionFailure"])
    return trace


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))


@pytest.mark.parametrize("reopen", [False, True], ids=["open", "reopen"])
@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_native_product_compaction_matches_pi(
    tmp_path: Path,
    stores: Any,  # noqa: F811
    scenario: str,
    reopen: bool,
) -> None:
    expected = json.loads(FIXTURE.read_text())[scenario]
    native = asyncio.run(
        asyncio.wait_for(
            run(tmp_path / "session.sqlite", SCENARIOS[scenario], reopen), 60
        )
    )
    assert _error_prefix(native) == _error_prefix(_masked(expected))
