"""DE45c-R2: the U61 provider error classifiers and counted retries (P18).

Pi 1.5.0 (pin ``f9a26365``) classifies a failed answer by its error text:
``packages/ai/src/utils/overflow.ts`` (context overflow, now with LiteLLM's
``ContextWindowExceededError``) and ``packages/ai/src/utils/retry.ts``
(retryable versus provider limits, now with Zhipu's usage-limit code
``1308``). The case table below copies the pinned ``overflow.test.ts`` and
``retry.test.ts`` inputs. pipy's provider error messages are sanitized and
never carry the provider's prose, so the HTTP adapter classifies the error
body where it reads it and keeps only the label (``provider_error_class``);
the durable generation then compacts or fails exactly as Pi does. Retries
are counted at the transport on Memory, SQLite and reopened SQLite.
"""

from __future__ import annotations

import asyncio
import io
import json
import time
import urllib.error
from datetime import UTC, datetime
from email.message import Message
from typing import Any

import pytest
from generation_support import SPEC, Wire, admit, completion, definition, seed
from test_compaction_overflow import (  # noqa: F401
    Scripted,
    history,
    kinds,
    product,
    text,
)
from test_compaction_threshold import compactions
from test_de17_generation import owners  # noqa: F401
from test_de17_scheduler_sleep import Timers
from test_generation import entries
from test_inbox_boundaries import state
from test_initial_submission_identity import stores  # noqa: F401

from pipy_harness.native.agent.provider_retry import (
    PROVIDER_ERROR_CLASS,
    classify_provider_error_text,
    is_context_overflow_error_text,
    is_context_overflow_result,
    is_managed_retry_eligible,
    is_retryable_error_text,
)
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.models import ProviderResult
from pipy_harness.native.providers.openai_completions import (
    OpenAICompletionsHTTPStatusError,
)
from pipy_harness.status import HarnessStatus

LITELLM_PRE_CALL = (
    '400: {"message":"litellm.ContextWindowExceededError: litellm.BadRequestError:'
    " litellm._pre_call_checks: Context Window exceeded for given call. No models"
    " have context window large enough for this call.\\nModel=Qwen3.8-Flash-Next,"
    " Max Input Tokens=262144, Got=265262\\nmodel=Qwen3.8-Flash-Next."
    ' context_window_fallbacks=None. fallbacks=[]."}'
)
LITELLM_WRAPPED = (
    "Error: 503 litellm.ServiceUnavailableError: litellm.MidStreamFallbackError:"
    " litellm.APIConnectionError: APIConnectionError: OpenAIException - Requested"
    " token count exceeds the model's maximum context length of 131072 tokens."
)
ZHIPU_BODY = {
    "error": {
        "code": "1308",
        "message": "Usage limit reached for 5 hour. Your limit will reset at"
        " 2026-12-11 03:00:00",
    }
}
LITELLM_BODY = {
    "error": {
        "message": "litellm.ContextWindowExceededError: litellm.BadRequestError:"
        " litellm._pre_call_checks: Context Window exceeded for given call.",
        "type": None,
        "param": None,
        "code": "400",
    }
}

# Pinned ``overflow.test.ts`` (errorMessage, provider, expected).
OVERFLOW_CASES = [
    (LITELLM_PRE_CALL, "openai", True),
    (LITELLM_WRAPPED, "openai", True),
    ('400 {"code":"1261","message":"Prompt exceeds max length"}', "zai", True),
    ('400 {"code":"1261","message":"Prompt too long"}', "zai", True),
    (
        'github-copilot API error (413): {"message":"failed to parse request",'
        '"code":""}',
        "openai",
        True,
    ),
    ("custom-provider API error (413): Payload Too Large", "openai", True),
    ('413 {"error":{"message":"failed to parse request","code":""}}', "x", True),
    ("413", "openai", True),
    (
        'github-copilot API error (400): {"message":"failed to parse request",'
        '"code":""}',
        "openai",
        False,
    ),
    ("custom-provider API error (429): Too many requests", "openai", False),
    (
        'github-copilot API error (400): {"message":"failed to parse request:'
        ' invalid value 413"}',
        "openai",
        False,
    ),
    (
        "custom-provider API error (400): upstream mentioned OpenAI API error"
        " (413): invalid input",
        "openai",
        False,
    ),
    ("custom-provider API error (4130): invalid input", "openai", False),
    ("4130 failed to parse request", "openai", False),
    ("400 status code (no body)", "cerebras", True),
    ("400 status code (no body)", "opencode-go", False),
    ("500 `model runner crashed unexpectedly`", "ollama", False),
]

# Pinned ``retry.test.ts`` (errorMessage, retryable) plus the U61 Zhipu code.
RETRY_CASES = [
    ('429 {"error":{"code":"1308","message":"Usage limit reached"}}', False),
    ('429 {"error":{"code": 1308,"message":"Usage limit reached"}}', False),
    ('429 {"error":{"code":"13080","message":"busy"}}', True),
    (
        'OpenAI API error (429): {"code":"subscription_sharing_workplace_individual'
        '_usage_limit_exceeded","message":"Usage limit reached."}',
        False,
    ),
    (
        'OpenAI API error (429): {"code":"subscription_sharing_usage_limit_exceeded",'
        '"message":"Usage limit reached."}',
        False,
    ),
    ("429 quota exceeded", False),
    ("The pending stream has been canceled", True),
    ("The service is temporarily unavailable. Please retry later.", True),
    ("Service unavailable: The service is temporarily unavailable.", True),
    ("request to https://oauth2.googleapis.com/token failed, reason:", True),
    ("unknown: Unable to forward upstream stream", True),
    ("upstream_error: Upstream request failed", True),
    ("upstream_stream_read_error: Upstream response stream was interrupted", True),
    ("Upstream HTTP/2 stream failed", True),
    (
        "stream disconnected before completion: stream closed before"
        " response.completed",
        True,
    ),
    ("server_busy", True),
    ("Model is at capacity", True),
    ("The upstream provider returned an error", True),
    ("520 status code (no body)", True),
    (
        '401 {"type":"error","error":{"type":"authentication_error","message":'
        '"invalid x-api-key"},"request_id":"req_011CU503xyz"}',
        False,
    ),
    ("400 image exceeds 5 MB maximum: 5316784 bytes > 5242880 bytes", False),
]


@pytest.mark.parametrize(("text", "provider", "expected"), OVERFLOW_CASES)
def test_overflow_text_matches_the_pinned_cases(text, provider, expected):
    assert is_context_overflow_error_text(text, provider) is expected


@pytest.mark.parametrize(("text", "expected"), RETRY_CASES)
def test_retry_text_matches_the_pinned_cases(text, expected):
    assert is_retryable_error_text(text) is expected


def http_error(status: int, body: Any) -> OpenAICompletionsHTTPStatusError:
    raw = io.BytesIO(json.dumps(body).encode())
    error = urllib.error.HTTPError(
        "https://api.example.test/v1/chat/completions",
        status,
        "Error",
        Message(),
        raw,
    )
    return OpenAICompletionsHTTPStatusError.from_http_error(error)


def failed(metadata: dict[str, Any], message: str) -> ProviderResult:
    now = datetime.now(UTC)
    return ProviderResult(
        HarnessStatus.FAILED,
        "openai",
        "gpt-test",
        now,
        now,
        error_type="OpenAICompletionsHTTPStatusError",
        error_message=message,
        metadata=metadata,
    )


@pytest.mark.parametrize(
    ("status", "body", "label", "overflow", "retry"),
    [
        (429, ZHIPU_BODY, "usage_limit", False, False),
        (400, LITELLM_BODY, "context_overflow", True, False),
        (503, {"error": {"message": "busy"}}, None, False, True),
        (429, {"error": {"code": "13080", "message": "slow down"}}, None, False, True),
        # A retryable body behind a status Pi would not retry (review 1).
        (
            400,
            {"error": {"message": "The model is at capacity"}},
            "transient",
            False,
            True,
        ),
        (400, {"error": {"message": "bad request"}}, None, False, False),
        # Pi's non-overflow patterns win over the 413 status (review 2).
        (413, {"error": {"message": "rate limit reached"}}, "transient", False, True),
        # A match after a long echoed payload still counts (no prefix cap).
        (
            429,
            {"echo": "x" * (128 * 1024), "error": {"message": "quota exceeded"}},
            "usage_limit",
            False,
            False,
        ),
    ],
)
def test_the_adapter_keeps_the_label_and_not_the_prose(
    status, body, label, overflow, retry
):
    error = http_error(status, body)
    assert error.metadata.get(PROVIDER_ERROR_CLASS) == label
    prose = json.dumps(error.metadata)
    assert "Usage limit reached" not in prose and "litellm" not in prose
    result = failed(error.metadata, str(error))
    assert is_context_overflow_result(result) is overflow
    assert is_managed_retry_eligible(result) is retry


def test_a_structured_413_is_an_overflow():
    """Adapters that build their own error (Codex, Bedrock) keep the status:
    Pi's ``413`` pattern reads it at the start of the SDK message."""
    result = failed({"http_status": 413}, "Codex request failed.")
    assert is_context_overflow_result(result)
    assert not is_managed_retry_eligible(result)
    assert not is_context_overflow_result(failed({"http_status": 400}, "failed."))


def test_the_edge_text_is_status_and_body():
    assert classify_provider_error_text(f"429 {json.dumps(ZHIPU_BODY)}") == (
        "usage_limit"
    )
    assert classify_provider_error_text("413 Payload Too Large") == ("context_overflow")
    # A status Pi retries by itself needs no label; the body alone does.
    assert classify_provider_error_text("503 overloaded", 503) is None
    assert classify_provider_error_text("400 overloaded", 400) == "transient"


@pytest.mark.parametrize(("body", "status"), [(ZHIPU_BODY, 429), (LITELLM_BODY, 400)])
def test_a_durable_generation_takes_no_retry(owners, tmp_path, body, status):  # noqa: F811
    class Failing(Wire):
        def post_json(self, url, **kwargs):
            self.calls.append(url)
            raise http_error(status, body)

    wire, clock = Failing(), Timers()
    task = definition(tmp_path, wire, retry=GenerationRetry(True, 3, 100, 150))
    session, scheduler = owners(task, clock)
    cid, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    assert done.wait(5)
    row = session.commit(lambda tx: tx.task(tid)).to_tree()
    assert row["state"]["outcome"]["status"] == "failed"
    assert clock.armed.empty()
    assert len(wire.calls) == 1 and len(entries(session, cid)) == 2


def test_a_litellm_overflow_compacts_and_retries(product):  # noqa: F811
    async def exercise() -> None:
        wire = Scripted()
        async with await history(product, wire) as p:
            wire.arm(http_error(400, LITELLM_BODY))
            await p.submit(text("u4", 100))
            assert (await p.resume()).inspection.outcome == "completed"
            [task] = await compactions(product)
            assert task["input"] == {"reason": "overflow"}
            seen = await state(p)
            assert kinds(seen)[-4:] == [
                "pi.user",
                "pi.assistant",
                "pi.compaction",
                "pi.assistant",
            ]
            # Three turns, the overflowing request and its single retry.
            assert len(wire.calls) == 5

    asyncio.run(asyncio.wait_for(exercise(), 60))


# -- retries counted at the transport ------------------------------------------


@pytest.fixture
def headless(tmp_path, monkeypatch):
    """The ordinary print path (``test_ordinary_headless``) on a wire that
    fails ``failures`` times with a retryable 503 and then answers."""
    import test_ordinary_headless as ordinary

    from pipy_harness import headless_durable, sdk

    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    monkeypatch.setenv(ordinary.ENV, "1")
    workspace = tmp_path / "work"
    workspace.mkdir()

    class Flaky(Wire):
        failures = 0

        def post_json(self, url, **kwargs):
            if len(self.calls) < self.failures:
                self.calls.append((url, kwargs))
                raise http_error(503, {"error": {"message": "overloaded"}})
            return super().post_json(url, **kwargs)

    wire = Flaky()

    def profile(_args: Any, _workspace: Any, settings: Any) -> Any:
        # The ordinary profile's retry, resolved from the settings files.
        return sdk.DurableProviderProfile(
            SPEC,
            auth_path=tmp_path / "auth" / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=wire,
            retry=headless_durable._generation_retry(settings),
        )

    monkeypatch.setattr(headless_durable, "headless_profile", profile)

    def configure(failures: int, settings: dict[str, Any]) -> None:
        wire.failures = failures
        config = tmp_path / "PIPY_CONFIG_HOME"
        config.mkdir(exist_ok=True)
        (config / "settings.json").write_text(json.dumps({"retry": settings}))

    def run(*flags: str) -> int:
        code, streams = ordinary.run(
            monkeypatch, workspace, "-p", *ordinary.BASE, *flags, "hello"
        )
        assert streams.stderr == "" or code != 0, streams.stderr
        return code

    def stored() -> list[str]:
        (store,) = ordinary.stores(tmp_path)
        return ordinary.committed_texts(store, workspace, wire)

    return wire, configure, run, stored


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize(
    ("settings", "failures", "calls", "code"),
    [
        # retry.provider.maxRetries over retry.maxRetries: 1 + 2 transport calls.
        ({"maxRetries": 0, "baseDelayMs": 1, "provider": {"maxRetries": 2}}, 2, 3, 0),
        ({"maxRetries": 0, "baseDelayMs": 1, "provider": {"maxRetries": 2}}, 5, 3, 1),
        ({"maxRetries": 1, "baseDelayMs": 1}, 5, 2, 1),
        ({"enabled": False}, 5, 1, 1),
    ],
)
def test_every_transport_call_is_one_stored_attempt(
    headless, backend, settings, failures, calls, code
):
    wire, configure, run, stored = headless
    configure(failures, settings)
    flags = ("--no-session",) if backend == "memory" else ()
    assert run(*flags) == code
    assert len(wire.calls) == calls
    if backend == "sqlite":
        # Reopened: one user input and one stored answer per transport call.
        texts = stored()
        assert len(texts) == 1 + calls
        assert texts[0] == "hello" and texts[-1] == ("done" if code == 0 else "")


def _classify_seconds(text: str) -> float:
    began = time.thread_time()
    assert classify_provider_error_text(text, 400) is None
    return time.thread_time() - began


def test_the_split_overflow_pattern_is_linear_and_unchanged():
    """``input token count.*exceeds the maximum`` keeps Pi's matches and
    stays linear on a long echoed body (review 2)."""

    assert classify_provider_error_text(
        "400 input token count of 9 exceeds the maximum of 8"
    ) == ("context_overflow")
    assert classify_provider_error_text(
        "400 input token count input token count 9 exceeds the maximum"
    ) == ("context_overflow")
    assert (
        classify_provider_error_text("400 input token count 9\nexceeds the maximum")
        is None
    )
    # JavaScript's ``.`` stops at ``\r`` and the Unicode line separators too.
    for brk in ("\r", "\u2028", "\u2029"):
        text = f"400 input token count 9{brk}exceeds the maximum"
        assert classify_provider_error_text(text) is None
    # Many openings, and one opening before a long gap (review 3). The growth
    # of the CPU time is the measure: a time limit would depend on the machine.
    for body in (
        lambda size: "input token count " * (size // 18),
        lambda size: "input token count " + "x" * size,
    ):
        small, large = (
            min(_classify_seconds(f"400 {body(size)}") for _ in range(3))
            for size in (25_000, 200_000)
        )
        assert large < 24 * small, (small, large)  # linear 8, quadratic 64
