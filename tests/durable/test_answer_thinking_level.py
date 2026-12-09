"""U50: a stored durable answer records the requested thinking level.

``thinking_level`` is the level the host asked for (Pi ``thinkingLevel``);
``provider_thinking_level`` stays the level the adapter reports it used, which
transcript replay reads. Every case runs on Memory and SQLite and reads the
stored answer back after a reopen.
"""

import asyncio
import importlib
import threading
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from generation_support import (
    SPEC,
    Wire,
    admit,
    agent_of,
    completion,
    definition,
    seed,
)
from report_routes import route
from test_de17_scheduler_sleep import Timers
from test_generation import entries

from pipy_harness.native.durable import generation
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.provider_checkpoint import PreparedProviderSettings
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.models import ProviderResult
from pipy_harness.status import HarnessStatus

# A reasoning row, so the completions body carries the requested effort.
REASONING = replace(SPEC, reasoning=True)


@pytest.fixture(autouse=True)
def _scripts_on_path(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))


@pytest.fixture(params=["memory", "sqlite"])
def stores(request, tmp_path, monkeypatch):
    """``make(name, task, clock)`` opens (or reopens) the store ``name``."""
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    memories: dict[str, MemoryStorage] = {}
    opened = []

    def make(name, task, clock):
        if request.param == "memory":
            if name not in memories:
                memories[name] = MemoryStorage()
                monkeypatch.setattr(memories[name], "close", lambda: None)
            store = memories[name]
        else:
            path = tmp_path / f"{name}.sqlite"
            store = open_sqlite_storage(
                str(path), mode="open" if path.exists() else "create"
            )
        session = Session(store, on_report=route)
        opened.append(session)
        scheduler = TaskScheduler(
            session,
            [task],
            now=lambda: clock.now,
            set_timer=clock.set_timer,
            agent=agent_of([task]),
        )
        scheduler.open()
        return session, scheduler

    yield make
    for session in reversed(opened):
        if session.end is None:
            session.close(timeout=5)


class Said(Wire):
    """A completions wire that answers ``text``."""

    def __init__(self, text):
        super().__init__()
        self.text = text

    def post_json(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return JsonResponse(
            200,
            {
                "choices": [
                    {"message": {"content": self.text}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            },
        )


class Remote:
    """A deferred job that is not ready on its first poll (Pi's two fetches);
    ``hold_first`` instead holds that poll until a clean close stops it."""

    binding = "fixture.remote-jobs.v1"

    def __init__(self, *, hold_first=False):
        self.requested = []
        self.polls = []
        self.hold_first = hold_first
        self.entered = threading.Event()

    async def start(self, provider, request, context):
        from pipy_harness.native.durable.generation_transport import DeferredResponse

        self.requested.append(provider.reasoning_effort)
        return DeferredResponse("job-50", 10)

    async def poll(self, provider, request, handle, context):
        from pipy_harness.native.durable.generation_transport import DeferredResponse

        self.polls.append(handle)
        if len(self.polls) == 1:
            if self.hold_first:
                self.entered.set()
                await context.signal.wait()
                raise asyncio.CancelledError
            return DeferredResponse(handle, 10)
        now = datetime.now(UTC)
        return ProviderResult(
            HarnessStatus.SUCCEEDED,
            provider.name,
            provider.model_id,
            now,
            now,
            "polled",
        )

    async def cancel(self, provider, handle, context):
        raise AssertionError("no job is cancelled")


def stored_answer(session, conversation):
    """The conversation's last stored assistant answer and its arena version."""
    trees = [record.to_tree() for record in entries(session, conversation)]
    tree = [t for t in trees if t["kind"] == "pi.assistant"][-1]
    return decode_canonical(tree["model"][0]), tree["model"][0]["codec_version"]


def fire(clock):
    alarm = clock.armed.get(timeout=5)
    clock.advance_to(alarm.at)
    alarm.late_fire()


class Streaming:
    """The reconstructed completions provider, answering by streaming
    reasoning and text deltas through the durable sinks."""

    supports_tool_calls = True

    def __init__(self, provider):
        self.name, self.model_id = provider.name, provider.model_id
        # What the real adapter would send for the saved request settings.
        self.requested = provider.reasoning_effort

    def complete(self, request, **kwargs):
        kwargs["reasoning_sink"]("idea")
        kwargs["stream_sink"]("stre")
        kwargs["stream_sink"]("amed")
        now = datetime.now(UTC)
        return ProviderResult(
            HarnessStatus.SUCCEEDED, self.name, self.model_id, now, now, "streamed"
        )


def run_streamed(make, tmp_path, thinking="high"):
    clock, providers = Timers(), []
    real = generation.reconstruct_provider

    def reconstruct(*args, **kwargs):
        providers.append(Streaming(real(*args, **kwargs)))
        return providers[-1]

    task = definition(tmp_path, Wire(), spec=REASONING, thinking=thinking)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(generation, "reconstruct_provider", reconstruct)
        session, scheduler = make("streamed", task, clock)
        conversation, _, task_id = admit(session, task, seed(tmp_path))
        done, _ = completion(session, task_id)
        scheduler.resume()
        assert done.wait(5)
    session.close(timeout=5)
    session, _ = make("streamed", task, clock)  # reopen before reading
    answer, version = stored_answer(session, conversation)
    # The settled answer holds the streamed reasoning before its text.
    assert [type(b).__name__ for b in answer.ordered_content()] == [
        "ThinkingContent",
        "TextContent",
    ]
    assert answer.ordered_content()[0].thinking == "idea"
    return answer, version, providers[0].requested


def run_polled(make, tmp_path, *, reopen_mid_poll=False):
    remote, clock = Remote(hold_first=reopen_mid_poll), Timers()
    task = definition(
        tmp_path,
        Wire(),
        spec=REASONING,
        thinking="high",
        retry=GenerationRetry(False, 0, 0),
        deferred=remote,
    )
    session, scheduler = make("polled", task, clock)
    conversation, _, task_id = admit(session, task, seed(tmp_path))
    done, _ = completion(session, task_id)
    scheduler.resume()
    fire(clock)
    if reopen_mid_poll:
        assert remote.entered.wait(5)
        session.request_close()
        assert session.wait_closed(timeout=5).kind == "closed"
        session, scheduler = make("polled", task, clock)
        done, _ = completion(session, task_id)
        scheduler.resume()  # the saved poll is due: the same job answers
    else:
        fire(clock)  # the job was not ready: poll again when due
    assert done.wait(5)
    session.close(timeout=5)
    session, _ = make("polled", task, clock)
    answer, version = stored_answer(session, conversation)
    return answer, version, remote


def test_streamed_and_polled_answers_match_pi_answer_thinking(stores, tmp_path):
    streamed, _, sent = run_streamed(stores, tmp_path)
    polled, _, remote = run_polled(stores, tmp_path)
    observed = [
        {
            "answers": [
                {"text": streamed.content.value, "requested": sent},
                {"text": polled.content.value, "requested": remote.requested[0]},
            ],
            "deferredFetches": len(remote.polls),
        }
    ]
    for row, answer in zip(observed[0]["answers"], (streamed, polled), strict=True):
        if answer.thinking_level is not None:
            row["stored"] = answer.thinking_level
    runner = importlib.import_module("durable_model_cases")
    assert runner.matches_fixture("answer-thinking", observed), observed
    # The adapter reported no level of its own: the used level stays unset,
    # so replay sends nothing new for these answers.
    assert streamed.provider_thinking_level is None
    assert polled.provider_thinking_level is None


def test_poll_after_reopen_records_the_requested_level(stores, tmp_path):
    answer, version, remote = run_polled(stores, tmp_path, reopen_mid_poll=True)
    assert remote.polls == ["job-50"] * 2 and remote.requested == ["high"]
    assert (answer.content.value, answer.thinking_level, version) == (
        "polled",
        "high",
        4,
    )
    assert answer.provider_thinking_level is None


def test_no_requested_level_keeps_the_previous_arena(stores, tmp_path):
    answer, version, sent = run_streamed(stores, tmp_path, thinking=None)
    assert sent is None
    assert answer.thinking_level is None and version == 1


@pytest.mark.parametrize("written", [None, "low"], ids=["legacy", "different"])
def test_receipt_recorded_without_the_level(stores, tmp_path, written):
    """A receipt written before U50 (no level) still settles and gains the
    requested level, which the ``onYield`` hook already sees; a receipt
    naming another level is refused."""
    seen = []

    async def on_yield(answer, api, context):
        seen.append(answer.thinking_level)

    registry = Registry()
    registry.install(
        Extension("seen", hooks=(Hook("pi.generation", {"onYield": on_yield}),))
    )
    wire, clock = Said("streamed"), Timers()
    task = definition(
        tmp_path,
        wire,
        spec=REASONING,
        thinking="high",
        agent=AgentSource(registry, None),
    )
    entered = threading.Event()

    async def held(driver, runtime, context, outcome, settings):
        entered.set()
        await context.signal.wait()
        return None, False

    with pytest.MonkeyPatch.context() as patch:
        # The old writer: the receipt's answer carries ``written``.
        patch.setattr(
            PreparedProviderSettings, "thinking", property(lambda _self: written)
        )
        patch.setattr(generation, "answer_hooks", held)
        session, scheduler = stores("legacy", task, clock)
        conversation, _, task_id = admit(session, task, seed(tmp_path))
        scheduler.resume()
        assert entered.wait(5)
        receipt = session.snapshot(generation.RECEIPT_DOC, task_id=task_id)
        saved = receipt.value.thaw()["assistant"]
        assert saved["codec_version"] == (1 if written is None else 4)
        session.fail(OSError("lost host"))
        assert session.wait_closed(timeout=5).kind == "failed"
    session, scheduler = stores("legacy", task, clock)
    done, _ = completion(session, task_id)
    scheduler.resume()
    assert done.wait(5)
    outcome = session.commit(lambda tx: tx.task(task_id)).to_tree()["state"]["outcome"]
    assert len(wire.calls) == 1
    if written is None:
        assert outcome["status"] == "completed"
        session.close(timeout=5)
        session, _ = stores("legacy", task, clock)
        answer, version = stored_answer(session, conversation)
        assert (answer.thinking_level, version) == ("high", 4)
        assert answer.provider_thinking_level is None
        assert seen == ["high"]
    else:
        assert outcome["status"] == "faulted"


def test_projections_show_the_requested_level_beside_the_used_one():
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.automation.durable_output import message
    from pipy_harness.native.automation.serialize import serialize_message

    leveled = AgentAssistantMessage(
        ProductContent("answer"), provider_thinking_level="low", thinking_level="high"
    )
    rpc = serialize_message(leveled)
    assert (rpc["thinkingLevel"], rpc["providerThinkingLevel"]) == ("high", "low")
    assert "thinkingLevel" not in serialize_message(
        replace(leveled, thinking_level=None)
    )
    shown = message(leveled)
    assert (shown["thinking_level"], shown["provider_thinking_level"]) == (
        "high",
        "low",
    )


def test_cancelled_provider_answer_settles_without_a_level(stores, tmp_path):
    """A provider that streams and is then cancelled leaves no provider
    result: its aborted answer records no level (Pi ``convertPartial``) and
    its receipt still settles."""
    from pipy_harness.native.cancellation import ProviderCancelledError

    class Cancelled(Streaming):
        def complete(self, request, **kwargs):
            kwargs["stream_sink"]("hel")
            raise ProviderCancelledError

    clock, real = Timers(), generation.reconstruct_provider
    task = definition(tmp_path, Wire(), spec=REASONING, thinking="high")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            generation,
            "reconstruct_provider",
            lambda *args, **kwargs: Cancelled(real(*args, **kwargs)),
        )
        session, scheduler = stores("cancelled", task, clock)
        conversation, _, task_id = admit(session, task, seed(tmp_path))
        done, _ = completion(session, task_id)
        scheduler.resume()
        assert done.wait(5)
    outcome = session.commit(lambda tx: tx.task(task_id)).to_tree()["state"]["outcome"]
    assert outcome["status"] != "faulted", outcome
    session.close(timeout=5)
    session, _ = stores("cancelled", task, clock)
    answer, version = stored_answer(session, conversation)
    assert answer.stop_reason.value == "aborted" and answer.content.value == "hel"
    assert (answer.thinking_level, version) == (None, 1)
