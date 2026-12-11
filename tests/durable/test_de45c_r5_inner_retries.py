"""DE45c-R5: provider retries inside one durable attempt (P18).

Pi 1.5.0 (pin ``f9a26365``): ``settings.stream`` (``ConversationStreamOptions``)
is frozen in the generation's ``request`` checkpoint when preparation
commits, and its ``maxRetries``/``maxRetryDelayMs`` reach pi-ai, whose
adapters wrap the request in ``retryProviderRequest``
(``packages/ai/src/utils/provider-retry.ts``): a failure with status 408,
409, 429 or 5xx, or a connection error without one, is sent again up to
``maxRetries`` times after ``min(0.5 * 2^i, 8)`` seconds less up to a
quarter of jitter, or after the server's ``retry-after`` when it is within
``maxRetryDelayMs``. Those retries are not stored: a durable attempt that
fails after them is one stored error, so a request that always fails is sent
``(1 + stream.maxRetries) * (1 + retry.maxRetries)`` times. The pinned faux
cases freeze the options in the checkpoint and read them again when a retry
prepares again (``harness-generation-recovery.test.ts`` "resends a request
interrupted before any partial without repeating preparation",
``harness-generation.test.ts`` "reads settings through getters at every
decision").

Native: the prepared provider settings carry the applied fields (``stream``)
and the durable transport retries as pi-ai does, on Memory, SQLite and
reopened SQLite.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

import pytest
from generation_support import SPEC, Wire, admit, completion, definition, seed
from test_compaction_task import rig  # noqa: F401
from test_de17_generation import owners  # noqa: F401
from test_de17_scheduler_sleep import Timers
from test_de45c_r2_classifiers import http_error
from test_generation import entries

from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
from pipy_harness.native.durable import generation_transport
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.provider_settings import (
    ProviderCheckpointError,
    decode_stream,
    encode_stream,
)
from pipy_harness.native.durable.registry import Registry
from pipy_harness.native.durable.task_signal import TaskSignal
from pipy_harness.native.models import ProviderResult
from pipy_harness.status import HarnessStatus

NO_RETRY = GenerationRetry(False, 0, 1, 1)
# The loop tests replace the transport call; no provider or request is read.
NOTHING: Any = None


class Flaky(Wire):
    """Fails ``failures`` calls with ``status``, then answers ``done``; a
    ``hook`` runs on each call first."""

    def __init__(self, failures: int, status: int = 503, hook: Any = None) -> None:
        super().__init__()
        self.failures, self.status, self.hook = failures, status, hook

    def post_json(self, url, **kwargs):
        if self.hook is not None:
            self.hook(len(self.calls))
        if len(self.calls) < self.failures:
            self.calls.append((url, kwargs))
            raise http_error(self.status, {"error": {"message": "overloaded"}})
        return super().post_json(url, **kwargs)


@pytest.fixture
def waits(monkeypatch):
    """The waits pi-ai's policy chose, each shortened to a millisecond."""
    chosen: list[float | None] = []
    real = generation_transport.inner_retry_delay_ms

    def recorded(*args: Any, **kwargs: Any) -> float | None:
        delay = real(*args, **kwargs)
        chosen.append(delay)
        return None if delay is None else 1.0

    monkeypatch.setattr(generation_transport, "inner_retry_delay_ms", recorded)
    return chosen


def agent(settings: Any) -> AgentSource:
    return AgentSource(Registry(), settings=settings)


def texts(session, conversation) -> list[tuple[str, str]]:
    """Each stored entry's kind and, for an answer, its text or error."""
    found = []
    for entry in sorted(entries(session, conversation), key=lambda e: e.id):
        tree = entry.to_tree()
        message = decode_canonical(tree["model"][0])
        text = getattr(message, "error_message", None) or ""
        if not text and hasattr(message, "ordered_content"):
            text = "".join(getattr(b, "text", "") for b in message.ordered_content())
        found.append((tree["kind"], text))
    return found


def run(owners, tmp_path, wire, settings, retry=NO_RETRY, clock=None):  # noqa: F811
    task = definition(tmp_path, wire, agent=agent(settings), retry=retry)
    clock = clock or Timers()
    session, scheduler = owners(task, clock)
    conversation, _, task_id = admit(session, task, seed(tmp_path))
    done, _ = completion(session, task_id)
    scheduler.resume()
    return task, session, conversation, task_id, done, clock


def outcome(session, task_id) -> str:
    record = session.commit(lambda tx: tx.task(task_id)).to_tree()
    return record["state"]["outcome"]["status"]


def test_stream_retries_run_inside_one_attempt(owners, tmp_path, waits):  # noqa: F811
    wire = Flaky(2)
    settings = HarnessSettings(stream={"maxRetries": 2})
    task, session, conversation, task_id, done, _ = run(
        owners, tmp_path, wire, settings
    )
    assert done.wait(10)
    assert outcome(session, task_id) == "completed"
    # Three calls, one stored attempt: no error entry for the inner retries.
    assert len(wire.calls) == 3
    stored = texts(session, conversation)
    assert [kind for kind, _ in stored].count("pi.assistant") == 1, stored
    assert stored[-1] == ("pi.assistant", "done")
    # pi-ai's exponential waits: 0.5 s and 1 s, less up to a quarter.
    assert len(waits) == 2
    assert 375 <= waits[0] <= 500 and 750 <= waits[1] <= 1000
    session.close(timeout=10)
    if (tmp_path / "store.sqlite").exists():
        reopened, _ = owners(task, Timers())
        assert texts(reopened, conversation) == stored


def test_an_exhausted_inner_retry_is_one_stored_attempt(owners, tmp_path, waits):  # noqa: F811
    """``(1 + stream.maxRetries) * (1 + retry.maxRetries)`` calls for a
    request that always fails: two stored attempts of two calls each."""

    wire = Flaky(100)
    settings = HarnessSettings(stream={"maxRetries": 1})
    retry = GenerationRetry(True, 1, 100, 150)
    _, session, conversation, task_id, done, clock = run(
        owners, tmp_path, wire, settings, retry
    )
    timer = clock.armed.get(timeout=5)
    assert len(wire.calls) == 2
    clock.advance_to(timer.at)
    timer.late_fire()
    assert done.wait(10)
    assert outcome(session, task_id) == "failed"
    assert len(wire.calls) == 4
    kinds = [kind for kind, _ in texts(session, conversation)]
    assert kinds.count("pi.assistant") == 2


def test_without_stream_retries_each_attempt_is_one_call(owners, tmp_path, waits):  # noqa: F811
    wire = Flaky(1)
    _, session, _, task_id, done, _ = run(owners, tmp_path, wire, HarnessSettings())
    assert done.wait(10)
    assert outcome(session, task_id) == "failed"
    assert len(wire.calls) == 1 and waits == []


@pytest.mark.parametrize(
    ("status", "calls"),
    [(400, 1), (401, 1), (404, 1), (408, 2), (409, 2), (429, 2), (500, 2), (529, 2)],
)
def test_only_the_statuses_pi_ai_retries_are_sent_again(
    owners,  # noqa: F811
    tmp_path,
    waits,
    status,
    calls,
):
    wire = Flaky(1, status)
    settings = HarnessSettings(stream={"maxRetries": 1})
    _, session, _, task_id, done, _ = run(owners, tmp_path, wire, settings)
    assert done.wait(10)
    assert len(wire.calls) == calls
    assert outcome(session, task_id) == ("completed" if calls == 2 else "failed")


def test_the_frozen_options_hold_for_the_generation_and_the_next_reads_them(
    owners,  # noqa: F811
    tmp_path,
    waits,
):
    """The host lowers ``stream.maxRetries`` while the first attempt runs:
    that attempt keeps the frozen two calls, and so does its stored retry,
    which resends the frozen request (native's DE07 design; Pi prepares the
    retry again and reads the current value). The next generation prepares
    with the new value."""

    current = {"maxRetries": 1}

    def lower(index: int) -> None:
        if index == 0:
            current["maxRetries"] = 0

    wire = Flaky(100, hook=lower)
    retry = GenerationRetry(True, 1, 100, 150)
    task, session, _, task_id, done, clock = run(
        owners,
        tmp_path,
        wire,
        lambda: HarnessSettings(stream=dict(current)),
        retry,
    )
    timer = clock.armed.get(timeout=5)
    assert len(wire.calls) == 2
    clock.advance_to(timer.at)
    timer.late_fire()
    assert done.wait(10)
    assert outcome(session, task_id) == "failed"
    assert len(wire.calls) == 4
    # A new generation: one call, then the stored retry's one call.
    _, _, second = admit(session, task, seed(tmp_path))
    finished, _ = completion(session, second)
    timer = clock.armed.get(timeout=5)
    assert len(wire.calls) == 5
    clock.advance_to(timer.at)
    timer.late_fire()
    assert finished.wait(10)
    assert len(wire.calls) == 6


@pytest.mark.parametrize(
    ("stream", "calls", "status"),
    [({"maxRetries": 1}, 2, "completed"), ({}, 1, "failed")],
)
def test_a_compaction_request_retries_with_the_stream_options(
    rig,  # noqa: F811
    waits,
    stream,
    calls,
    status,
):
    """Pi's compaction task forwards ``settings.stream`` (but ``deferred``)
    to its summarizer request, so its retries inside one attempt are the
    generation's."""

    from compaction_task_support import MANUAL, Summarizer, conversation

    from pipy_harness.native.durable.compaction_task import (
        compact,
        define_compaction,
    )
    from pipy_harness.native.http import JsonResponse

    wire = Summarizer(
        JsonResponse(503, {"error": {"message": "overloaded"}}),
        {"content": "SUMMARY"},
    )
    task = define_compaction(
        SPEC,
        auth_path=rig.tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        settings=HarnessSettings(
            compaction=MANUAL, retry={"enabled": False}, stream=stream
        ),
    )
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    assert rig.tracker.wait(task_id)["outcome"]["status"] == status
    assert len(wire.calls) == calls


# -- the frozen options ---------------------------------------------------------


def test_only_the_applied_options_are_frozen():
    assert encode_stream({}) is None and encode_stream(None) is None
    assert encode_stream({"timeoutMs": 5, "headers": {"a": "b"}}) is None
    assert encode_stream({"maxRetries": 2, "maxRetryDelayMs": 0, "timeoutMs": 9}) == {
        "max_retries": 2,
        "max_retry_delay_ms": 0,
    }
    # Values pi-ai cannot read as a count or a delay keep their defaults.
    for odd in (-1, 1.5, True, "2", float("nan"), 2**53):
        assert encode_stream({"maxRetries": odd}) is None
    for odd in (-1, True, float("inf"), "1"):
        assert encode_stream({"maxRetryDelayMs": odd}) is None
    assert encode_stream({"maxRetryDelayMs": 2.5}) == {"max_retry_delay_ms": 2.5}


@pytest.mark.parametrize(
    "value",
    [{}, {"max_retries": -1}, {"max_retries": 1, "other": 2}, [], None, {"x": 1}],
)
def test_a_stored_entry_of_another_shape_is_refused(value):
    with pytest.raises(ProviderCheckpointError):
        decode_stream(value)


def test_the_prepared_settings_carry_the_stream_entry_only_when_set(tmp_path):
    from generation_support import SPEC

    from pipy_harness.native.durable.provider_checkpoint import (
        decode_provider_settings,
        prepare_provider_settings,
    )

    def prepared(stream: Any) -> Any:
        return prepare_provider_settings(
            seed(tmp_path),
            SPEC,
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            json_client=True,
            stream=stream,
        )

    plain = prepared(None)
    assert "stream" not in plain.to_tree() and plain.stream == {}
    assert "stream" not in prepared({"timeoutMs": 1}).to_tree()
    frozen = prepared({"maxRetries": 3})
    assert frozen.to_tree()["stream"] == {"max_retries": 3}
    assert decode_provider_settings(frozen.to_tree()).stream == {"max_retries": 3}
    with pytest.raises(ProviderCheckpointError):
        decode_provider_settings({**frozen.to_tree(), "stream": {"max_retries": -1}})
    # A present entry is checked, ``null`` included; only absence is plain.
    with pytest.raises(ProviderCheckpointError):
        decode_provider_settings({**plain.to_tree(), "stream": None})


@pytest.mark.parametrize(
    "stream",
    [
        {"maxRetryDelayMs": 2**53 + 1},
        {"maxRetryDelayMs": 10**400},
        {"maxRetries": 2**53 + 1},
        {"maxRetryDelayMs": float("inf")},
    ],
)
def test_a_value_the_checkpoint_cannot_store_is_left_to_its_default(stream):
    assert encode_stream(stream) is None
    assert encode_stream({"maxRetryDelayMs": 2**53 - 1}) == {
        "max_retry_delay_ms": 2**53 - 1
    }
    assert encode_stream({"maxRetryDelayMs": 1.5e300}) == {
        "max_retry_delay_ms": 1.5e300
    }


# -- pi-ai's retry policy -------------------------------------------------------


NOW = datetime(2026, 12, 11, tzinfo=UTC)


def failed(metadata: dict[str, Any] | None, **fields: Any) -> ProviderResult:
    return ProviderResult(
        status=HarnessStatus.FAILED,
        provider_name="openai",
        model_id="gpt-test",
        started_at=NOW,
        ended_at=NOW,
        error_message="failed",
        metadata=metadata,
        **fields,
    )


@pytest.mark.parametrize(
    ("metadata", "retried"),
    [
        ({"http_status": 503}, True),
        ({"http_status": 408}, True),
        ({"http_status": 400}, False),
        ({"retryable": True}, True),
        ({"retryable": False}, False),
        ({}, False),
        (None, False),
        # A status decides over the transport flag.
        ({"http_status": 401, "retryable": True}, False),
        # The response had opened: pi-ai's request retry is over.
        ({"retryable": True, "provider_response_opened": True}, False),
        ({"retryable": True, "provider_event_received": True}, False),
        ({"http_status": 503, "provider_event_received": True}, False),
        ({"retryable": True, "provider_event_received": False}, True),
    ],
)
def test_the_retried_failures(metadata, retried):
    delay = generation_transport.inner_retry_delay_ms(
        failed(metadata), 0, 60_000, lambda: 0.0
    )
    assert (delay is not None) is retried


def test_the_waits_follow_pi_ai():
    delay = generation_transport.inner_retry_delay_ms
    result = failed({"http_status": 503})
    assert [delay(result, i, 60_000, lambda: 0.0) for i in range(6)] == [
        500,
        1000,
        2000,
        4000,
        8000,
        8000,
    ]
    assert delay(result, 0, 60_000, lambda: 1.0) == 375
    # The server's wait, within the limit; above it the failure stands.
    asked = failed({"http_status": 429, "retry_after_seconds": 30})
    assert delay(asked, 0, 60_000) == 30_000
    assert delay(asked, 0, 10_000) is None
    assert delay(asked, 0, 0) == 30_000  # 0: no limit
    # A long budget keeps the capped wait instead of overflowing.
    assert delay(result, 1024, 60_000, lambda: 0.0) == 8000
    assert delay(result, 10**6, 60_000, lambda: 0.0) == 8000


# -- the loop -------------------------------------------------------------------


def _context(signal: TaskSignal) -> Any:
    from pipy_harness.native.durable.scheduler import TaskContext

    return TaskContext(signal)


def _settings(api: str, stream: dict[str, Any]) -> Any:
    class Saved:
        def __init__(self) -> None:
            self.stream = stream

        def to_tree(self) -> dict[str, Any]:
            return {"api": api}

    return Saved()


def _loop(monkeypatch, results, *, api="openai-completions", stream=None, on_call=None):
    calls: list[int] = []

    async def once(provider, request, context, save):
        calls.append(len(calls))
        if on_call is not None:
            on_call(len(calls), save)
        result, blocks = results[min(len(calls) - 1, len(results) - 1)]
        return ProviderTurnOutcome(result=result), blocks

    monkeypatch.setattr(generation_transport, "_execute_once", once)
    monkeypatch.setattr(
        generation_transport, "inner_retry_delay_ms", lambda *a, **k: 1.0
    )
    return calls, _settings(api, {"max_retries": 3} if stream is None else stream)


def test_a_family_pi_ai_does_not_retry_makes_one_call(monkeypatch):
    for api in ("mistral", "amazon-bedrock", "fake", "openai-codex-responses"):
        calls, saved = _loop(monkeypatch, [(failed({"http_status": 503}), ())], api=api)
        signal = TaskSignal()
        asyncio.run(
            generation_transport.execute_provider(
                NOTHING, NOTHING, _context(signal), settings=saved
            )
        )
        assert calls == [0], api


def test_a_streamed_failure_is_not_sent_again(monkeypatch):
    calls, saved = _loop(
        monkeypatch,
        [(failed({"retryable": True}), ())],
        on_call=lambda n, save: save("text", "partial"),
    )
    seen: list[str] = []
    asyncio.run(
        generation_transport.execute_provider(
            NOTHING,
            NOTHING,
            _context(TaskSignal()),
            lambda kind, delta: seen.append(delta),
            saved,
        )
    )
    assert calls == [0] and seen == ["partial"]


def test_a_failure_with_received_content_is_not_sent_again(monkeypatch):
    from pipy_harness.native.agent.content import TextContent

    calls, saved = _loop(
        monkeypatch,
        [(failed({"http_status": 503}, content_blocks=(TextContent("so far"),)), ())],
    )
    asyncio.run(
        generation_transport.execute_provider(
            NOTHING, NOTHING, _context(TaskSignal()), settings=saved
        )
    )
    assert calls == [0]


def test_an_abort_during_the_wait_ends_the_attempt(monkeypatch):
    signal = TaskSignal()
    calls, saved = _loop(
        monkeypatch,
        [(failed({"http_status": 503}), ())],
        on_call=lambda n, save: signal._signal(),
    )
    monkeypatch.setattr(
        generation_transport, "inner_retry_delay_ms", lambda *a, **k: 60_000.0
    )
    result: list[Any] = []

    def drive() -> None:
        result.append(
            asyncio.run(
                generation_transport.execute_provider(
                    NOTHING, NOTHING, _context(signal), settings=saved
                )
            )
        )

    worker = threading.Thread(target=drive)
    worker.start()
    worker.join(10)
    assert not worker.is_alive() and calls == [0]
    assert result[0][0].result.status is HarnessStatus.FAILED


def test_an_abort_racing_the_wait_deadline_sends_no_retry(monkeypatch):
    signal = TaskSignal()
    calls, saved = _loop(monkeypatch, [(failed({"http_status": 503}), ())])

    async def deadline(awaitable, timeout):
        # The abort lands as the wait times out.
        awaitable.close()
        signal._signal()
        raise TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", deadline)
    outcome, _ = asyncio.run(
        generation_transport.execute_provider(
            NOTHING, NOTHING, _context(signal), settings=saved
        )
    )
    assert calls == [0] and outcome.result.status is HarnessStatus.FAILED


def test_the_retries_stop_at_the_frozen_count(monkeypatch):
    calls, saved = _loop(
        monkeypatch, [(failed({"http_status": 503}), ())], stream={"max_retries": 2}
    )
    asyncio.run(
        generation_transport.execute_provider(
            NOTHING, NOTHING, _context(TaskSignal()), settings=saved
        )
    )
    assert calls == [0, 1, 2]
