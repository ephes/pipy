"""DE29b: manual compaction when idle (Pi ``harness-compaction.test.ts``).

Ports the Pi 1.5 "manual compaction" idle cases, the nothing-to-compact and
``no_model`` outcomes, the live status and the reopen case ("repeats nothing
after reopen once the summary is placed") to the native ``pi.compaction``
task over Memory and SQLite. The SIGKILL cuts around the paid request are in
``test_compaction_task_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import (
    Summarizer,
    Tracker,
    abort_at_the_wire,
    conversation,
    definition,
    document,
    live,
    text,
    turns,
)
from generation_support import SPEC

from pipy_harness.native.agent import AgentUserMessage, ProductContent
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.durable import generation_transport
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.compaction import (
    SUMMARIZATION_SYSTEM_PROMPT,
    SUMMARY_PREFIX,
    SUMMARY_SUFFIX,
)
from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.context import read_session_context
from pipy_harness.native.durable.generation import (
    PROVIDER_DOC,
    USAGE_DOC,
    message_entry,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.models import ProviderRequest


class Rig:
    def __init__(self, kind: str, tmp_path: Path) -> None:
        self.kind, self.tmp_path = kind, tmp_path
        self.path = tmp_path / "session.sqlite"
        store = (
            MemoryStorage()
            if kind == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.session = Session(store)
        self.tracker = Tracker(self.session)
        self.scheduler: TaskScheduler | None = None

    def run(self, task: Any) -> None:
        self.scheduler = TaskScheduler(self.session, [task])
        self.scheduler.open()
        self.scheduler.resume()

    def reopen(self) -> None:
        assert self.kind == "sqlite"
        self.session.close(timeout=10)
        self.session = Session(open_sqlite_storage(str(self.path), mode="open"))
        self.tracker = Tracker(self.session)

    def entries(self, cid: int) -> list[dict[str, Any]]:
        page = self.session.commit(
            lambda tx: tx.scan_entries(
                EntryQuery({"conversationId": cid, "order": "ascending"}), 100
            )
        )
        return [record.to_tree() for record in page.items]

    def submission(self, sid: int) -> dict[str, Any]:
        found = self.session.commit(lambda tx: tx.submission(sid))
        assert found is not None
        return cast(dict[str, Any], found.to_tree())


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Rig]:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.session.close(timeout=10)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[ProviderRequest]:
    """Every summarization request the task hands to its provider."""

    requests: list[ProviderRequest] = []
    execute = generation_transport.execute_provider

    async def record(
        provider: Any, request: ProviderRequest, context: Any, *args: Any, **kw: Any
    ) -> Any:
        requests.append(request)
        return await execute(provider, request, context, *args, **kw)

    monkeypatch.setattr(
        "pipy_harness.native.durable.compaction_task.execute_provider", record
    )
    return requests


def first_text(entry: dict[str, Any]) -> str:
    message: Any = decode_canonical(entry["model"][0])
    return str(message.content.value)


def outcome(rig: Rig, task_id: int) -> dict[str, Any]:
    return rig.tracker.wait(task_id)["outcome"]


def test_places_the_summary_at_once_when_idle_and_keeps_raw_history(
    rig: Rig, sent: list[ProviderRequest]
) -> None:
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    before = rig.entries(cid)
    rig.run(task)

    task_id = compact(rig.session, task, cid, "focus on files")
    result = outcome(rig, task_id)
    assert result["status"] == "completed"
    placed = rig.submission(result["result"]["submissionId"])
    assert placed["status"] == "done" and placed["requestId"] == (
        f"compaction:{task_id}"
    )

    # Raw history is unchanged; one summary entry heads the first kept entry, u3.
    after = rig.entries(cid)
    assert after[: len(before)] == before
    marker = after[-1]
    u3 = before[4]
    assert first_text(u3).startswith("u3 ")
    assert (marker["kind"], marker["head"], marker["data"]) == (
        "pi.compaction",
        u3["id"],
        {"reason": "manual"},
    )
    assert placed["entry"] == marker["id"]
    assert first_text(marker) == f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"

    # The model context is the summary followed by the kept entries.
    view = read_session_context(rig.session, cid)
    assert [m.content.value for m in view.messages] == [
        first_text(marker),
        text("u3", 100),
        text("a3", 100),
    ]

    # The summarizer saw the serialized prefix, the prompt and the
    # instructions, without tools, history messages or caching, under the
    # conversation's provider session ID (created here: no generation ran).
    [request] = sent
    assert request.system_prompt == SUMMARIZATION_SYSTEM_PROMPT
    assert request.messages == () and request.available_tools == ()
    prompt = request.user_prompt
    assert prompt.startswith("<conversation>\n[User]: u1 ")
    assert "[Assistant]: a2 " in prompt and "u3 " not in prompt
    assert "## Goal" in prompt
    assert prompt.endswith("\n\nAdditional focus: focus on files")
    assert request.cache_retention == "none"
    provider = document(rig.session, PROVIDER_DOC, cid)
    assert provider is not None and request.session_id == provider["sessionId"]
    assert len(wire.calls) == 1

    # The summarizer's spend is in the ledger; the status is gone.
    usage = document(rig.session, USAGE_DOC, cid)
    assert usage is not None and usage["models"]["openai/gpt-test"]["output"] == 10
    assert live(rig.session, cid) == {}


def test_pins_the_request_and_lists_the_status_while_summarizing(rig: Rig) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire, reserveTokens=2000)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    try:
        assert wire.entered.wait(10)
        status = {"taskId": task_id, "trigger": "manual", "blocking": False}
        assert live(rig.session, cid) == {"compactions": [{**status, "attempt": 1}]}
    finally:
        wire.release.set()
    assert outcome(rig, task_id)["status"] == "completed"
    [pinned] = [
        s["checkpoint"]
        for s in rig.tracker.states[task_id]
        if s.get("checkpoint", {}).get("phase") == "summarize"
    ]
    entries = rig.entries(cid)
    assert {k: v for k, v in pinned.items() if k != "provider"} == {
        "phase": "summarize",
        "attempt": 1,
        "model": {"provider": "openai", "modelId": "gpt-test"},
        "tail": entries[5]["id"],
        "firstKept": entries[4]["id"],
    }
    assert (pinned["provider"]["provider"], pinned["provider"]["model"]) == (
        "openai",
        "gpt-test",
    )
    assert live(rig.session, cid) == {}


def test_completes_without_a_summary_when_there_is_nothing_to_compact(
    rig: Rig,
) -> None:
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1")
    rig.run(task)
    assert outcome(rig, compact(rig.session, task, cid)) == {
        "status": "completed",
        "result": {},
    }
    assert wire.calls == [] and live(rig.session, cid) == {}
    assert [e["kind"] for e in rig.entries(cid)] == ["pi.user", "pi.assistant"]


def test_fails_with_no_model_without_a_configured_model(rig: Rig) -> None:
    wire = Summarizer()
    task = definition(rig.tmp_path, wire, None)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    assert outcome(rig, task_id) == {
        "status": "failed",
        "error": {
            "message": "No model is configured",
            "detail": {"reason": "no_model"},
        },
    }
    assert wire.calls == []
    assert live(rig.session, cid) == {
        "compactionFailure": {
            "taskId": task_id,
            "trigger": "manual",
            "error": "No model is configured",
        }
    }


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "call:0",
                        "type": "function",
                        "function": {"name": "read", "arguments": "{}"},
                    }
                ],
            },
            "Summarization attempted to call a tool",
        ),
        ({"content": "  "}, "Summarization produced no text"),
        (
            {"content": "## Goal\nHalf a", "finish_reason": "length"},
            "Summarization hit the token limit; the summary is incomplete",
        ),
    ],
)
def test_fails_with_model_error_and_counts_the_spend(
    rig: Rig, answer: dict[str, Any], message: str
) -> None:
    wire = Summarizer(answer)
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    assert outcome(rig, task_id) == {
        "status": "failed",
        "error": {"message": message, "detail": {"reason": "model_error"}},
    }
    assert len(wire.calls) == 1
    assert "pi.compaction" not in [e["kind"] for e in rig.entries(cid)]
    usage = document(rig.session, USAGE_DOC, cid)
    assert usage is not None and usage["models"]["openai/gpt-test"]["output"] == 10
    failure = {"taskId": task_id, "trigger": "manual", "error": message}
    assert live(rig.session, cid) == {"compactionFailure": failure}

    # A later summary removes the recorded failure.
    wire.answers = [{"content": "SUMMARY"}]
    assert outcome(rig, compact(rig.session, task, cid))["status"] == "completed"
    assert live(rig.session, cid) == {}


def test_settles_stale_when_a_newer_head_lands_while_it_summarizes(
    rig: Rig,
) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    try:
        assert wire.entered.wait(10)
        newest = rig.entries(cid)[-1]["id"]
        marker = {
            **message_entry(AgentUserMessage(ProductContent("handoff"))),
            "kind": "app.handoff",
            "head": newest,
        }
        rig.session.commit(lambda tx: tx.append_entry(cid, marker))
    finally:
        wire.release.set()
    result = outcome(rig, task_id)
    assert result["status"] == "completed"
    stale = rig.submission(result["result"]["submissionId"])
    assert (stale["status"], stale["reason"]) == ("unanswered", "stale")
    assert "pi.compaction" not in [e["kind"] for e in rig.entries(cid)]
    usage = document(rig.session, USAGE_DOC, cid)
    assert usage is not None and usage["models"]["openai/gpt-test"]["output"] == 10


def test_abort_removes_the_status_and_records_no_failure(rig: Rig) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    try:
        assert wire.entered.wait(10)
        scheduler = rig.scheduler
        assert scheduler is not None
        joined = abort_at_the_wire(
            rig.session, task_id, wire, lambda: scheduler.aabort_task(task_id)
        )
        assert joined == "marked"
    finally:
        wire.release.set()
    assert outcome(rig, task_id) == {"status": "aborted"}
    assert live(rig.session, cid) == {}
    assert "pi.compaction" not in [e["kind"] for e in rig.entries(cid)]


def test_lists_concurrent_compactions_in_task_id_order(rig: Rig) -> None:
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    first = compact(rig.session, task, cid)
    second = compact(rig.session, task, cid)
    assert [s["taskId"] for s in live(rig.session, cid)["compactions"]] == [
        first,
        second,
    ]
    rig.run(task)
    wire.release.set()
    statuses = [outcome(rig, first)["status"], outcome(rig, second)["status"]]
    assert statuses == ["completed", "completed"]
    assert live(rig.session, cid) == {}


def test_refuses_another_definition_and_malformed_input(rig: Rig) -> None:
    cid = conversation(rig.session, "1")
    task = definition(rig.tmp_path, Summarizer())
    with pytest.raises(TypeError):
        compact(rig.session, object(), cid)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        compact(rig.session, task, cid, 1)  # type: ignore[arg-type]
    assert live(rig.session, cid) == {}


@pytest.mark.parametrize("cut", ["placed", "summarizing"])
def test_reopen_repeats_nothing_once_placed_and_resends_once_after_a_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    rig = Rig("sqlite", tmp_path)
    try:
        wire = Summarizer()
        task = definition(tmp_path, wire)
        cid = conversation(rig.session, "1", "2", "3")
        rig.run(task)
        task_id = compact(rig.session, task, cid)
        if cut == "placed":
            outcome(rig, task_id)
        else:
            wire.release.clear()
            assert wire.entered.wait(10)
            closing = threading.Thread(target=rig.session.close, kwargs={"timeout": 10})
            closing.start()
            wire.release.set()
            closing.join(10)
            assert not closing.is_alive()
        entries = rig.entries(cid) if cut == "placed" else None
        usage = document(rig.session, USAGE_DOC, cid) if cut == "placed" else None

        rig.reopen()
        again = Summarizer()
        rig.run(definition(tmp_path, again))
        if cut == "placed":
            assert rig.scheduler is not None
            assert asyncio.run(rig.scheduler.await_idle(cid)) is None
            assert again.calls == []
            assert rig.entries(cid) == entries
            assert document(rig.session, USAGE_DOC, cid) == usage
        else:
            # The cut attempt committed nothing: one resend, counted once.
            assert outcome(rig, task_id)["status"] == "completed"
            assert len(again.calls) == 1
            kinds = [e["kind"] for e in rig.entries(cid)]
            assert kinds.count("pi.compaction") == 1
            usage = document(rig.session, USAGE_DOC, cid)
            assert usage is not None
            assert usage["models"]["openai/gpt-test"]["output"] == 10
        assert live(rig.session, cid) == {}
    finally:
        rig.session.close(timeout=10)


def _store_checkpoint_of_an_earlier_version(path: Path, task_id: int) -> None:
    """Give the stored checkpoint the ``maxTokens`` earlier versions pinned."""
    with sqlite3.connect(path) as db:
        [[raw]] = db.execute("SELECT record FROM tasks WHERE id = ?", (task_id,))
        record = json.loads(raw)
        assert "maxTokens" not in record["state"]["checkpoint"]
        record["state"]["checkpoint"]["maxTokens"] = 13107
        db.execute(
            "UPDATE tasks SET record = ? WHERE id = ?",
            (json.dumps(record).encode(), task_id),
        )
    db.close()


@pytest.mark.parametrize("phase", ["summarize", "retry"])
def test_a_checkpoint_stored_with_max_tokens_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    rig = Rig("sqlite", tmp_path)
    retry = {"enabled": True, "maxRetries": 1, "baseDelayMs": 300}
    try:
        cid = conversation(rig.session, "1", "2", "3")
        if phase == "retry":
            wire = Summarizer(JsonResponse(503, {"error": {"message": "overloaded"}}))
        else:
            wire = Summarizer()
            wire.release.clear()
        task = definition(tmp_path, wire, retry=retry)
        rig.run(task)
        task_id = compact(rig.session, task, cid)
        if phase == "retry":
            rig.tracker.wait(task_id, "sleeping")
        else:
            assert wire.entered.wait(10)
        closing = threading.Thread(target=rig.session.close, kwargs={"timeout": 10})
        closing.start()
        wire.release.set()
        closing.join(10)
        assert not closing.is_alive()

        _store_checkpoint_of_an_earlier_version(rig.path, task_id)
        rig.reopen()
        again = Summarizer()
        rig.run(definition(tmp_path, again, retry=retry))
        assert outcome(rig, task_id)["status"] == "completed"
        assert len(again.calls) == 1
    finally:
        rig.session.close(timeout=10)


def test_a_reopened_owner_without_the_pinned_model_fails_with_no_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    rig = Rig("sqlite", tmp_path)
    try:
        wire = Summarizer()
        wire.release.clear()
        task = definition(tmp_path, wire)
        cid = conversation(rig.session, "1", "2", "3")
        rig.run(task)
        task_id = compact(rig.session, task, cid)
        assert wire.entered.wait(10)
        closing = threading.Thread(target=rig.session.close, kwargs={"timeout": 10})
        closing.start()
        wire.release.set()
        closing.join(10)
        rig.reopen()
        other = NativeModelSpec("openai", "gpt-other", "Other", "openai-completions")
        again = Summarizer()
        rig.run(definition(tmp_path, again, other))
        message = "Model openai/gpt-test is not available"
        assert outcome(rig, task_id) == {
            "status": "failed",
            "error": {"message": message, "detail": {"reason": "no_model"}},
        }
        assert again.calls == []
        assert live(rig.session, cid)["compactionFailure"]["error"] == message
    finally:
        rig.session.close(timeout=10)


def test_a_second_compaction_summarizes_the_first_summary(
    rig: Rig, sent: list[ProviderRequest]
) -> None:
    wire = Summarizer({"content": "FIRST"}, {"content": "SECOND"})
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    assert outcome(rig, compact(rig.session, task, cid))["status"] == "completed"
    turns(rig.session, cid, "4", "5")
    assert outcome(rig, compact(rig.session, task, cid))["status"] == "completed"
    assert sent[1].user_prompt.startswith(
        f"<conversation>\n[User]: {SUMMARY_PREFIX}FIRST{SUMMARY_SUFFIX}"
    )
    markers = [e for e in rig.entries(cid) if e["kind"] == "pi.compaction"]
    assert [first_text(m) for m in markers] == [
        f"{SUMMARY_PREFIX}{label}{SUMMARY_SUFFIX}" for label in ("FIRST", "SECOND")
    ]
    assert SPEC.model_id == "gpt-test"
