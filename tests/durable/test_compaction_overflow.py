"""DE29f2: overflow compaction (Pi ``harness-compaction.test.ts``).

Ports Pi 1.5 "overflow compaction" ("compacts and retries with the same
attempt, leaving the error out of the retry", "fails a second overflow with
its error entry", "fails without compacting when compaction is disabled,
even for a retryable-looking overflow", "fails after a blocking threshold
compaction in the same generation", "fails with the overflow text when
compaction declines / fails / cannot cut"), "fails an overflow run with its
text when its compaction fails after reopen", "keeps the full retry budget
after an overflow compaction", "fails an overflow run with its text when its
compaction is aborted directly or itself overflows", "treats a length stop
as an ordinary answer, not an overflow", "treats silent overflow as an
ordinary answer", "applies the request model's override on a context
overflow" and "ignores usage measured before a summary placed mid-run" to
native.

A context-overflow error answer starts a blocking ``pi.compaction`` with
reason ``overflow`` that the generation owns and waits for, in the commit
that appends the error entry; the compaction appends its summary directly
and the generation prepares again and sends the same attempt, without the
error entry. A second overflow, a disabled policy, no cut, and a compaction
that declines, fails, is aborted or itself overflows end the run
``model_error`` with the overflow text.

The product drives the runs (``Product`` of the DE29c tests, its scheduler
also running ``pi.compaction``) over Memory and SQLite through the
``stores`` fixture, with dispatch-free reopens; the retry budget, the direct
abort and the reopen run on a plain store. The SIGKILL cuts are in
``test_compaction_overflow_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import io
import json
import threading
import time
import urllib.error
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import Summarizer, Tracker, error, live, text, turns
from generation_support import SPEC, Wire, seed
from generation_support import definition as generation
from test_compaction_busy import Product
from test_compaction_threshold import compactions
from test_inbox_boundaries import reopened_twice, state
from test_initial_submission_identity import stores  # noqa: F401

from pipy_harness.native.durable.agent import AgentChange, aconfigure
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import define_compaction
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, TaskQuery
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.providers.openai_completions import (
    OpenAICompletionsHTTPStatusError,
)

SUMMARY = f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"
# Pi ``ENABLED``: ``MANUAL`` with compaction on. No threshold is reached in
# the fixture model's 128000-token window, so only an overflow compacts.
ENABLED = {
    "enabled": True,
    "reserveTokens": 1000,
    "keepRecentTokens": 150,
    "backgroundTokens": 0,
}
DISABLED = {**ENABLED, "enabled": False}
OVERFLOW_TEXT = "prompt is too long: 213462 tokens > 200000 maximum"
# The run's overflow text: the error message of the native answer, which
# carries no response body (the classification also reads the error code).
OVERFLOW_DETAIL = "OpenAI API request failed with HTTP status 400."


def overflow(message: str = OVERFLOW_TEXT) -> Exception:
    """A provider's context-overflow error (Pi ``failure(OVERFLOW)``), raised
    as the default HTTP client raises it: the provider's status error with
    the error body's ``type`` and ``code``."""
    body = {
        "error": {
            "message": message,
            "type": "invalid_request_error",
            "code": "context_length_exceeded",
        }
    }
    raw = io.BytesIO(json.dumps(body).encode())
    error = urllib.error.HTTPError(
        "https://api.openai.com/v1/chat/completions", 400, "Bad Request", Message(), raw
    )
    return OpenAICompletionsHTTPStatusError.from_http_error(error)


def answered(
    content: str = "fits", *, finish: str = "stop", prompt_tokens: int = 20
) -> JsonResponse:
    return JsonResponse(
        200,
        {
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": 0 if finish == "length" else 10,
                "total_tokens": prompt_tokens + 10,
            },
        },
    )


class Scripted(Wire):
    """The generation's wire: each armed answer in order (an exception is
    raised, a ``JsonResponse`` returned as it is), then ``done``."""

    def __init__(self) -> None:
        super().__init__()
        self.script: list[JsonResponse | Exception] = []

    def arm(self, *answers: JsonResponse | Exception) -> None:
        self.script = list(answers)

    def post_json(self, url: str, **kwargs: Any) -> JsonResponse:
        if not self.script:
            return cast(JsonResponse, super().post_json(url, **kwargs))
        self.calls.append((url, kwargs))
        self.entered.set()
        answer = self.script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Raising(Summarizer):
    """A summarizer whose answers may also be raised exceptions."""

    def post_json(self, url: str, **kwargs: Any) -> JsonResponse:
        head = self.answers[0]
        if not isinstance(head, Exception):
            return super().post_json(url, **kwargs)
        self.calls.append(kwargs)
        self.entered.set()
        assert self.release.wait(10)
        if len(self.answers) > 1:
            self.answers.pop(0)
        raise head


@pytest.fixture
def product(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores: Any,  # noqa: F811
) -> Product:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Product(tmp_path, monkeypatch)
    use(made)
    return made


def use(product: Product, **compaction: Any) -> None:
    product.policy = cast(
        Any, lambda: HarnessSettings(compaction={**ENABLED, **compaction})
    )


def kinds(seen: dict[str, Any]) -> list[str]:
    return [kind for _, kind, _ in seen["trace"]]


def body(call: tuple[str, dict[str, Any]]) -> str:
    return json.dumps(call[1]["body"])


async def rows(product: Product) -> dict[int, dict[str, Any]]:
    def read() -> dict[int, dict[str, Any]]:
        storage = product.p._session._owner.storage
        page = storage.scan_tasks(TaskQuery({}), 100)
        return {row.id: row.to_tree() for row in page.items}

    return cast(dict[int, dict[str, Any]], await product.p._read(read))


async def history(product: Product, wire: Wire, registry: Any = None) -> Any:
    """Pi ``history``: three turns."""
    p = await product.open(wire, registry, None if registry is None else hooks())
    await product.turns("1", "2", "3")
    return p


def hooks() -> AgentSource:
    """An agent source whose ``beforeCompact`` declines (Pi ``addHooks``)."""
    registry: Registry[Any] = Registry()
    registry.install(
        Extension(
            "decline",
            hooks=(
                Hook("pi.compaction", {"beforeCompact": lambda *_: {"decline": True}}),
            ),
        )
    )
    return AgentSource(registry)


async def turn(product: Product, content: str = "u4") -> int:
    sid = (await product.p.submit(text(content, 100))).submission_id
    await product.p.resume()
    return int(sid)


def test_compacts_and_retries_with_the_same_attempt_without_the_error(
    product: Product,
) -> None:
    async def exercise() -> None:
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(overflow())
            product.summarizer.release.clear()
            sid = (await p.submit(text("u4", 100))).submission_id
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
                [task] = await compactions(product)
                seen = await state(p)
                generation_id = seen["latest"]
                assert task["owner"] == generation_id
                assert task["background"] is False
                assert task["input"] == {"reason": "overflow"}
                waiting = (await rows(product))[generation_id]["state"]
                assert waiting["status"] == "waiting"
                assert (waiting["on"], waiting["policy"]) == (
                    [task["id"]],
                    "allSettled",
                )
                checkpoint = waiting["checkpoint"]
                assert checkpoint["phase"] == "prepare"
                assert checkpoint["compacted"] == task["id"]
                assert checkpoint["attempt"] == 1
                assert "threshold" not in checkpoint
                assert checkpoint["overflow"] == OVERFLOW_DETAIL
                assert seen["live"]["compactions"] == [
                    {
                        "taskId": task["id"],
                        "trigger": "overflow",
                        "blocking": True,
                        "attempt": 1,
                    }
                ]
                # The error entry is appended in the waiting commit.
                assert kinds(seen)[-2:] == ["pi.user", "pi.assistant"]
                assert seen["submissions"][sid]["status"] != "unanswered"
            finally:
                product.summarizer.release.set()
            assert (await running).inspection.outcome == "completed"
            outcome = await product.outcome(task["id"])
            assert outcome["status"] == "completed"
            seen = await state(p)
            assert kinds(seen)[-4:] == [
                "pi.user",
                "pi.assistant",
                "pi.compaction",
                "pi.assistant",
            ]
            assert seen["trace"][-2][0] == outcome["result"]["entryId"]
            assert seen["trace"][-2][2] == (SUMMARY,)
            assert seen["submissions"][sid]["status"] == "done"
            assert seen["live"] == {}
            # The retry starts with the summary and leaves the error out.
            assert len(wire.calls) == 5
            sent = body(wire.calls[-1])
            assert "SUMMARY" in sent and "u4 " in sent and "u1 " not in sent
            messages = wire.calls[-1][1]["body"]["messages"]
            kept = [m for m in messages if m["role"] != "system"]
            # The summary, the kept turn and the input; no error answer.
            assert [m["role"] for m in kept] == ["user", "user", "assistant", "user"]
            assert kept[2]["content"] == "done"
            assert len(product.summarizer.calls) == 1
            # The retried request is the same attempt (no execution frame).
            generation_id = seen["latest"]
            final = (await rows(product))[generation_id]["state"]
            assert final["outcome"]["status"] == "completed"
        assert await reopened_twice(product.path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_fails_a_second_overflow_with_its_error_entry(product: Product) -> None:
    async def exercise() -> None:
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(overflow(), overflow())
            sid = await turn(product)
            seen = await state(p)
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "model_error")
            assert row["detail"] == OVERFLOW_DETAIL
            assert kinds(seen).count("pi.compaction") == 1
            assert kinds(seen)[-1] == "pi.assistant"
            assert len(product.summarizer.calls) == 1
            assert len(await compactions(product)) == 1
            assert seen["live"]["runFailure"]["reason"] == "model_error"
        assert await reopened_twice(product.path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_fails_without_compacting_when_compaction_is_disabled(
    product: Product,
) -> None:
    """Pi "fails without compacting when compaction is disabled, even for a
    retryable-looking overflow": an overflow is never retried."""

    async def exercise() -> None:
        use(product, enabled=False)
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(overflow(f"overloaded: {OVERFLOW_TEXT}"))
            sid = await turn(product)
            seen = await state(p)
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "model_error")
            assert len(wire.calls) == 4
            assert product.summarizer.calls == []
            assert await compactions(product) == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_fails_after_a_blocking_threshold_compaction_in_the_same_generation(
    product: Product,
) -> None:
    async def exercise() -> None:
        # Blocking at 500 tokens of the 128000-token window.
        use(product, reserveTokens=127_500)
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(overflow())
            sid = (await p.submit(text("u4", 600))).submission_id
            await p.resume()
            seen = await state(p)
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "model_error")
            assert row["detail"] == OVERFLOW_DETAIL
            assert len(product.summarizer.calls) == 1
            [task] = await compactions(product)
            assert task["input"] == {"reason": "threshold"}

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("how", ["declines", "fails", "cannot cut"])
def test_fails_with_the_overflow_text_when_compaction(
    product: Product, how: str
) -> None:
    async def exercise() -> None:
        registry: Any = None
        if how == "declines":
            registry = {}
        elif how == "fails":
            product.summarizer.answers = [error(400, "bad request")]
        else:
            # Classification finds no cut: no compaction starts and the
            # ordinary failure carries the text.
            use(product, keepRecentTokens=100_000)
        wire = Scripted()
        async with await history(product, wire, registry) as p:
            wire.arm(overflow())
            sid = await turn(product)
            seen = await state(p)
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "model_error")
            detail = row["detail"]
            assert detail == OVERFLOW_DETAIL
            assert not detail.startswith("Compaction")
            assert len(product.summarizer.calls) == (1 if how == "fails" else 0)
            assert len(await compactions(product)) == (0 if how == "cannot cut" else 1)
            assert len(wire.calls) == 4
            assert kinds(seen)[-1] == "pi.assistant"
            assert "compactions" not in seen["live"]
            assert seen["live"]["runFailure"]["detail"] == OVERFLOW_DETAIL
        assert await reopened_twice(product.path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_fails_an_overflow_run_when_its_compaction_itself_overflows(
    product: Product,
) -> None:
    async def exercise() -> None:
        product.summarizer.__class__ = Raising
        product.summarizer.answers = [overflow("prompt is too long for the summary")]
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(overflow())
            sid = await turn(product)
            seen = await state(p)
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "model_error")
            assert row["detail"] == OVERFLOW_DETAIL
            assert "summary" not in row["detail"]
            assert len(product.summarizer.calls) == 1
            assert "compactions" not in seen["live"]

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize(
    "response",
    [
        # A length stop is an ordinary answer (also with an overflow text).
        "length",
        # Silent overflow: a stop whose input exceeds the window.
        "silent",
    ],
)
def test_treats_a_length_stop_and_silent_overflow_as_ordinary_answers(
    product: Product, response: str
) -> None:
    async def exercise() -> None:
        wire = Scripted()
        async with await history(product, wire) as p:
            if response == "length":
                wire.arm(answered(f"cut short {OVERFLOW_TEXT}", finish="length"))
            else:
                wire.arm(answered("fine", prompt_tokens=200_000))
            sid = await turn(product)
            seen = await state(p)
            assert seen["submissions"][sid]["status"] == "done"
            assert product.summarizer.calls == []
            assert await compactions(product) == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("key", ["openai/gpt-test", "openai/other"])
def test_applies_the_request_models_override_on_a_context_overflow(
    product: Product, key: str
) -> None:
    async def exercise() -> None:
        use(product, enabled=False, modelOverrides={key: {"enabled": True}})
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(overflow())
            sid = await turn(product)
            seen = await state(p)
            expected = "done" if key == "openai/gpt-test" else "unanswered"
            assert seen["submissions"][sid]["status"] == expected
            assert len(product.summarizer.calls) == (
                1 if key == "openai/gpt-test" else 0
            )

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_skips_overflow_compaction_when_the_conversation_turns_it_off(
    product: Product,
) -> None:
    """Pi 1.12 (#11771)."""

    async def exercise() -> None:
        use(product, enabled=True)
        wire = Scripted()
        async with await history(product, wire) as p:
            change = AgentChange(compaction={"enabled": False})
            await p._session.acommit(
                lambda tx: aconfigure(tx, p._conversation_id, change)
            )
            wire.arm(overflow())
            sid = await turn(product)
            assert (await state(p))["submissions"][sid]["status"] == "unanswered"
            assert product.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_ignores_usage_measured_before_a_summary_placed_mid_run(
    product: Product,
) -> None:
    """Pi "ignores usage measured before a summary placed mid-run": a
    background compaction's summary lands at the tool round's ``postTools``
    boundary; the tool call's measured usage (above the blocking threshold)
    lies before the summary, so the successor estimates the kept part and
    neither blocks nor compacts again. On the sequential scheduler the
    compaction summarizes after the tool call's request, before the tool
    runs (DE29c decision 4)."""

    from test_compaction_busy import held_tools
    from test_inbox_boundaries import Script

    async def exercise() -> None:
        # Background at 500, blocking at 2000.
        use(product, reserveTokens=126_000, backgroundTokens=1500)

        class Measured(Script):
            def post_json(self, url: str, **kwargs: Any) -> Any:
                response = super().post_json(url, **kwargs)
                if self.tool_calls:
                    body = dict(response.body)
                    body["usage"] = {**body["usage"], "prompt_tokens": 2500}
                    return JsonResponse(200, body)
                return response

        wire = Measured(tool_at=(3,), hold_at=-1)
        p = await product.open(wire, held_tools(product.tmp_path))
        async with p:
            await product.turns("1", "2", "3")
            await p.submit(text("u4", 600))
            assert (await p.resume()).inspection.outcome == "completed"
            assert len(product.summarizer.calls) == 1
            [task] = await compactions(product)
            assert "owner" not in task
            seen = await state(p)
            assert "pi.compaction" in kinds(seen)
            assert kinds(seen)[-1] == "pi.assistant"
            # The successor saw the summary and did not compact again.
            assert "SUMMARY" in json.dumps(wire.bodies[-1])

    asyncio.run(asyncio.wait_for(exercise(), 60))


# ─── Plain store: retry budget, direct abort, reopen ─────────────────────


class Rig:
    """A plain store running a fixture generation and ``pi.compaction``."""

    def __init__(self, kind: str, tmp_path: Path) -> None:
        self.kind, self.tmp_path = kind, tmp_path
        self.path = tmp_path / "session.sqlite"
        self.memory = MemoryStorage()
        self.session = Session(
            self.memory
            if kind == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.tracker = Tracker(self.session)
        self.summarizer = Summarizer()
        self.wire = Scripted()
        self.retry = GenerationRetry(True, 2, 1)
        self.scheduler: TaskScheduler | None = None
        self.define()

    def define(self) -> None:
        self.generation = generation(self.tmp_path, self.wire, retry=self.retry)
        self.compaction = define_compaction(
            SPEC,
            auth_path=self.tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=self.summarizer,
            settings=HarnessSettings(compaction=dict(ENABLED)),
        )

    def start(self) -> tuple[int, int]:
        """Three turns and an input, then the generation."""
        from pipy_harness.native.agent.content import ProductContent
        from pipy_harness.native.agent.messages import AgentUserMessage
        from pipy_harness.native.durable.canonical_codec import encode_canonical
        from pipy_harness.native.durable.generation import message_entry

        session = self.session
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        turns(session, cid, "1", "2", "3")
        draft = message_entry(AgentUserMessage(ProductContent(text("u4", 100))))
        session.commit(lambda tx: tx.append_entry(cid, draft))
        snapshot = encode_canonical(seed(self.tmp_path))
        task_id = session.commit(
            lambda tx: tx.create_task(
                self.generation,
                snapshot,
                ownership={"kind": "conversation"},
                conversation_id=cid,
            )
        )
        self.run()
        return cid, task_id

    def run(self) -> None:
        self.scheduler = TaskScheduler(self.session, [self.generation, self.compaction])
        self.scheduler.open()
        self.scheduler.resume()

    def reopen(self) -> None:
        self.session.close(timeout=10)
        if self.kind == "memory":
            fresh = MemoryStorage()
            with self.memory._lock:
                fresh._state = self.memory._state
            self.memory = fresh
            self.session = Session(fresh)
        else:
            self.session = Session(open_sqlite_storage(str(self.path), mode="open"))
        self.tracker = Tracker(self.session)

    def row(self, task_id: int) -> dict[str, Any]:
        found = self.session.commit(lambda tx: tx.task(task_id))
        assert found is not None
        return cast(dict[str, Any], found.to_tree())

    def compaction_id(self) -> int:
        deadline = time.monotonic() + 10
        while True:
            page = self.session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 100))
            found = [r.id for r in page.items if r.to_tree()["kind"] == "pi.compaction"]
            if found:
                [task_id] = found
                return task_id
            assert time.monotonic() < deadline
            time.sleep(0.01)

    def kinds(self, cid: int) -> list[str]:
        page = self.session.commit(
            lambda tx: tx.scan_entries(
                EntryQuery({"conversationId": cid, "order": "ascending"}), 100
            )
        )
        return [str(record.to_tree()["kind"]) for record in page.items]

    def wait(self, task_id: int) -> dict[str, Any]:
        deadline = time.monotonic() + 20
        while (row := self.row(task_id))["state"]["status"] != "terminal":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return cast(dict[str, Any], row["state"]["outcome"])


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Rig]:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.summarizer.release.set()
    made.session.close(timeout=10)


def test_keeps_the_full_retry_budget_after_an_overflow_compaction(rig: Rig) -> None:
    """Pi "keeps the full retry budget after an overflow compaction": with two
    retries, overflow, then two retryable errors and an answer complete."""

    rig.wire.arm(
        overflow(), error(503, "overloaded"), error(503, "overloaded"), answered()
    )
    _, generation_id = rig.start()
    assert rig.wait(generation_id)["status"] == "completed"
    assert len(rig.summarizer.calls) == 1
    assert len(rig.wire.calls) == 4


def test_retries_the_same_attempt_an_overflow_ended(rig: Rig) -> None:
    """The overflow of a second attempt is retried as that attempt: with two
    retries, a retryable error, the overflow, then two retryable errors
    exhaust the budget (a reset budget would answer)."""

    rig.wire.arm(
        error(503, "overloaded"),
        overflow(),
        error(503, "overloaded"),
        error(503, "overloaded"),
        answered(),
    )
    rig.summarizer.release.clear()
    _, generation_id = rig.start()
    assert rig.summarizer.entered.wait(10)
    try:
        checkpoint = rig.row(generation_id)["state"]["checkpoint"]
        assert (checkpoint["phase"], checkpoint["attempt"]) == ("prepare", 2)
    finally:
        rig.summarizer.release.set()
    # The budget is exhausted on the fourth request; the fifth answer is
    # never asked for.
    assert rig.wait(generation_id)["status"] == "failed"
    assert len(rig.wire.calls) == 4


def test_fails_an_overflow_run_when_its_compaction_is_aborted_directly(
    rig: Rig,
) -> None:
    rig.wire.arm(overflow())
    rig.summarizer.release.clear()
    cid, generation_id = rig.start()
    assert rig.summarizer.entered.wait(10)
    compaction_id = rig.compaction_id()
    scheduler = rig.scheduler
    assert scheduler is not None
    aborting = threading.Thread(
        target=lambda: asyncio.run(scheduler.aabort_task(compaction_id)), daemon=True
    )
    aborting.start()
    deadline = time.monotonic() + 10
    while not rig.row(compaction_id)["abortRequested"]:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    rig.summarizer.release.set()
    assert rig.wait(compaction_id) == {"status": "aborted"}
    aborting.join(10)
    outcome = rig.wait(generation_id)
    assert outcome["status"] == "failed"
    assert outcome["error"]["detail"] == {"reason": "model_error"}
    assert outcome["error"]["message"] == OVERFLOW_DETAIL
    assert "compactions" not in live(rig.session, cid)
    assert len(rig.wire.calls) == 1
    assert rig.kinds(cid)[-1] == "pi.assistant"


@pytest.mark.parametrize("ending", ["completes", "fails"])
def test_keeps_the_overflow_wait_across_reopen(rig: Rig, ending: str) -> None:
    """Pi "fails an overflow run with its text when its compaction fails after
    reopen", and its completing counterpart: the reopened compaction resends
    its request once, then the generation retries once or fails with the
    overflow text."""

    rig.wire.arm(overflow())
    rig.summarizer.release.clear()
    cid, generation_id = rig.start()
    assert rig.summarizer.entered.wait(10)
    compaction_id = rig.compaction_id()
    closing = threading.Thread(target=rig.reopen, daemon=True)
    closing.start()
    rig.summarizer.release.set()
    closing.join(20)
    assert not closing.is_alive()
    waiting = rig.row(generation_id)["state"]
    assert waiting["status"] == "waiting"
    assert waiting["on"] == [compaction_id]
    assert waiting["checkpoint"]["overflow"] == OVERFLOW_DETAIL
    calls = len(rig.summarizer.calls)
    if ending == "fails":
        rig.summarizer.answers = [error(400, "bad request")]
    rig.run()
    terminal = rig.wait(compaction_id)
    outcome = rig.wait(generation_id)
    assert len(rig.summarizer.calls) == calls + 1
    if ending == "completes":
        assert terminal["status"] == "completed"
        assert outcome["status"] == "completed"
        assert len(rig.wire.calls) == 2
        assert rig.kinds(cid)[-3:] == ["pi.assistant", "pi.compaction", "pi.assistant"]
    else:
        assert terminal["status"] == "failed"
        assert outcome["status"] == "failed"
        assert outcome["error"]["message"] == OVERFLOW_DETAIL
        assert len(rig.wire.calls) == 1
