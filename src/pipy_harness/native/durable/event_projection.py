"""Committed completed facts as the agent loop's events (pre-DE26 skeleton).

``CommittedEventProjection`` turns the replacement snapshots of
``observe_completed()`` into the existing ``AgentEvent`` vocabulary for an
``AgentEventSink``, so the controller, reducer, TUI and serializers need no
second vocabulary (``docs/durable-loop-integration-design.md``, section 4.3).
It reads only committed snapshots, never scheduler state, and runs no effect.

Every event belongs to one committed fact with a stable key in its
conversation (``entry:<id>``, ``round:<assistant entry id>``,
``outcome:<task id>``, ``attempt:<task id>``). A fact's events are emitted together, once: the
projection skips facts whose key it has delivered, so a redelivered or
reconnected snapshot emits nothing again. The keys are the caller's cursor;
a caller that persists them after each delivered fact and passes them back on
reopen gets each event once across a crash, except for a fact whose delivery
the crash itself cut, which is delivered again (at least once, as DE09's
consumer ledger).

Order: new facts are emitted in the snapshot's committed order, which is
commit order except within a tool round, where the projection follows the
committed round order (the loop's call order) and holds results behind an
unfinished earlier call. The opt-in durable TUI (DE42,
``native/ui/durable_transcript.py``) is its first product consumer; JSON/RPC
is DE43. Plain queued inputs are attributed through their committed run
links (DE43c2).

A host's display-only entries (``snapshot.displays``, DE43f) have no agent
event; a caller that draws them passes ``on_display``, which receives each
one once under its ``entry:<id>`` key, before the first new fact committed
after it.

A call a tool task ran projects its start under ``tool:<task id>`` and its
result under the result's ``entry:<id>`` (DE43f2), so a client that saw the
start while the call ran skips it in a replay. With ``live=True`` (the RPC
writer) the projection also follows the running round of each snapshot
(``snapshot.tools`` / ``nested_tools``, Pi ``pi.live``): a call's start once
its task runs and every earlier call of its round has shown its result (the
calls of a parallel round run together, DE25e, and a live stream keeps the
call order its replay has); an update (``ToolCallUpdated``) whenever its committed
progress changed, which is a presentation of the current progress and not a
fact (``ProjectedEvent.fact`` is false, no key is delivered; a reopened
projection shows the current progress once); and a nested call's start
(``nested:<task id>``), updates and end (``nested-end:<task id>``) while its
caller runs. Pi removes a call's nested slots when it settles, so a replay
of a settled call shows no nested events.

An operator retry (DE19c) is an attempt of the run it retries: the
snapshot's run links name that run, so its generation's facts project as a
new loop run over the retried run's input (``attempt:<task id>`` starts it;
the input's own message is not emitted again), whatever later runs came
between.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from pipy_harness.native.agent.content import ProductContent, ToolPartialResult
from pipy_harness.native.agent.events import (
    AgentEvent,
    AgentRunCompleted,
    AgentRunSettled,
    AgentRunStarted,
    MessageCompleted,
    MessageStarted,
    NestedToolCallCompleted,
    NestedToolCallStarted,
    NestedToolCallUpdated,
    RunCancelled,
    ToolCallCompleted,
    ToolCallStarted,
    ToolCallUpdated,
    TurnCompleted,
    TurnStarted,
)
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentStopReason,
    AgentToolCall,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.nested_status import NestedCallStatus
from pipy_harness.native.agent.ports import AgentEventSink
from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
from pipy_harness.native.agent.results import (
    AgentCancellationReason,
    AgentFailure,
    AgentRunOutcome,
    AgentRunResult,
    AgentTurnOutcome,
    AgentUsage,
)
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.agent.usage import (
    AgentProviderUsageSample,
    AgentUsageAccumulator,
)

from .canonical_codec import decode_canonical
from .completed_projection import CompletedWatch
from .completed_values import (
    CompletedDisplay,
    CompletedMessage,
    CompletedSnapshot,
    TerminalOutcome,
)
from .generation_tasks import GENERATION_NAME
from .live_tools import NestedToolSlot, ToolProgress, ToolSlot
from .tool_output_values import project_tool_output
from .tool_values import read_native_tool_output


@dataclass(frozen=True, slots=True)
class ProjectedEvent:
    """One emitted event with the committed fact it belongs to.

    ``seq`` is the fact's commit sequence: the entry's own for a message,
    the round's last committed result for a closed round, and for a run
    outcome, which has no entry, the publication that made it visible (the
    latest message's sequence in a baseline), so an outcome's sequence is a
    lower bound tied to the snapshot that showed it. It is not an ordering
    key: a tool round's results follow the round order, not their commits.
    """

    conversation_id: int
    key: str
    seq: int
    event: AgentEvent
    # False for a live progress update (DE43f2): it shows the current
    # committed progress and is not a fact; ``key`` names its call's task.
    fact: bool = True


@dataclass(slots=True)
class _Run:
    user: AgentUserMessage
    messages: list[AgentTranscriptMessage]
    turn: int = -1
    task_id: int | None = None
    calls: dict[str, Any] | None = None
    assistant: AgentAssistantMessage | None = None
    samples: list[CompletedMessage] | None = None
    cancelled: AgentCancellationReason | None = None
    input_id: int = 0
    # An operator retry's generation (DE19c): the run is its attempt.
    attempt: int | None = None


class CommittedEventProjection:
    """Emit each committed fact's events once, in committed order."""

    def __init__(
        self,
        conversation_id: int,
        sink: AgentEventSink,
        *,
        delivered: Iterable[str] = (),
        on_delivered: Callable[[str], None] | None = None,
        on_display: Callable[[CompletedDisplay], None] | None = None,
        live: bool = False,
    ) -> None:
        """``delivered`` are the keys a previous projection emitted;
        ``on_delivered`` is called with each fact's key after its events, so
        the caller can persist its cursor fact by fact. ``on_display``
        receives each display-only entry once, in commit order among the
        facts; without it they are skipped. ``live`` follows the running
        round (module docstring)."""
        self._cid = conversation_id
        self._sink = sink
        self._delivered = set(delivered)
        self._on_delivered = on_delivered
        self._on_display = on_display
        self._live = live
        # The last progress shown per task (live updates, not facts).
        self._shown: dict[int, tuple[str, object]] = {}
        # Calls (tool-calling answer, call ID) whose start this projection
        # wrote live: a result their generation wrote for them (an aborted
        # round's synthetic result) then writes only its end.
        self._started: set[tuple[int, str]] = set()

    @property
    def delivered(self) -> frozenset[str]:
        """Keys of the facts whose events this projection has emitted."""
        return frozenset(self._delivered)

    def apply(self, snapshot: CompletedSnapshot) -> tuple[ProjectedEvent, ...]:
        """Emit the events of every fact not delivered yet; return them."""

        if snapshot.conversation_id != self._cid:
            raise ValueError("snapshot belongs to another conversation")
        if any(m.conversation_id != self._cid for m in snapshot.messages):
            # A fork's snapshot inherits its parent's messages (DE30f); their
            # runs and outcomes are the parent's, so RPC refuses it until
            # DE43 projects a fork. The TUI feed draws them as restored
            # history and passes only the fork's own part (DE42u1).
            raise ValueError("a fork's inherited history is not projected")
        emitted: list[ProjectedEvent] = []
        facts, turns, combined = _facts(snapshot)
        displays = (
            []
            if self._on_display is None
            else [
                d
                for d in snapshot.displays
                if f"entry:{d.entry_id}" not in self._delivered
            ]
        )
        for key, seq, events in facts:
            while displays and displays[0].commit_seq < seq:
                self._display(displays.pop(0))
            if key in self._delivered:
                continue
            if combined.get(key) in self._started:
                # Its start was written while the call ran (review round 1).
                events = events[1:]
            for event in events:
                self._sink.emit(event)
                emitted.append(ProjectedEvent(self._cid, key, seq, event))
            self._done(key)
        for display in displays:
            self._display(display)
        if self._live:
            self._follow(snapshot, turns, emitted)
        return tuple(emitted)

    def _emit(
        self,
        emitted: list[ProjectedEvent],
        key: str,
        seq: int,
        event: AgentEvent,
        *,
        fact: bool = True,
    ) -> None:
        self._sink.emit(event)
        emitted.append(ProjectedEvent(self._cid, key, seq, event, fact))

    def _follow(
        self,
        snapshot: CompletedSnapshot,
        turns: dict[str, tuple[int, AgentToolCall]],
        emitted: list[ProjectedEvent],
    ) -> None:
        """The running round's starts, progress and nested calls.

        A call shows once every earlier call of its round has shown its
        result: the calls of a parallel round run together (DE25e), and a
        live stream keeps the call order a replay of the same facts has. A
        call that runs nested calls shows with its first one (a replay has
        no nested facts, and they end with their caller), and a shown call
        stays shown."""
        seq = _derived(snapshot)
        live: set[int] = set()
        tops = _tops(snapshot)
        # Calls with a nested call that writes events (not an explicit key).
        callers = {
            tops[nested.task_id]
            for nested in snapshot.nested_tools
            if _nested_start(0, nested) is not None
        }
        held = {
            call_id
            for call_id in _held(snapshot.tools, self._delivered)
            if call_id not in callers
        } - {
            slot.call_id
            for slot in snapshot.tools
            if f"tool:{slot.task_id}" in self._delivered
        }
        for slot in snapshot.tools:
            found = None if slot.call_id in held else turns.get(slot.call_id)
            if found is None or slot.task_id is None or slot.status == "pending":
                continue
            turn, call = found
            key = f"tool:{slot.task_id}"
            if key not in self._delivered:
                self._emit(emitted, key, seq, ToolCallStarted(turn, call))
                self._done(key)
            self._started.add((slot.assistant_id, slot.call_id))
            if slot.status == "running" and slot.progress is not None:
                live.add(slot.task_id)
                update = self._update(slot.task_id, slot.progress)
                if update is not None:
                    changed = ToolCallUpdated(turn, call, update)
                    self._emit(emitted, key, seq, changed, fact=False)
        for nested in snapshot.nested_tools:
            caller = tops[nested.task_id]
            top = None if caller in held else turns.get(caller)
            if top is not None and self._follow_nested(top[0], nested, seq, emitted):
                live.add(nested.task_id)
        for task_id in set(self._shown) - live:
            del self._shown[task_id]

    def _follow_nested(
        self,
        turn: int,
        nested: NestedToolSlot,
        seq: int,
        emitted: list[ProjectedEvent],
    ) -> bool:
        """A nested call's start, progress and end; True while it runs."""
        begun = _nested_start(turn, nested)
        if begun is None:
            return False
        call = begun.call
        key = f"nested:{nested.task_id}"
        if key not in self._delivered:
            self._emit(emitted, key, seq, begun)
            self._done(key)
        running = nested.status == "running" and nested.progress is not None
        if running:
            assert nested.progress is not None
            update = self._update(nested.task_id, nested.progress)
            if update is not None:
                progressed = NestedToolCallUpdated(
                    turn, nested.parent_call_id, call, update
                )
                self._emit(emitted, key, seq, progressed, fact=False)
        end = f"nested-end:{nested.task_id}"
        if nested.status == "done" and end not in self._delivered:
            self._emit(emitted, end, seq, _nested_end(turn, call, nested))
            self._done(end)
        return running

    def _update(self, task_id: int, progress: ToolProgress) -> ToolPartialResult | None:
        """The call's partial result when its committed progress changed."""
        details = NO_TOOL_DETAILS if progress.details is None else progress.details
        shown = (progress.output, details)
        if self._shown.get(task_id, ("", NO_TOOL_DETAILS)) == shown:
            # Unchanged, or nothing reported yet (a fresh attempt's empty
            # progress): no update, as a tool that reports nothing.
            return None
        self._shown[task_id] = shown
        return ToolPartialResult(
            progress.output,
            details=NO_TOOL_DETAILS
            if progress.details is None
            else progress.details.thaw(),
        )

    def _display(self, display: CompletedDisplay) -> None:
        assert self._on_display is not None
        self._on_display(display)
        self._done(f"entry:{display.entry_id}")

    def _done(self, key: str) -> None:
        self._delivered.add(key)
        if self._on_delivered is not None:
            self._on_delivered(key)

    def attach(self, watch: CompletedWatch) -> None:
        """Project the watch's baseline now and each later snapshot.

        Call on the watch's loop before ``watch.start``; the watch then owns
        delivery, coalescing and its end, as for any listener.
        """

        self.apply(watch.snapshot)

        async def listen(snapshot: CompletedSnapshot) -> None:
            self.apply(snapshot)

        watch.start(listen)


Fact = tuple[str, int, tuple[AgentEvent, ...]]


def _held(slots: Iterable[ToolSlot], delivered: set[str]) -> set[str]:
    """The calls behind the first call of the round whose result has not
    shown: they run beside it (DE25e) and show after it."""
    ordered = list(slots)
    for index, slot in enumerate(ordered):
        if f"entry:{slot.entry_id}" not in delivered:
            return {later.call_id for later in ordered[index + 1 :]}
    return set()


def _nested_start(turn: int, nested: NestedToolSlot) -> NestedToolCallStarted | None:
    """A nested call's start event, or ``None`` for a call made with an
    explicit key (not a positive integer): it has no nested event identity
    in the ordinary vocabulary; the SDK view still shows its slot."""
    try:
        call = AgentToolCall(
            nested.call_id,
            nested.name,
            ProductContent(json.dumps(nested.arguments.thaw())),
        )
        return NestedToolCallStarted(turn, nested.parent_call_id, call)
    except (TypeError, ValueError):
        return None


def _tops(snapshot: CompletedSnapshot) -> dict[int, str]:
    """Each nested call's top-level call of the round, through the stored
    parent task links (a provider call ID may itself contain ``/``); the
    nested call ID's first part when the links do not reach the round."""
    round_calls = {
        slot.task_id: slot.call_id for slot in snapshot.tools if slot.task_id
    }
    parents = {
        nested.task_id: nested.parent_task_id for nested in snapshot.nested_tools
    }
    found: dict[int, str] = {}
    for nested in snapshot.nested_tools:
        task, seen = nested.parent_task_id, {nested.task_id}
        while task not in round_calls and task in parents and task not in seen:
            seen.add(task)
            task = parents[task]
        found[nested.task_id] = round_calls.get(task, nested.call_id.split("/", 1)[0])
    return found


def _derived(snapshot: CompletedSnapshot) -> int:
    """The publication that made the snapshot visible (``ProjectedEvent.seq``
    of a fact without its own entry)."""
    latest = max((m.commit_seq for m in snapshot.messages), default=0)
    return latest if snapshot.publication_seq is None else snapshot.publication_seq


def _nested_end(turn: int, call: AgentToolCall, slot: NestedToolSlot) -> AgentEvent:
    """A done nested call's end from the result its caller received."""
    summary = slot.summary
    assert summary is not None
    seconds = None if summary.duration_ms is None else summary.duration_ms / 1000
    if slot.result is None:
        result = AgentToolResultMessage(
            call.provider_correlation_id,
            call.tool_name,
            ProductContent(summary.error or ""),
            call.provider_correlation_id,
            is_error=True,
        )
        status = NestedCallStatus.UNFINISHED
    else:
        tree, outcome = read_native_tool_output(slot.result.thaw())
        result = replace(
            project_tool_output(tree, outcome),
            provider_correlation_id=call.provider_correlation_id,
            tool_name=call.tool_name,
        )
        status = NestedCallStatus.SETTLED
    return NestedToolCallCompleted(
        turn, slot.parent_call_id, call, result, status, seconds or 0.0, seconds
    )


def _facts(
    snapshot: CompletedSnapshot,
) -> tuple[
    list[Fact], dict[str, tuple[int, AgentToolCall]], dict[str, tuple[int, str]]
]:
    """Every committed fact of the snapshot with its events, in order; the
    turn and call of every projected model call by call ID (the latest
    round's); and the combined start-and-end result facts by key."""

    users = [type(m.decode()) is AgentUserMessage for m in snapshot.messages]
    # With every generation's run on record (DE19c), an input that opens its
    # own run may follow another input directly: the earlier run ended
    # before committing an assistant.
    starts = _run_inputs(snapshot)
    # A boundary can start a successor with several inputs, or place a
    # steer into the current run. Attribute only entries the run owns.
    additional = {
        entry: link.input_entry_id
        for link in snapshot.runs
        for entry in link.additional_input_entries
    }
    placed = starts.union(additional)
    if any(
        # An extension's custom message a run took as its input (DE44zg)
        # is that run's user message; other application entries are not.
        (message.application and (message.custom is None or not user))
        or (user and message.by_task_id is not None and message.entry_id not in placed)
        for message, user in zip(snapshot.messages, users, strict=True)
    ) or any(
        a and b and later.entry_id not in placed
        for a, b, later in zip(users, users[1:], snapshot.messages[1:], strict=False)
    ):
        raise ValueError("boundary-placed entries are not projected")
    by_entry = {m.entry_id: m for m in snapshot.messages}
    for outcome in snapshot.outcomes:
        value = outcome.outcome.thaw()
        entry = (
            value.get("result", {}).get("entryId")
            if outcome.kind == GENERATION_NAME and type(value) is dict
            else None
        )
        answer = by_entry.get(entry) if type(entry) is int else None
        decoded = None if answer is None else answer.decode()
        if type(decoded) is AgentAssistantMessage and decoded.tool_calls:
            # A queued reset ended the run after tools without an answer; the
            # unanswered settlement is not in the completed snapshot.
            raise ValueError("a run ended at a queued reset is not projected")
    builder = _Facts(snapshot, additional)
    for message in snapshot.messages:
        builder.add(message)
    return builder.finish(), builder.turns, builder.combined


def _run_inputs(snapshot: CompletedSnapshot) -> frozenset[int]:
    """The input entries that open a run, when every generation's run is known."""
    links = {link.task_id: link for link in snapshot.runs}
    generations = [o.task_id for o in snapshot.outcomes if o.kind == GENERATION_NAME]
    if not links or any(task_id not in links for task_id in generations):
        return frozenset()
    return frozenset(
        link.input_entry_id for link in links.values() if link.task_id == link.run_id
    )


class _Facts:
    def __init__(self, snapshot: CompletedSnapshot, additional: dict[int, int]) -> None:
        self.additional = additional
        self.closed = {r.assistant_id: r.result_ids for r in snapshot.rounds}
        self.outcomes = {
            o.task_id: o for o in snapshot.outcomes if o.kind == GENERATION_NAME
        }
        claimed = {
            m.by_task_id
            for m in snapshot.messages
            if m.provider_outcome is not None and m.by_task_id is not None
        }
        self.values = {m.entry_id: m.decode() for m in snapshot.messages}
        links = {link.task_id: link for link in snapshot.runs}
        # Retry generations and the input entry of the run each retries.
        self.retries = {
            task_id: link.input_entry_id
            for task_id, link in links.items()
            if link.task_id != link.run_id
        }
        inputs = [
            m.entry_id
            for m in snapshot.messages
            if type(self.values[m.entry_id]) is AgentUserMessage
        ]
        # A generation belongs to the last input before it: entries and tasks
        # share one global id sequence and a generation is created after the
        # input it answers. An operator retry of an earlier run's retryable
        # (failed, faulted or aborted) generation may be created after a
        # later input, and the snapshot does not say what a generation
        # retries, so no generation is attributed to a run after such an
        # earlier generation: it is refused until DE18/DE19's run records.
        # With every generation's run on record (DE19c) a retry is known.
        known = all(task_id in links for task_id in self.outcomes)
        self.retryable = [
            task_id
            for task_id, outcome in self.outcomes.items()
            if _status(outcome) in _RETRYABLE and not known
        ]
        # Generations that ended before committing an assistant (for example
        # at the restart limit in their prepare phase), by run.
        self.unclaimed: dict[int, list[int]] = {}
        # Retry generations that ended before committing an assistant.
        self.unclaimed_attempts = [
            task_id
            for task_id in sorted(self.outcomes)
            if task_id in self.retries and task_id not in claimed
        ]
        for task_id in sorted(self.outcomes):
            if task_id in claimed or task_id in self.retries:
                continue
            owner = (
                links[task_id].input_entry_id
                if task_id in links
                else max((i for i in inputs if i < task_id), default=None)
            )
            if owner is None:
                raise ValueError("a generation before any input is not projected")
            self.attributable(owner)
            self.unclaimed.setdefault(owner, []).append(task_id)
        latest = max((m.commit_seq for m in snapshot.messages), default=0)
        self.derived = (
            latest if snapshot.publication_seq is None else snapshot.publication_seq
        )
        self.facts: list[Fact] = []
        self.turns: dict[str, tuple[int, AgentToolCall]] = {}
        # Combined start-and-end facts by key: (answer entry, call ID).
        self.combined: dict[str, tuple[int, str]] = {}
        self.run: _Run | None = None
        self.round: tuple[int, tuple[int, ...]] | None = None
        self.results: list[AgentToolResultMessage] = []
        self.round_seq = 0

    def attributable(self, input_id: int) -> None:
        if any(earlier < input_id for earlier in self.retryable):
            raise ValueError(
                "a generation that may retry an earlier run is not projected"
            )

    def first_answer(self, run: _Run, task_id: int) -> None:
        if task_id < run.input_id:
            # Created before this run's input: an earlier run's generation.
            raise ValueError("an earlier run's generation is not projected")
        self.attributable(run.input_id)

    def start_attempt(self, task_id: int, seq: int) -> _Run:
        """A retry's loop run over the retried run's input (DE19c)."""
        if self.run is not None:
            self.settle(self.run)
            self.run = None
        self.flush_attempts(task_id)
        user = self.values.get(self.retries[task_id])
        if type(user) is not AgentUserMessage:
            raise ValueError("a retry's run input is not projected")
        run = _Run(
            user, [user], turn=0, input_id=self.retries[task_id], attempt=task_id
        )
        events = (AgentRunStarted(), TurnStarted(0))
        self.facts.append((f"attempt:{task_id}", seq, events))
        return run

    def flush_attempts(self, before: int | None = None) -> None:
        """Retries that ended without an assistant, created before ``before``."""
        while self.unclaimed_attempts and (
            before is None or self.unclaimed_attempts[0] < before
        ):
            task_id = self.unclaimed_attempts.pop(0)
            run = self.start_attempt(task_id, self.derived)
            run.task_id = task_id
            empty = AgentAssistantMessage(ProductContent(""))
            outcome = self.outcomes.pop(task_id)
            events = (TurnCompleted(0, AgentTurnOutcome.FAILED, empty),)
            end = _run_end(run, outcome)
            self.facts.append((f"outcome:{task_id}", self.derived, events + end))

    def enter_attempt(self, message: CompletedMessage, value: object) -> None:
        """A retry generation's first assistant starts its attempt."""
        task_id = message.by_task_id
        if (
            type(value) is AgentAssistantMessage
            and task_id in self.retries
            and (self.run is None or self.run.attempt != task_id)
        ):
            assert task_id is not None
            self.run = self.start_attempt(task_id, message.commit_seq)

    def add(self, message: CompletedMessage) -> None:
        value = self.values[message.entry_id]
        key = f"entry:{message.entry_id}"
        self.enter_attempt(message, value)
        if type(value) is AgentUserMessage:
            if message.entry_id in self.additional:
                self.join_input(key, message, value)
                return
            if self.run is not None:
                self.settle(self.run)
                self.run = None
            self.flush_attempts(message.entry_id)
            self.run = _Run(value, [value], turn=0, input_id=message.entry_id)
            events: tuple[AgentEvent, ...] = (
                AgentRunStarted(),
                TurnStarted(0),
                MessageStarted(0, value),
                MessageCompleted(0, value),
            )
            self.facts.append((key, message.commit_seq, events))
            return
        run = self.run
        if run is None:
            raise ValueError("committed facts start with an input")
        if type(value) is AgentAssistantMessage and (
            (run.task_id is not None and message.by_task_id != run.task_id)
            or (run.attempt is None and self.unclaimed.get(run.input_id))
        ):
            # An operator retry's new generation continues a run whose
            # generation ended (with or without an assistant, before or after
            # this one); its events wait for DE18/DE19's run records.
            raise ValueError("a second generation in one run is not projected")
        if type(value) is AgentAssistantMessage:
            if run.task_id is None:
                self.first_answer(run, message.by_task_id or 0)
            run.messages.append(value)
            run.samples = [*(run.samples or ()), message]
            self.facts.append(
                (key, message.commit_seq, _assistant(run, message, value))
            )
            if value.tool_calls:
                for call in value.tool_calls:
                    self.turns[call.provider_correlation_id] = (run.turn, call)
                self.round = (message.entry_id, self.closed.get(message.entry_id, ()))
                self.results = []
                self.round_seq = message.commit_seq
            return
        self.result(run, message, value)

    def join_input(
        self, key: str, message: CompletedMessage, value: AgentUserMessage
    ) -> None:
        run = self.run
        if run is None or run.input_id != self.additional[message.entry_id]:
            raise ValueError("boundary-placed input outside its run")
        # A postTools steer opens the next turn. Additional users
        # placed at the same boundary share that turn.
        joined: list[AgentEvent] = []
        if run.assistant is not None:
            run.turn += 1
            joined.append(TurnStarted(run.turn))
            run.assistant = None
        run.messages.append(value)
        joined.extend(
            (MessageStarted(run.turn, value), MessageCompleted(run.turn, value))
        )
        self.facts.append((key, message.commit_seq, tuple(joined)))

    def result(self, run: _Run, message: CompletedMessage, value: object) -> None:
        key = f"entry:{message.entry_id}"
        if type(value) is not AgentToolResultMessage or run.calls is None:
            raise ValueError("committed tool result outside a tool round")
        run.messages.append(value)
        call = run.calls[value.provider_correlation_id]
        started = ToolCallStarted(run.turn, call)
        ended = ToolCallCompleted(run.turn, value, *_durations(message))
        if message.by_task_id is not None and message.by_task_id != run.task_id:
            # A call its own task ran (DE25a): its start is a fact of the
            # task, which a live projection writes while the call runs.
            start = f"tool:{message.by_task_id}"
            self.facts.append((start, message.commit_seq, (started,)))
            self.facts.append((key, message.commit_seq, (ended,)))
        else:
            # A result the generation wrote (an older store's call, or an
            # aborted round's synthetic result): one fact.
            if self.round is not None:
                self.combined[key] = (self.round[0], call.provider_correlation_id)
            self.facts.append((key, message.commit_seq, (started, ended)))
        self.results.append(value)
        self.round_seq = max(self.round_seq, message.commit_seq)
        if self.round is not None and self.round[1][-1:] == (message.entry_id,):
            assert run.assistant is not None
            completed = TurnCompleted(
                run.turn,
                AgentTurnOutcome.SUCCEEDED,
                run.assistant,
                tuple(self.results),
            )
            self.facts.append((f"round:{self.round[0]}", self.round_seq, (completed,)))
            self.round = None

    def settle(self, run: _Run) -> None:
        events: tuple[AgentEvent, ...] = ()
        ended = [] if run.attempt is not None else self.unclaimed.pop(run.input_id, [])
        if len(ended) > 1 or (ended and run.task_id is not None):
            raise ValueError("a second generation in one run is not projected")
        if ended:
            # The loop's preparation failure: a failed turn without a message.
            run.task_id = ended[0]
            empty = AgentAssistantMessage(ProductContent(""))
            events = (TurnCompleted(0, AgentTurnOutcome.FAILED, empty),)
        if run.task_id is None or run.task_id not in self.outcomes:
            return
        outcome = self.outcomes.pop(run.task_id)
        end = _run_end(run, outcome)
        if run.samples and run.samples[-1].intermediate:
            last = run.messages[-1]
            assert isinstance(last, AgentAssistantMessage)
            if isinstance(end[0], RunCancelled):
                cancelled = TurnCompleted(run.turn, AgentTurnOutcome.CANCELLED, last)
                end = (end[0], cancelled, *end[1:])
            else:
                end = (TurnCompleted(run.turn, AgentTurnOutcome.FAILED, last), *end)
        self.facts.append((f"outcome:{outcome.task_id}", self.derived, events + end))

    def finish(self) -> list[Fact]:
        if self.run is not None:
            self.settle(self.run)
            self.run = None
        self.flush_attempts()
        return self.facts


def _assistant(
    run: _Run, message: CompletedMessage, value: AgentAssistantMessage
) -> tuple[AgentEvent, ...]:
    events: list[AgentEvent] = []
    if run.assistant is not None:
        run.turn += 1
        events.append(TurnStarted(run.turn))
        run.assistant = None
    if message.intermediate:
        run.task_id = message.by_task_id
        return (
            *events,
            MessageStarted(run.turn, AgentAssistantMessage(ProductContent(""))),
            MessageCompleted(run.turn, value),
        )
    run.assistant = value
    run.task_id = message.by_task_id
    run.calls = {call.provider_correlation_id: call for call in value.tool_calls}
    events.append(MessageStarted(run.turn, AgentAssistantMessage(ProductContent(""))))
    if value.stop_reason is AgentStopReason.ABORTED:
        # The loop's provider cancellation: the run is cancelled with the
        # adapter's reason before the aborted message.
        run.cancelled = _cancellation(message)
        return (
            *events,
            RunCancelled(run.cancelled),
            MessageCompleted(run.turn, value),
            TurnCompleted(run.turn, AgentTurnOutcome.CANCELLED, value),
        )
    events.append(MessageCompleted(run.turn, value))
    if not value.tool_calls:
        failed = value.stop_reason is AgentStopReason.ERROR
        events.append(
            TurnCompleted(
                run.turn,
                AgentTurnOutcome.FAILED if failed else AgentTurnOutcome.SUCCEEDED,
                value,
            )
        )
    return tuple(events)


def _provider_outcome(message: CompletedMessage) -> ProviderTurnOutcome | None:
    if message.provider_outcome is None:
        return None
    outcome = decode_canonical(message.provider_outcome.thaw())
    if type(outcome) is not ProviderTurnOutcome:
        raise ValueError("committed provider outcome is not a provider turn")
    return outcome


def _cancellation(message: CompletedMessage) -> AgentCancellationReason:
    outcome = _provider_outcome(message)
    if outcome is None or outcome.cancellation_reason is None:
        return AgentCancellationReason.PROVIDER_CANCELLED
    return outcome.cancellation_reason


def _durations(message: CompletedMessage) -> tuple[float | None, float | None]:
    """The committed tool run time; the row's own span is not committed, so
    both report how long the tool itself ran (Pi ``durationMs``)."""

    if message.tool_output is None:
        return None, None
    _, outcome = read_native_tool_output(message.tool_output.thaw())
    return outcome.execution_seconds, outcome.execution_seconds


# The generation outcomes an operator retry accepts
# (``resolution_policy.generation_retry``).
_RETRYABLE = frozenset({"failed", "faulted", "aborted"})


def _status(outcome: TerminalOutcome) -> object:
    tree = outcome.outcome.thaw()
    return tree.get("status") if type(tree) is dict else None


def _run_end(run: _Run, outcome: TerminalOutcome) -> tuple[AgentEvent, ...]:
    tree = outcome.outcome.thaw()
    status = _status(outcome)
    messages = tuple(run.messages)
    usage = _usage(messages, run.samples or ())
    if run.cancelled is not None:
        # The generation fails its task, but the loop's run is cancelled.
        result = AgentRunResult(
            AgentRunOutcome.CANCELLED,
            messages,
            usage,
            cancellation_reason=run.cancelled,
        )
        return AgentRunCompleted(result), AgentRunSettled(result)
    if status == "completed":
        result = AgentRunResult(AgentRunOutcome.SUCCEEDED, messages, usage)
        return AgentRunCompleted(result), AgentRunSettled(result)
    reason = _reason(tree, status)
    if status == "aborted":
        detail = ProductContent(reason)
        result = AgentRunResult(
            AgentRunOutcome.CANCELLED,
            messages,
            usage,
            cancellation_reason=AgentCancellationReason.OPERATOR_ABORT,
            cancellation_detail=detail,
        )
        return (
            RunCancelled(AgentCancellationReason.OPERATOR_ABORT, detail),
            AgentRunCompleted(result),
            AgentRunSettled(result),
        )
    failure = AgentFailure(f"durable_{status or 'unknown'}", ProductContent(reason))
    result = AgentRunResult(AgentRunOutcome.FAILED, messages, usage, failure)
    return AgentRunCompleted(result), AgentRunSettled(result)


def _reason(tree: Any, status: object) -> str:
    """The durable cause: the outcome's error message or its reason code."""

    if type(tree) is dict:
        error = tree.get("error")
        if type(error) is dict and type(error.get("message")) is str:
            return str(error["message"])
        if type(tree.get("reason")) is str:
            return str(tree["reason"])
    return f"The durable run ended {status or 'without a status'}"


def _usage(
    messages: tuple[AgentTranscriptMessage, ...],
    assistants: Iterable[CompletedMessage],
) -> AgentUsage:
    """The run's usage as the loop accumulates it: the raw provider samples
    of its committed provider outcomes, and the cost each assistant was
    priced at when it settled."""

    accumulator = AgentUsageAccumulator()
    for message in assistants:
        outcome = _provider_outcome(message)
        if outcome is None or outcome.result is None:
            # A cancelled provider turn adds no usage, as in the loop.
            continue
        accumulator.absorb(AgentProviderUsageSample.from_mapping(outcome.result.usage))
    cost = sum(
        message.usage.cost.total
        for message in messages
        if type(message) is AgentAssistantMessage and message.usage is not None
    )
    return replace(accumulator.agent_usage(), cost_usd=cost)
