"""Shared DE29b fixtures: a stored history, a summarizer wire and a tracker."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar

from generation_support import HOLD_SECONDS, SPEC

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.content import TextContent
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction_task import define_compaction
from pipy_harness.native.durable.completed_values import document as stored
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.http import JsonResponse

T = TypeVar("T")

# Pi ``MANUAL``: small thresholds, no automatic compaction.
MANUAL = {
    "enabled": False,
    "reserveTokens": 1000,
    "keepRecentTokens": 150,
    "backgroundTokens": 0,
}
USAGE = {
    "prompt_tokens": 20,
    "completion_tokens": 10,
    "total_tokens": 30,
}


def text(label: str, tokens: int) -> str:
    """Pi ``text``: about ``tokens`` estimated tokens, starting with ``label``."""

    return f"{label} {'x' * max(0, tokens * 4 - len(label) - 1)}"


def turns(session: Session, cid: int, *labels: str) -> None:
    for label in labels:
        for message in (
            AgentUserMessage(ProductContent(text(f"u{label}", 100))),
            AgentAssistantMessage.from_blocks([TextContent(text(f"a{label}", 100))]),
        ):
            draft = message_entry(message)

            def append(tx: Any, draft: dict[str, Any] = draft) -> Any:
                return tx.append_entry(cid, draft)

            session.commit(append)


def conversation(session: Session, *labels: str) -> int:
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    turns(session, cid, *labels)
    return cid


class Summarizer:
    """An OpenAI-compatible wire answering summary requests in order.

    ``effects`` (a path) appends each request durably, for a child process
    the parent counts after a SIGKILL; ``on_request`` runs after it. An
    answer that is a ``JsonResponse`` (an HTTP error) is returned as it is.
    """

    def __init__(
        self,
        *answers: dict[str, Any] | JsonResponse,
        effects: Path | None = None,
        on_request: Callable[[], None] | None = None,
    ) -> None:
        self.answers: list[Any] = list(answers) or [{"content": "SUMMARY"}]
        self.calls: list[dict[str, Any]] = []
        self.effects = effects
        self.on_request = on_request
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def post_json(self, url: str, **kwargs: Any) -> JsonResponse:
        self.calls.append(kwargs)
        if self.effects is not None:
            with self.effects.open("a") as log:
                log.write(json.dumps("request") + "\n")
                log.flush()
                os.fsync(log.fileno())
        self.entered.set()
        if self.on_request is not None:
            self.on_request()
        assert self.release.wait(HOLD_SECONDS)
        message = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if type(message) is JsonResponse:
            return message
        message = dict(message)
        finish = message.pop(
            "finish_reason", "tool_calls" if "tool_calls" in message else "stop"
        )
        return JsonResponse(
            200,
            {
                "choices": [{"message": message, "finish_reason": finish}],
                "usage": USAGE,
            },
        )


def abort_at_the_wire(
    session: Session,
    task_id: int,
    wire: Summarizer,
    abort: Callable[[], Awaitable[T]],
) -> T:
    """Run ``abort`` while ``wire`` holds the task's request.

    An abort joins the physical end of the run, so the wire must answer once
    the mark is committed; the answer then arrives too late and is dropped."""

    def marked() -> bool:
        record = session.commit(lambda tx: tx.task(task_id))
        assert record is not None
        return bool(record.to_tree()["abortRequested"])

    async def run() -> T:
        aborting = asyncio.ensure_future(abort())
        while not await asyncio.to_thread(marked):
            assert not aborting.done(), "the abort ended without a mark"
            await asyncio.sleep(0.01)
        assert not aborting.done(), "the abort did not join the running request"
        wire.release.set()
        return await aborting

    return asyncio.run(run())


class Both:
    """A product profile's one wire (DE29h): summary requests (the
    summarization system prompt) go to ``summarizer``, every other request
    to ``run``."""

    def __init__(self, run: Any, summarizer: Summarizer | None = None) -> None:
        self.run = run
        self.summarizer = Summarizer() if summarizer is None else summarizer

    def post_json(self, url: str, **kwargs: Any) -> JsonResponse:
        from pipy_harness.native.durable.compaction import (
            SUMMARIZATION_SYSTEM_PROMPT,
        )

        messages = kwargs.get("body", {}).get("messages", ())
        if any(m.get("content") == SUMMARIZATION_SYSTEM_PROMPT for m in messages):
            return self.summarizer.post_json(url, **kwargs)
        answer: JsonResponse = self.run.post_json(url, **kwargs)
        return answer


def error(status: int, message: str) -> JsonResponse:
    """An HTTP error answer: 503 ``overloaded`` is retryable, 400 is not."""
    return JsonResponse(status, {"error": {"message": message}})


def definition(
    tmp_path: Path,
    wire: Any,
    spec: Any = SPEC,
    *,
    retry: dict[str, Any] | None = None,
    **settings: Any,
) -> Any:
    return define_compaction(
        spec,
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        settings=HarnessSettings(compaction={**MANUAL, **settings}, retry=retry),
    )


class Tracker:
    """Every committed state of the session's ``pi.compaction`` tasks."""

    def __init__(self, session: Session) -> None:
        self.states: dict[int, list[dict[str, Any]]] = {}
        self.changed = threading.Condition()
        session.observe_commits(CommitCallback(self._observe))

    def _observe(self, publication: Any) -> None:
        for change in publication.changes:
            if not hasattr(change, "to_tree"):
                continue
            value = change.to_tree()
            if value["type"] == "task" and value["value"]["kind"] == "pi.compaction":
                with self.changed:
                    self.states.setdefault(value["value"]["id"], []).append(
                        value["value"]["state"]
                    )
                    self.changed.notify_all()

    def wait(self, task_id: int, status: str = "terminal") -> dict[str, Any]:
        deadline = time.monotonic() + 10
        with self.changed:
            while True:
                for state in self.states.get(task_id, []):
                    if state["status"] == status:
                        return state
                left = deadline - time.monotonic()
                assert left > 0, f"task {task_id} never reached {status}"
                self.changed.wait(left)


def live(session: Session, cid: int) -> dict[str, Any]:
    from pipy_harness.native.durable.submissions import LIVE

    return document(session, LIVE, cid) or {}


def document(session: Session, token: Any, cid: int) -> dict[str, Any] | None:
    storage = session._owner.storage
    return session.read_on_line(lambda: stored(storage, token, cid))
