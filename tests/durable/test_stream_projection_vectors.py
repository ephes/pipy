"""DE26 fixture. Pi 1.5 deferred pi.live snapshots, S6 facts and the UI reducer."""

from dataclasses import dataclass, replace
from datetime import datetime, timezone

import pytest
from de17_clock import Clock

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.events import (
    AgentRunSettled,
    AssistantTextDelta,
    MessageCompleted,
    ToolCallCompleted,
    ToolCallUpdated,
)
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessageUsage,
    AgentStopReason,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUsageCost,
    AgentUserMessage,
)
from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
from pipy_harness.native.agent.results import AgentUsage
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.completed_values import (
    ClosedRound,
    CompletedMessage,
    CompletedSnapshot,
    TerminalOutcome,
)
from pipy_harness.native.durable.event_projection import CommittedEventProjection
from pipy_harness.native.durable.generation import _record_usage
from pipy_harness.native.models import ProviderResult, ProviderToolCall
from pipy_harness.native.ui.state import (
    RenderBufferedAssistantText,
    RenderToolResult,
    StreamAssistantText,
    StreamToolOutput,
    UiState,
    reduce,
)
from pipy_harness.status import HarnessStatus


@dataclass(frozen=True)
class Progress:
    """Full replacement for the one active provider attempt or tool slot."""

    text: str
    output_tokens: int = 0
    call: AgentToolCall | None = None


@dataclass(frozen=True)
class Snapshot:
    revision: int
    completed: CompletedSnapshot
    live: Progress | None = None


class DeferredLive:
    """Model one existing latest/initial pi.live document on an idle Session line."""

    def __init__(self, clock, stored):
        self.clock = clock
        self.stored = self.visible = stored
        self.deadline = None

    def progress(self, live):
        self.visible = replace(
            self.visible, revision=self.visible.revision + 1, live=live
        )
        if self.deadline is None:

            def due():
                if self.deadline is timer:
                    self.flush()

            timer = self.clock.arm(100, due)
            self.deadline = timer

    def flush(self):
        if self.deadline is not None:
            self.deadline.disarm()
            self.deadline = None
        self.stored = self.visible

    def commit(self, *, reads_live, writes):
        # Watching, or a read-only transaction, cannot force a store. A
        # writing transaction which acquires pi.live includes it in its batch.
        if reads_live and writes:
            self.flush()

    def terminal(self, completed):
        self.visible = Snapshot(self.visible.revision + 1, completed)
        self.flush()

    def recover_provider_attempt(self):
        # One synthetic request has a stable run/task link in this vector.
        # Convert only the stored attempt, clearing pi.live with its receipt.
        frame = self.stored
        if frame.live is None:
            return
        assert frame.live.call is None
        tokens = frame.live.output_tokens
        message = AgentAssistantMessage(
            ProductContent(frame.live.text),
            stop_reason=AgentStopReason.ABORTED,
            usage=AgentMessageUsage(output=tokens, total_tokens=tokens),
            provider="fixture",
            model="model",
        )
        entry = CompletedMessage(
            frame.completed.conversation_id,
            4,
            frame.revision + 1,
            3,
            OwnedJson(encode_canonical(message)),
        )
        ledger = {"models": {}, "tools": {}, "settlements": {}}
        _record_usage(ledger, "request-1", entry.entry_id, message)
        self.terminal(
            replace(
                frame.completed,
                messages=(*frame.completed.messages, entry),
                revision=entry.commit_seq,
                publication_seq=entry.commit_seq,
                usage=OwnedJson(ledger),
            )
        )

    def unload(self):
        self.flush()
        self.visible = self.stored

    def close(self):
        self.flush()

    def crash_reopen(self):
        return DeferredLive(Clock(self.clock.now), self.stored)


class Reader:
    """Apply complete facts once; replace a separate, disposable progress row."""

    def __init__(self, cid):
        self.projection = CommittedEventProjection(cid, self)
        self.state = UiState()
        self.events = []
        self.rows = []
        self.paint = ()
        self.revision = -1

    def emit(self, event):
        self.events.append(event)
        self.state, decisions = reduce(self.state, event)
        self.rows.extend(decisions)

    def read(self, snapshot):
        if snapshot.revision <= self.revision:
            return
        self.projection.apply(snapshot.completed)
        self.paint = ()
        live = snapshot.live
        if live is not None:
            content = ProductContent(live.text)
            event = (
                AssistantTextDelta(0, content)
                if live.call is None
                else ToolCallUpdated(0, live.call, content)
            )
            _, self.paint = reduce(self.state, event)
        self.revision = snapshot.revision


def packed(value):
    return OwnedJson(encode_canonical(value))


def input_snapshot():
    user = CompletedMessage(
        1, 2, 1, None, packed(AgentUserMessage(ProductContent("go")))
    )
    return Snapshot(1, CompletedSnapshot(1, 1, 1, (user,), (), (), None))


def tool_run():
    # One synthetic run, two different usage samples, and one tool receipt.
    baseline = input_snapshot().completed
    cid, parent = baseline.conversation_id, 3
    call = AgentToolCall("call-1", "read", ProductContent("{}"))
    when = datetime(2026, 12, 1, tzinfo=timezone.utc)

    def answer(entry_id, seq, text, usage, calls=()):
        sample = {
            "input_tokens": usage.input + usage.cache_read,
            "output_tokens": usage.output,
            "reasoning_tokens": usage.reasoning,
            "cached_tokens": usage.cache_read,
        }
        response = ProviderResult(
            HarnessStatus.SUCCEEDED,
            "fixture",
            "model",
            when,
            when,
            final_text=text,
            usage=sample,
            tool_calls=tuple(
                ProviderToolCall(
                    c.provider_correlation_id, c.tool_name, c.arguments_json.value
                )
                for c in calls
            ),
        )
        message = AgentAssistantMessage(
            ProductContent(text), calls, usage=usage, provider="fixture", model="model"
        )
        return CompletedMessage(
            cid,
            entry_id,
            seq,
            parent,
            packed(message),
            packed(ProviderTurnOutcome(response)),
        )

    first = answer(
        4,
        2,
        "reading",
        AgentMessageUsage(
            input=22,
            output=13,
            reasoning=4,
            cache_read=6,
            total_tokens=41,
            cost=AgentUsageCost(output=0.25, total=0.25),
        ),
        (call,),
    )
    result = AgentToolResultMessage(
        "pipy-tool-request-1", "read", ProductContent("receipt"), "call-1"
    )
    tool = CompletedMessage(cid, 6, 3, 5, packed(result))
    last = answer(
        7,
        4,
        "finished",
        AgentMessageUsage(
            input=10,
            output=7,
            reasoning=2,
            cache_read=2,
            total_tokens=19,
            cost=AgentUsageCost(output=0.125, total=0.125),
        ),
    )
    outcome = TerminalOutcome(
        parent,
        "pi.generation",
        1,
        OwnedJson({"status": "completed", "result": {"entryId": last.entry_id}}),
    )
    return replace(
        baseline,
        revision=4,
        publication_seq=4,
        messages=(*baseline.messages, first, tool, last),
        rounds=(ClosedRound(4, (6,)),),
        outcomes=(outcome,),
    )


@pytest.mark.parametrize(
    "cut", ["before-store", "reader", "deadline", "close", "unload"]
)
@pytest.mark.parametrize(
    "call",
    [None, AgentToolCall("call-1", "read", ProductContent("{}"))],
    ids=["assistant", "tool"],
)
def test_crash_reopens_at_last_store_of_progress(cut, call):
    baseline = input_snapshot()
    clock = Clock(0)
    host = DeferredLive(clock, baseline)
    host.progress(Progress("first", 1, call))
    clock.advance_to(99)
    clock.fire_due()
    host.progress(Progress("coalesced", 4, call))
    host.commit(reads_live=True, writes=False)
    host.commit(reads_live=False, writes=True)
    assert host.stored == baseline
    old_timer = host.deadline
    stored_progress = host.visible
    if cut == "reader":
        host.commit(reads_live=True, writes=True)
    elif cut == "deadline":
        clock.advance_to(100)
        clock.fire_due()
    elif cut == "close":
        host.close()
    elif cut == "unload":
        host.unload()
    if cut not in ("close", "before-store"):
        host.progress(Progress("unstored suffix", 9, call))
        old_timer.late_fire()  # A queued callback from the previous window.
    reopened = host.crash_reopen()
    assert reopened.visible == (baseline if cut == "before-store" else stored_progress)
    assert reopened.visible.completed.outcomes == ()
    assert reopened.visible.completed.usage is None
    assert (reopened.visible.live.output_tokens if reopened.visible.live else 0) == (
        0 if cut == "before-store" else 4
    )

    if call is None:
        reopened.recover_provider_attempt()
        recovered = reopened.crash_reopen()
        recovered.recover_provider_attempt()
        assert recovered.stored == reopened.stored
        facts = recovered.stored.completed
        reader = Reader(facts.conversation_id)
        reader.read(recovered.stored)
        reader.read(replace(recovered.stored, revision=recovered.stored.revision + 1))
        assert [
            r.text for r in reader.rows if isinstance(r, RenderBufferedAssistantText)
        ] == ([] if cut == "before-store" else ["coalesced"])
        if cut == "before-store":
            assert facts.messages == baseline.completed.messages and facts.usage is None
        else:
            _, entry = facts.messages
            aborted = entry.decode()
            assert aborted.stop_reason is AgentStopReason.ABORTED
            assert aborted.content == ProductContent("coalesced")
            ledger = facts.usage.thaw()
            assert ledger["settlements"] == {"request-1": entry.entry_id}
            assert ledger["models"]["fixture/model"]["output"] == 4


def test_slow_reader_and_terminal_replacement():
    baseline, final = input_snapshot(), tool_run()
    cid, parent = final.conversation_id, final.outcomes[0].task_id
    host = DeferredLive(Clock(0), baseline)
    fast, slow = Reader(cid), Reader(cid)
    fast.read(baseline)
    host.progress(Progress("a", 1))
    fast.read(host.visible)
    assert fast.paint == (StreamAssistantText("a"),)
    host.progress(Progress("revised text", 4))
    for reader in fast, slow:
        reader.read(host.visible)
        assert reader.paint == (StreamAssistantText("revised text"),)
        assert reader.projection.delivered == {
            f"entry:{baseline.completed.messages[0].entry_id}"
        }

    # The tool starts after the committed assistant. A watcher can see full
    # replacement output for a pending slot without seeing a result receipt.
    assistant = final.messages[1]
    host.terminal(
        replace(
            baseline.completed,
            messages=final.messages[:2],
            revision=2,
            publication_seq=assistant.commit_seq,
        )
    )
    call = assistant.decode().tool_calls[0]
    host.progress(Progress("pending output", call=call))
    fast.read(host.visible)
    assert fast.paint == (StreamToolOutput("pending output"),)
    held = host.visible
    for reader in fast, slow:
        accepted = [
            e.message
            for e in reader.events
            if isinstance(e, MessageCompleted)
            and isinstance(e.message, AgentUserMessage)
        ]
        assert accepted == [baseline.completed.messages[0].decode()]
        assert not any(
            isinstance(e, (ToolCallCompleted, AgentRunSettled)) for e in reader.events
        )

    host.terminal(final)
    for reader in fast, slow:
        reader.read(host.visible)
        reader.read(held)  # delayed paint from before terminal replacement
        reader.read(host.crash_reopen().visible)
        assert reader.paint == ()
        # New watch publication of the same facts exercises the S6 cursor.
        reader.read(replace(host.visible, revision=host.visible.revision + 1))
        assert reader.projection.delivered == {
            *(f"entry:{m.entry_id}" for m in final.messages),
            # The call's start is its task's fact (DE43f2).
            *(
                f"tool:{m.by_task_id}"
                for m in final.messages
                if type(m.decode()) is AgentToolResultMessage
                and m.by_task_id not in (None, parent)
            ),
            f"round:{assistant.entry_id}",
            f"outcome:{parent}",
        }
        assert [
            r.output_text for r in reader.rows if isinstance(r, RenderToolResult)
        ] == ["receipt"]
        assert [
            r.text for r in reader.rows if isinstance(r, RenderBufferedAssistantText)
        ] == [
            assistant.decode().content.value,
            final.messages[-1].decode().content.value,
        ]
        settlements = [
            e.result.usage for e in reader.events if isinstance(e, AgentRunSettled)
        ]
        assert settlements == [AgentUsage(40, 20, 6, 8, 0, 0.375)]
    assert fast.rows == slow.rows
