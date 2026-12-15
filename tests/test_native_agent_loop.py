"""Headless characterization for one canonical provider/tool agent run."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from pipy_harness.native.agent.active_input import AgentActiveInput
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.events import (
    AgentEvent,
    AgentRunCompleted,
    AgentRunSettled,
    AssistantTextDelta,
    MessageCompleted,
    MessageStarted,
    ProviderFailed,
    RunCancelled,
    SteeringConsumed,
    ToolCallCompleted,
    ToolCallStarted,
    TurnCompleted,
    TurnStarted,
)
from pipy_harness.native.agent.loop import (
    AgentLoop,
    AgentLoopOutcome,
    AgentLoopRequestPreparation,
    AgentLoopRunInput,
)
from pipy_harness.native.agent.loop_policy import (
    AgentProviderStatusDecision,
    AgentToolPolicyAction,
    AgentToolPolicyDecision,
    AgentToolPolicyState,
)
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessage,
    AgentStopReason,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.ports import AgentEventSink
from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
    snapshot_provider_request,
)
from pipy_harness.native.agent.results import (
    AgentCancellationReason,
    AgentFailure,
    AgentRunOutcome,
    AgentTurnOutcome,
    AgentUsage,
)
from pipy_harness.native.agent.runtime_ports import (
    AgentQueuedInput,
    AgentQueuedInputKind,
    AgentQueuedInputPort,
    AgentUsagePublication,
)
from pipy_harness.native.agent.tools import (
    ToolExecutionInterruption,
    ToolExecutionOutcome,
    ToolInterruptWaiter,
    ToolReadinessWaiter,
)
from pipy_harness.native.agent.usage import AgentTokenPricing
from pipy_harness.native.models import ProviderRequest, ProviderResult, ProviderToolCall
from pipy_harness.native.tools.base import ToolDefinition, ToolOutputSink
from pipy_harness.status import HarnessStatus

_TOOL = ToolDefinition(
    name="fixture",
    description="Headless fixture tool.",
    input_schema={
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
)


class _StringSubclass(str):
    """Construct invalid provider/product values without unchecked typing."""


class _QueuedInputs:
    def __init__(
        self,
        values: Sequence[AgentQueuedInput] = (),
        *,
        order: list[str] | None = None,
    ) -> None:
        self._values = list(values)
        self._order = order
        self.calls = 0

    def take_next(self) -> AgentQueuedInput | None:
        self.calls += 1
        if self._order is not None:
            self._order.append("queue:take_next")
        return self._values.pop(0) if self._values else None


class _DatetimeSubclass(datetime):
    """Exercise exact datetime validation on provider-owned results."""


class _ProviderToolCallSubclass(ProviderToolCall):
    """Exercise exact nested tool-call validation."""


def _provider_result(
    text: str = "done",
    *,
    calls: tuple[ProviderToolCall, ...] = (),
    status: HarnessStatus = HarnessStatus.SUCCEEDED,
    usage: dict[str, object] | None = None,
) -> ProviderResult:
    now = datetime.now(UTC)
    return ProviderResult(
        status=status,
        provider_name="fake",
        model_id="fake-model",
        started_at=now,
        ended_at=now,
        final_text=text if status is HarnessStatus.SUCCEEDED else None,
        usage=usage,
        error_type="FixtureProviderError"
        if status is not HarnessStatus.SUCCEEDED
        else None,
        error_message="provider failed"
        if status is not HarnessStatus.SUCCEEDED
        else None,
        tool_calls=calls,
    )


def _provider_call(
    correlation_id: str,
    *,
    name: str = "fixture",
    arguments: str = "{}",
) -> ProviderToolCall:
    return ProviderToolCall(correlation_id, name, arguments)


def _tool_result(
    call: AgentToolCall,
    content: str = "tool result",
    *,
    is_error: bool = False,
) -> AgentToolResultMessage:
    return AgentToolResultMessage(
        tool_request_id=f"pipy-tool-{call.provider_correlation_id}",
        tool_name=call.tool_name,
        content=ProductContent(content),
        is_error=is_error,
        provider_correlation_id=call.provider_correlation_id,
    )


class _EventSink:
    def __init__(
        self, order: list[str], fail_on: type[AgentEvent] | None = None
    ) -> None:
        self.events: list[AgentEvent] = []
        self._order = order
        self._fail_on = fail_on

    def emit(self, event: AgentEvent) -> None:
        self._order.append(f"event:{type(event).__name__}")
        if self._fail_on is not None and isinstance(event, self._fail_on):
            raise RuntimeError("event callback failed")
        self.events.append(event)


class _UsagePublisher:
    def __init__(self, order: list[str], *, fail: bool = False) -> None:
        self.publications: list[AgentUsagePublication] = []
        self._order = order
        self._fail = fail

    def publish(self, publication: AgentUsagePublication) -> None:
        self._order.append("usage:publish")
        if self._fail:
            raise RuntimeError("usage callback failed")
        self.publications.append(publication)


class _RequestSource:
    def __init__(
        self,
        order: list[str],
        *,
        authorized_names: tuple[str, ...] | None = None,
    ) -> None:
        self._order = order
        self._authorized_names = authorized_names
        self.histories: list[tuple[AgentMessage, ...]] = []

    def prepare(
        self,
        history: tuple[AgentMessage, ...],
        active_input: AgentActiveInput,
        turn_index: int,
        available_tools: tuple[ToolDefinition, ...],
    ) -> AgentLoopRequestPreparation:
        self._order.append(f"request:{turn_index}")
        self.histories.append(history)
        request = ProviderRequest(
            system_prompt="system",
            user_prompt=active_input.accepted_message.content.value,
            provider_name="fake",
            model_id="fake-model",
            cwd=Path("/headless-fixture"),
            messages=active_input.request_messages(history),
            available_tools=available_tools,
        )
        snapshot = snapshot_provider_request(
            request,
            available_tool_names=self._authorized_names,
        )
        return AgentLoopRequestPreparation(history, snapshot)


class _ProviderTurn:
    def __init__(
        self,
        order: list[str],
        outcomes: Sequence[ProviderTurnOutcome],
        *,
        emit_delta: bool = False,
    ) -> None:
        self._order = order
        self._outcomes = list(outcomes)
        self._emit_delta = emit_delta
        self.calls = 0

    def complete(
        self,
        snapshot: AgentProviderRequestSnapshot,
        event_sink: AgentEventSink,
        turn_index: int,
        /,
    ) -> ProviderTurnOutcome:
        del snapshot
        self._order.append(f"provider:{turn_index}")
        self.calls += 1
        if self._emit_delta:
            event_sink.emit(AssistantTextDelta(turn_index, ProductContent("delta")))
        return self._outcomes.pop(0)


class _Tools:
    def __init__(
        self,
        order: list[str],
        outcomes: Sequence[ToolExecutionOutcome] = (),
    ) -> None:
        self._order = order
        self._outcomes = list(outcomes)
        self.executed: list[AgentToolCall] = []
        self.arguments: list[Any] = []

    def definitions(
        self,
        allowed_names: Sequence[str] | None = None,
        /,
    ) -> tuple[ToolDefinition, ...]:
        del allowed_names
        self._order.append("tools:definitions")
        return (_TOOL,)

    def execute(
        self,
        call: AgentToolCall,
        *,
        output_sink: ToolOutputSink | None = None,
        wait_for_interrupt: ToolInterruptWaiter | None = None,
        arguments: Any = None,
    ) -> ToolExecutionOutcome:
        del wait_for_interrupt
        self._order.append(f"tool:execute:{call.provider_correlation_id}")
        self.executed.append(call)
        self.arguments.append(arguments)
        if output_sink is not None:
            output_sink("progress")
        if self._outcomes:
            return self._outcomes.pop(0)
        return ToolExecutionOutcome(_tool_result(call))

    def error_result(
        self,
        call: AgentToolCall,
        output_text: str,
        /,
    ) -> AgentToolResultMessage:
        self._order.append(f"tool:error:{call.provider_correlation_id}")
        return _tool_result(call, output_text, is_error=True)

    def validated_arguments(
        self, call: AgentToolCall, /
    ) -> dict[str, Any] | ToolExecutionOutcome:
        """The arguments when they are a JSON object, else the malformed
        outcome (the fixture's schema accepts any object)."""
        try:
            arguments = json.loads(call.arguments_json.value)
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            return ToolExecutionOutcome(
                _tool_result(call, "bad arguments", is_error=True),
                malformed_arguments=True,
            )
        return arguments


class _ToolPolicy:
    def __init__(
        self,
        order: list[str],
        *,
        blocked: bool = False,
        fail_before: bool = False,
        fail_transform: bool = False,
        change_arguments: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._order = order
        self._blocked = blocked
        self._fail_before = fail_before
        self._fail_transform = fail_transform
        self._change_arguments = change_arguments
        self.before_calls = 0
        self.seen: list[tuple[str, dict[str, Any], str | None]] = []

    def before_execute(
        self,
        call: AgentToolCall,
        arguments: dict[str, Any],
        parent_call_id: str | None,
        /,
    ) -> AgentToolPolicyDecision:
        self._order.append(f"policy:before:{call.provider_correlation_id}")
        self.before_calls += 1
        self.seen.append(
            (call.provider_correlation_id, dict(arguments), parent_call_id)
        )
        if self._change_arguments is not None:
            self._change_arguments(arguments)
        if self._fail_before:
            raise RuntimeError("tool preflight failed")
        if self._blocked:
            return AgentToolPolicyDecision(ProductContent("fixture block"))
        return AgentToolPolicyDecision()

    def transform_result(
        self,
        call: AgentToolCall,
        result: AgentToolResultMessage,
        arguments: Any,
        parent_call_id: str | None,
        /,
    ) -> ProductContent:
        self._order.append(f"policy:transform:{call.provider_correlation_id}")
        if self._fail_transform:
            raise RuntimeError("tool postflight failed")
        return result.content


class _StatusPolicy:
    def __init__(self, order: list[str], fail_on: str | None = None) -> None:
        self._order = order
        self._fail_on = fail_on
        self.tool_states: list[AgentToolPolicyState] = []

    def _record(self, label: str) -> None:
        self._order.append(f"status:{label}")
        if self._fail_on == label:
            raise RuntimeError(f"status {label} failed")

    def run_entered(self) -> None:
        self._record("run_entered")

    def input_accepted(self) -> None:
        self._record("input_accepted")

    def tool_policy_state_changed(self, state: AgentToolPolicyState) -> None:
        self.tool_states.append(state)
        self._record("tool_state")

    def provider_result_observed(self, result: ProviderResult) -> None:
        del result
        self._record("provider_result")

    def provider_cancellation_observed(
        self,
        reason: AgentCancellationReason,
    ) -> None:
        del reason
        self._record("provider_cancelled")

    def provider_succeeded(
        self,
        decision: AgentProviderStatusDecision,
        tool_state: AgentToolPolicyState,
    ) -> None:
        del decision, tool_state
        self._record("provider_succeeded")

    def preparation_failed(self, failure: AgentFailure, /) -> None:
        del failure
        self._record("preparation_failed")

    def provider_failed(
        self,
        decision: AgentProviderStatusDecision,
        tool_state: AgentToolPolicyState,
    ) -> None:
        del decision, tool_state
        self._record("provider_failed")

    def no_tool_assistant(self, tool_state: AgentToolPolicyState) -> None:
        del tool_state
        self._record("final_assistant")

    def malformed_fatal(
        self,
        failure: AgentFailure,
        tool_state: AgentToolPolicyState,
    ) -> None:
        del failure, tool_state
        self._record("loop_failed")


@dataclass(frozen=True)
class _FailureOverrides:
    event_sink: _EventSink | None = None
    usage_publisher: _UsagePublisher | None = None
    tool_policy: _ToolPolicy | None = None


def _make_loop(
    order: list[str],
    outcomes: Sequence[ProviderTurnOutcome],
    *,
    request_source: _RequestSource | None = None,
    tools: _Tools | None = None,
    tool_policy: _ToolPolicy | None = None,
    status_policy: _StatusPolicy | None = None,
    event_sink: _EventSink | None = None,
    usage_publisher: _UsagePublisher | None = None,
    queued_input_port: AgentQueuedInputPort | None = None,
    emit_delta: bool = False,
    tool_readiness: ToolReadinessWaiter | None = None,
    before_turn: Callable[[], AgentCancellationReason | None] | None = None,
) -> tuple[AgentLoop, _ProviderTurn, _EventSink, _UsagePublisher]:
    provider_turn = _ProviderTurn(order, outcomes, emit_delta=emit_delta)
    events = event_sink or _EventSink(order)
    usage = usage_publisher or _UsagePublisher(order)
    loop = AgentLoop(
        request_source=request_source or _RequestSource(order),
        provider_turn=provider_turn,
        tool_capabilities=tools or _Tools(order),
        tool_policy=tool_policy or _ToolPolicy(order),
        event_sink=events,
        usage_publisher=usage,
        queued_input_port=queued_input_port or _QueuedInputs(),
        status_policy=status_policy or _StatusPolicy(order),
        tool_readiness=tool_readiness,
        before_turn=before_turn,
    )
    return loop, provider_turn, events, usage


def _run_input(
    *,
    tool_budget: int = 4,
    malformed_count: int = 0,
    malformed_streak: int = 0,
    delivery_kind: AgentQueuedInputKind | None = None,
    queued_content: str = "hello",
) -> AgentLoopRunInput:
    user = AgentUserMessage(ProductContent("hello"))
    return AgentLoopRunInput(
        history=(),
        active_input=AgentActiveInput(user),
        tool_policy_state=AgentToolPolicyState(
            tool_budget=tool_budget,
            malformed_argument_count=malformed_count,
            consecutive_malformed_streak=malformed_streak,
        ),
        pricing=AgentTokenPricing(1.0, 2.0, 3.0),
        accepted_queued_input=(
            AgentQueuedInput(ProductContent(queued_content), delivery_kind)
            if delivery_kind is not None
            else None
        ),
    )


def _event_names(events: Sequence[AgentEvent]) -> list[str]:
    return [type(event).__name__ for event in events]


def test_no_tool_success_is_headless_typed_and_strictly_ordered() -> None:
    order: list[str] = []
    status = _StatusPolicy(order)
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    usage={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7}
                )
            )
        ],
        status_policy=status,
        emit_delta=True,
    )

    outcome = loop.run(
        _run_input(
            delivery_kind=AgentQueuedInputKind.STEERING,
            queued_content="original queued input",
        )
    )

    assert type(outcome) is AgentLoopOutcome
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert outcome.result.usage == AgentUsage(
        input_tokens=5,
        output_tokens=2,
        # Pi calculateCost: (rate / 1e6) * tokens per class, then the sum.
        cost_usd=(1.0 / 1_000_000) * 5 + (2.0 / 1_000_000) * 2,
    )
    assert [message.content.value for message in outcome.final_history] == [
        "hello",
        "done",
    ]
    assert outcome.result.messages == outcome.final_history
    assert outcome.terminate_session is False
    assert provider.calls == 1
    assert _event_names(events.events) == [
        "AgentRunStarted",
        "SteeringConsumed",
        "TurnStarted",
        "MessageStarted",
        "MessageCompleted",
        "MessageStarted",
        "AssistantTextDelta",
        "MessageCompleted",
        "TurnCompleted",
        "AgentRunCompleted",
        "AgentRunSettled",
    ]
    consumed = next(
        event for event in events.events if isinstance(event, SteeringConsumed)
    )
    assert consumed.content == ProductContent("original queued input")
    assert len(usage.publications) == 1
    assert order.index("status:provider_result") < order.index("usage:publish")
    last_message_completed = max(
        index for index, label in enumerate(order) if label == "event:MessageCompleted"
    )
    assert order.index("usage:publish") < order.index("status:provider_succeeded")
    assert order.index("status:provider_succeeded") < last_message_completed
    assert order.index("status:final_assistant") < order.index("event:TurnCompleted")
    assert status.tool_states == [outcome.final_tool_state]
    assert order[-3:] == [
        "status:tool_state",
        "event:AgentRunCompleted",
        "event:AgentRunSettled",
    ]


def test_an_answer_past_the_former_cap_completes_whole() -> None:
    """DE45g-F3: an answer of more than 256 KiB completes as an answer (Pi
    has no cap on an assistant message)."""
    text = "y" * (2 * 256 * 1024 + 7)
    loop, provider, _events, _usage = _make_loop(
        [], [ProviderTurnOutcome(result=_provider_result(text))]
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert outcome.final_history[-1].content.value == text
    assert provider.calls == 1


def test_a_tool_result_past_the_former_cap_stays_whole() -> None:
    """DE45g-F6: a tool result of more than 64 KiB passes the loop's
    transcript checks and stays whole in the history the next provider turn
    reads (Pi has no cap on a tool result)."""
    text = "r" * (4 * 64 * 1024 + 3)
    call = _provider_call("provider-1")
    tools = _Tools([])
    tools._outcomes.append(
        ToolExecutionOutcome(
            AgentToolResultMessage(
                tool_request_id="pipy-tool-provider-1",
                tool_name=call.tool_name,
                content=ProductContent(text),
                provider_correlation_id="provider-1",
            )
        )
    )
    loop, provider, _events, _usage = _make_loop(
        [],
        [
            ProviderTurnOutcome(result=_provider_result(calls=(call,))),
            ProviderTurnOutcome(result=_provider_result("done")),
        ],
        tools=tools,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert provider.calls == 2
    (result,) = (
        m for m in outcome.final_history if isinstance(m, AgentToolResultMessage)
    )
    assert result.content.value == text and not result.is_error


def test_completed_run_takes_exactly_one_next_input_after_terminal_event() -> None:
    order: list[str] = []
    next_input = AgentQueuedInput(
        ProductContent("next run"),
        AgentQueuedInputKind.FOLLOW_UP,
    )
    queued_inputs = _QueuedInputs((next_input,), order=order)
    loop, _provider, _events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        queued_input_port=queued_inputs,
    )

    outcome = loop.run(_run_input())

    assert outcome.next_input is next_input
    assert queued_inputs.calls == 1
    assert order[-3:] == [
        "event:AgentRunCompleted",
        "event:AgentRunSettled",
        "queue:take_next",
    ]


def test_tool_cycle_runs_sequentially_and_carries_results_to_next_request() -> None:
    order: list[str] = []
    call = _provider_call("provider-1")
    tools = _Tools(order)
    request_source = _RequestSource(order)
    status = _StatusPolicy(order)
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(result=_provider_result("calling", calls=(call,))),
            ProviderTurnOutcome(result=_provider_result("finished")),
        ],
        request_source=request_source,
        tools=tools,
        status_policy=status,
    )

    outcome = loop.run(_run_input())

    assert provider.calls == 2
    assert len(request_source.histories) == 2
    assert isinstance(request_source.histories[1][-1], AgentToolResultMessage)
    assert outcome.final_tool_state.tool_invocation_count == 1
    assert outcome.final_tool_state.invocations_this_turn == 1
    assert _event_names(events.events).count("TurnStarted") == 2
    assert _event_names(events.events).count("ToolCallStarted") == 1
    assert _event_names(events.events).count("ToolCallUpdated") == 1
    assert _event_names(events.events).count("ToolCallCompleted") == 1
    assert order.index("policy:before:provider-1") < order.index(
        "tool:execute:provider-1"
    )
    assert order.index("tool:execute:provider-1") < order.index(
        "policy:transform:provider-1"
    )
    assert order.index("policy:transform:provider-1") < order.index(
        "event:ToolCallCompleted"
    )
    assert status.tool_states[0].tool_invocation_count == 1


@pytest.mark.parametrize(
    ("terminates", "provider_calls"),
    [((True, True), 1), ((True, False), 2), ((False, False), 2)],
)
def test_a_batch_ends_the_run_only_when_every_result_terminates(
    terminates: tuple[bool, bool], provider_calls: int
) -> None:
    # Pi ``shouldTerminateToolBatch``: no automatic follow-up turn when every
    # finalized result of the batch sets ``terminate``.
    order: list[str] = []
    calls = (_provider_call("p1"), _provider_call("p2"))
    tools = _Tools(
        order,
        [
            ToolExecutionOutcome(
                replace(
                    _tool_result(AgentToolCall(cid, "fixture", ProductContent("{}"))),
                    terminate=flag,
                )
            )
            for cid, flag in zip(("p1", "p2"), terminates, strict=True)
        ],
    )
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(result=_provider_result("calling", calls=calls)),
            ProviderTurnOutcome(result=_provider_result("finished")),
        ],
        tools=tools,
    )

    outcome = loop.run(_run_input())

    assert provider.calls == provider_calls
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    results = [
        m for m in outcome.final_history if isinstance(m, AgentToolResultMessage)
    ]
    assert [r.terminate for r in results] == list(terminates)
    assert _event_names(events.events)[-2:] == ["AgentRunCompleted", "AgentRunSettled"]


class _TerminatingPolicy(_ToolPolicy):
    """Blocks ``p1`` with Pi's ``terminate``; rewrites every result's text."""

    def before_execute(
        self,
        call: AgentToolCall,
        arguments: dict[str, Any],
        parent_call_id: str | None,
        /,
    ) -> AgentToolPolicyDecision:
        super().before_execute(call, arguments, parent_call_id)
        if call.provider_correlation_id == "p1":
            return AgentToolPolicyDecision(ProductContent("stop"), terminate=True)
        return AgentToolPolicyDecision()

    def transform_result(
        self,
        call: AgentToolCall,
        result: AgentToolResultMessage,
        arguments: Any,
        parent_call_id: str | None,
        /,
    ) -> ProductContent:
        super().transform_result(call, result, arguments, parent_call_id)
        return ProductContent(result.content.value + " (seen)")


def test_a_blocked_call_terminates_and_result_hooks_keep_the_hint() -> None:
    # Pi: a ``beforeToolCall`` block may set ``terminate``; an
    # ``afterToolCall`` result without ``terminate`` keeps the tool's.
    order: list[str] = []
    calls = (_provider_call("p1"), _provider_call("p2"))
    tools = _Tools(
        order,
        [
            ToolExecutionOutcome(
                replace(
                    _tool_result(AgentToolCall("p2", "fixture", ProductContent("{}"))),
                    terminate=True,
                )
            )
        ],
    )
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(result=_provider_result("calling", calls=calls)),
            ProviderTurnOutcome(result=_provider_result("finished")),
        ],
        tools=tools,
        tool_policy=_TerminatingPolicy(order),
    )

    outcome = loop.run(_run_input())

    assert provider.calls == 1
    blocked, ran = (
        event.result for event in events.events if isinstance(event, ToolCallCompleted)
    )
    assert (blocked.content.value, blocked.is_error, blocked.terminate) == (
        "blocked by extension: stop",
        True,
        True,
    )
    assert (ran.content.value, ran.terminate) == ("tool result (seen)", True)
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED


def test_run_result_preserves_canonical_appends_after_prepared_history_cut() -> None:
    order: list[str] = []
    injected = AgentAssistantMessage(ProductContent("prepared context"))

    class CuttingSource(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            turn_index: int,
            available_tools: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            if turn_index == 0:
                history = (injected, *history)
            elif turn_index == 2:
                history = (active_input.accepted_message, *history[-2:])
            return super().prepare(history, active_input, turn_index, available_tools)

    source = CuttingSource(order)
    first_call = _provider_call("provider-1")
    second_call = _provider_call("provider-2")
    tools = _Tools(order)
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling",
                    calls=(first_call,),
                    usage={"input_tokens": 3},
                )
            ),
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling again",
                    calls=(second_call,),
                    usage={"input_tokens": 4},
                )
            ),
            ProviderTurnOutcome(
                result=_provider_result("finished", usage={"output_tokens": 2})
            ),
        ],
        request_source=source,
        tools=tools,
    )
    prior = AgentAssistantMessage(ProductContent("prior history"))
    overlay = AgentUserMessage(ProductContent("request overlay"))
    base_input = _run_input()
    run_input = replace(
        base_input,
        history=(prior,),
        active_input=AgentActiveInput(
            base_input.active_input.accepted_message, (overlay,)
        ),
    )

    outcome = loop.run(run_input)

    accepted = run_input.active_input.accepted_message
    assert [message.content.value for message in outcome.result.messages] == [
        "hello",
        "calling",
        "tool result",
        "calling again",
        "tool result",
        "finished",
    ]
    assert outcome.result.messages[0] is accepted
    assert outcome.result.messages[1] is source.histories[1][-2]
    assert outcome.result.messages[2] is source.histories[1][-1]
    assert outcome.result.messages[3] is source.histories[2][-2]
    assert outcome.result.messages[4] is source.histories[2][-1]
    assert outcome.result.messages[1] not in outcome.final_history
    assert outcome.result.messages[2] not in outcome.final_history
    assert [message.content.value for message in outcome.final_history] == [
        "hello",
        "calling again",
        "tool result",
        "finished",
    ]
    assert outcome.final_history[0] is accepted
    assert injected not in outcome.result.messages
    assert prior not in outcome.result.messages
    assert overlay not in outcome.result.messages
    assert provider.calls == 3
    assert len(tools.executed) == 2
    assert len(usage.publications) == 3
    completed = [e for e in events.events if isinstance(e, AgentRunCompleted)]
    assert len(completed) == 1
    assert completed[0].result is outcome.result


@pytest.mark.parametrize(
    ("terminal", "expected"),
    [
        ("failure", AgentRunOutcome.FAILED),
        ("cancel", AgentRunOutcome.CANCELLED),
        ("refusal", AgentRunOutcome.FAILED),
    ],
)
def test_prepared_history_cut_preserves_prior_appends_for_terminal_outcomes(
    terminal: str,
    expected: AgentRunOutcome,
) -> None:
    order: list[str] = []
    refusal = AgentFailure("RequestPreparation", ProductContent("refused"))

    class CuttingSource(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            turn_index: int,
            available_tools: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            if turn_index == 2:
                history = (active_input.accepted_message, *history[-2:])
                if terminal == "refusal":
                    return AgentLoopRequestPreparation(
                        history, preparation_failure=refusal
                    )
            return super().prepare(history, active_input, turn_index, available_tools)

    terminal_outcome = (
        ProviderTurnOutcome(cancellation_reason=AgentCancellationReason.OPERATOR_ABORT)
        if terminal == "cancel"
        else ProviderTurnOutcome(
            result=_provider_result(
                "terminal",
                status=(
                    HarnessStatus.FAILED
                    if terminal == "failure"
                    else HarnessStatus.SUCCEEDED
                ),
            )
        )
    )
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            ),
            ProviderTurnOutcome(
                result=_provider_result("calling again", calls=(_provider_call("p2"),))
            ),
            terminal_outcome,
        ],
        request_source=CuttingSource(order),
    )

    outcome = loop.run(_run_input())

    # A failed or cancelled provider turn is kept as a stopped assistant
    # (Pi stopReason error/aborted); a refused preparation sends nothing.
    stopped = [] if terminal == "refusal" else [""]
    assert outcome.result.outcome is expected
    assert [message.content.value for message in outcome.result.messages] == [
        "hello",
        "calling",
        "tool result",
        "calling again",
        "tool result",
        *stopped,
    ]
    assert [message.content.value for message in outcome.final_history] == [
        "hello",
        "calling again",
        "tool result",
        *stopped,
    ]
    if stopped:
        last = outcome.final_history[-1]
        assert isinstance(last, AgentAssistantMessage)
        assert last.stop_reason is (
            AgentStopReason.ERROR if terminal == "failure" else AgentStopReason.ABORTED
        )
    assert provider.calls == (2 if terminal == "refusal" else 3)
    assert len(usage.publications) == (2 if terminal in {"cancel", "refusal"} else 3)
    assert sum(isinstance(event, AgentRunCompleted) for event in events.events) == 1


def test_each_run_has_a_fresh_canonical_result_projection() -> None:
    order: list[str] = []
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(result=_provider_result("first answer")),
            ProviderTurnOutcome(result=_provider_result("second answer")),
        ],
    )
    first_input = _run_input()
    second_input = replace(
        _run_input(),
        active_input=AgentActiveInput(AgentUserMessage(ProductContent("second"))),
    )

    first = loop.run(first_input)
    second = loop.run(second_input)

    assert [message.content.value for message in first.result.messages] == [
        "hello",
        "first answer",
    ]
    assert [message.content.value for message in second.result.messages] == [
        "second",
        "second answer",
    ]
    assert first.result.messages[0] is first_input.active_input.accepted_message
    assert second.result.messages[0] is second_input.active_input.accepted_message
    completed = [e for e in events.events if isinstance(e, AgentRunCompleted)]
    assert [event.result for event in completed] == [first.result, second.result]
    assert provider.calls == 2


def test_prepared_history_cut_preserves_prior_appends_for_malformed_fatal() -> None:
    order: list[str] = []

    class CuttingSource(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            turn_index: int,
            available_tools: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            if turn_index == 2:
                history = (active_input.accepted_message, *history[-2:])
            return super().prepare(history, active_input, turn_index, available_tools)

    first_call = _provider_call("p1")
    second_call = _provider_call("p2")
    fatal_calls = tuple(_provider_call(f"fatal-{index}") for index in range(3))
    malformed = [
        ToolExecutionOutcome(
            _tool_result(
                AgentToolCall(
                    call.provider_correlation_id,
                    call.tool_name,
                    ProductContent(call.arguments_json),
                ),
                "invalid arguments",
                is_error=True,
            ),
            malformed_arguments=True,
        )
        for call in fatal_calls
    ]
    tools = _Tools(
        order,
        [
            ToolExecutionOutcome(
                _tool_result(
                    AgentToolCall(
                        first_call.provider_correlation_id,
                        first_call.tool_name,
                        ProductContent(first_call.arguments_json),
                    )
                )
            ),
            ToolExecutionOutcome(
                _tool_result(
                    AgentToolCall(
                        second_call.provider_correlation_id,
                        second_call.tool_name,
                        ProductContent(second_call.arguments_json),
                    )
                )
            ),
            *malformed,
        ],
    )
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(first_call,))
            ),
            ProviderTurnOutcome(
                result=_provider_result("calling again", calls=(second_call,))
            ),
            ProviderTurnOutcome(
                result=_provider_result("fatal calls", calls=fatal_calls)
            ),
        ],
        request_source=CuttingSource(order),
        tools=tools,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.FAILED
    assert outcome.terminate_session is True
    assert [message.content.value for message in outcome.result.messages] == [
        "hello",
        "calling",
        "tool result",
        "calling again",
        "tool result",
        "fatal calls",
        "invalid arguments",
        "invalid arguments",
        "invalid arguments",
    ]
    assert [message.content.value for message in outcome.final_history] == [
        "hello",
        "calling again",
        "tool result",
        "fatal calls",
        "invalid arguments",
        "invalid arguments",
        "invalid arguments",
    ]
    assert provider.calls == 3
    assert len(tools.executed) == 5
    assert len(usage.publications) == 3
    assert sum(isinstance(event, AgentRunCompleted) for event in events.events) == 1


@pytest.mark.parametrize("history_shape", ["invalid", "missing", "duplicate"])
def test_final_retained_history_is_validated_before_terminal_completion(
    history_shape: str,
) -> None:
    class CorruptingLoop(AgentLoop):
        def _append_message(self, state, message) -> None:  # type: ignore[no-untyped-def]
            super()._append_message(state, message)
            if not isinstance(message, AgentAssistantMessage):
                return
            accepted = run_input.active_input.accepted_message
            if history_shape == "invalid":
                state.history = (*state.history, cast(AgentMessage, object()))
            elif history_shape == "missing":
                state.history = tuple(
                    item for item in state.history if item is not accepted
                )
            else:
                state.history = (*state.history, accepted)

    order: list[str] = []
    run_input = _run_input()
    provider = _ProviderTurn(
        order, [ProviderTurnOutcome(result=_provider_result("finished"))]
    )
    events = _EventSink(order)
    loop = CorruptingLoop(
        request_source=_RequestSource(order),
        provider_turn=provider,
        tool_capabilities=_Tools(order),
        tool_policy=_ToolPolicy(order),
        event_sink=events,
        usage_publisher=_UsagePublisher(order),
        queued_input_port=_QueuedInputs(),
        status_policy=_StatusPolicy(order),
    )

    with pytest.raises((TypeError, ValueError)):
        loop.run(run_input)

    assert not any(isinstance(event, AgentRunCompleted) for event in events.events)


@pytest.mark.parametrize(
    ("authorized", "blocked", "expected_text", "expected_policy_calls"),
    [
        (False, False, "Tool fixture not found", 0),
        (True, True, "blocked by extension: fixture block", 1),
    ],
)
def test_unauthorized_and_policy_blocked_calls_are_normal_error_results(
    authorized: bool,
    blocked: bool,
    expected_text: str,
    expected_policy_calls: int,
) -> None:
    order: list[str] = []
    request = _RequestSource(
        order,
        authorized_names=("fixture",) if authorized else (),
    )
    policy = _ToolPolicy(order, blocked=blocked)
    tools = _Tools(order)
    status = _StatusPolicy(order)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        request_source=request,
        tools=tools,
        tool_policy=policy,
        status_policy=status,
    )

    outcome = loop.run(_run_input(tool_budget=2))

    result = next(
        event.result for event in events.events if isinstance(event, ToolCallCompleted)
    )
    assert result.is_error is True
    assert result.content.value == expected_text
    assert tools.executed == []
    assert policy.before_calls == expected_policy_calls
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert outcome.final_tool_state.invocations_this_turn == 1
    assert outcome.final_tool_state.tool_invocation_count == 0
    assert status.tool_states[0].invocations_this_turn == 1


def test_budget_exhaustion_is_an_error_observation_not_a_terminal_outcome() -> None:
    order: list[str] = []
    tools = _Tools(order)
    status = _StatusPolicy(order)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling",
                    calls=(_provider_call("p1"), _provider_call("p2")),
                )
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        status_policy=status,
    )

    outcome = loop.run(_run_input(tool_budget=1))

    completed = [
        event.result for event in events.events if isinstance(event, ToolCallCompleted)
    ]
    assert completed[1].is_error is True
    assert completed[1].content.value == "tool budget exhausted (limit 1)"
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert outcome.terminate_session is False
    assert outcome.final_tool_state.budget_exhausted_count == 1
    assert len(tools.executed) == 1
    budget_state_index = next(
        index
        for index, state in enumerate(status.tool_states)
        if state.budget_exhausted_count == 1
    )
    budget_callback_indices = [
        index for index, label in enumerate(order) if label == "status:tool_state"
    ]
    assert budget_callback_indices[budget_state_index] < order.index("tool:error:p2")


def test_third_malformed_call_is_a_typed_fatal_loop_failure() -> None:
    order: list[str] = []
    call = AgentToolCall("p3", "fixture", ProductContent("{"))
    malformed = ToolExecutionOutcome(
        _tool_result(call, "invalid arguments", is_error=True),
        malformed_arguments=True,
    )
    tools = _Tools(order, [malformed])
    status = _StatusPolicy(order)
    queued_inputs = _QueuedInputs(
        (
            AgentQueuedInput(
                ProductContent("must not run"),
                AgentQueuedInputKind.STEERING,
            ),
        )
    )
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p3", arguments="{"),)
                )
            )
        ],
        tools=tools,
        status_policy=status,
        queued_input_port=queued_inputs,
    )

    outcome = loop.run(_run_input(tool_budget=2, malformed_count=2, malformed_streak=2))

    assert provider.calls == 1
    assert outcome.result.outcome is AgentRunOutcome.FAILED
    assert outcome.result.failure == AgentFailure(
        "NativeToolLoopMalformedFatal",
        ProductContent("3 consecutive malformed tool calls"),
    )
    assert outcome.terminate_session is True
    assert outcome.next_input is None
    assert queued_inputs.calls == 0
    assert outcome.final_tool_state.malformed_argument_count == 3
    assert outcome.final_tool_state.consecutive_malformed_streak == 3
    turn = next(event for event in events.events if isinstance(event, TurnCompleted))
    assert turn.outcome is AgentTurnOutcome.FAILED
    assert order.index("status:loop_failed") < order.index("event:TurnCompleted")
    assert status.tool_states[0].consecutive_malformed_streak == 3


def test_malformed_streak_spans_iterations_and_a_settled_call_resets_it() -> None:
    order: list[str] = []
    # The malformed arguments of p1 and p2 fail validation before the tool.
    settled_call = AgentToolCall("p3", "fixture", ProductContent("{}"))
    tools = _Tools(order, [ToolExecutionOutcome(_tool_result(settled_call))])
    loop, provider, _events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p1", arguments="{"),)
                )
            ),
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p2", arguments="{"),)
                )
            ),
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p3"),))
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
    )

    outcome = loop.run(_run_input(tool_budget=2))

    assert provider.calls == 4
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert outcome.final_tool_state.malformed_argument_count == 2
    assert outcome.final_tool_state.consecutive_malformed_streak == 0
    assert outcome.final_tool_state.tool_invocation_count == 1
    assert outcome.final_tool_state.invocations_this_turn == 1
    assert [call.provider_correlation_id for call in tools.executed] == ["p3"]


@pytest.mark.parametrize(
    "next_input",
    [
        None,
        AgentQueuedInput(
            ProductContent("retained follow-up"),
            AgentQueuedInputKind.FOLLOW_UP,
        ),
    ],
)
def test_provider_cancellation_polls_once_after_terminal_event(
    next_input: AgentQueuedInput | None,
) -> None:
    order: list[str] = []
    queued_inputs = _QueuedInputs(
        (next_input,) if next_input is not None else (),
        order=order,
    )
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                cancellation_reason=AgentCancellationReason.PROVIDER_CANCELLED
            )
        ],
        queued_input_port=queued_inputs,
    )

    outcome = loop.run(_run_input())

    assert provider.calls == 1
    assert outcome.result.outcome is AgentRunOutcome.CANCELLED
    assert (
        outcome.result.cancellation_reason is AgentCancellationReason.PROVIDER_CANCELLED
    )
    assert outcome.terminate_session is False
    assert outcome.next_input is next_input
    assert queued_inputs.calls == 1
    assert usage.publications == []
    assert any(isinstance(event, RunCancelled) for event in events.events)
    assert isinstance(events.events[-4], MessageCompleted)
    assert isinstance(events.events[-3], TurnCompleted)
    assert events.events[-3].outcome is AgentTurnOutcome.CANCELLED
    assert isinstance(events.events[-1], AgentRunSettled)
    assert order[-3:] == [
        "event:AgentRunCompleted",
        "event:AgentRunSettled",
        "queue:take_next",
    ]
    assert order.index("event:RunCancelled") < order.index("status:provider_cancelled")
    assert order.index("status:provider_cancelled") < max(
        index for index, label in enumerate(order) if label == "event:MessageCompleted"
    )


@pytest.mark.parametrize(
    ("interruption", "reason"),
    [
        (
            ToolExecutionInterruption.OPERATOR_ABORT,
            AgentCancellationReason.OPERATOR_ABORT,
        ),
        (
            ToolExecutionInterruption.LOCAL_COMMAND,
            AgentCancellationReason.LOCAL_COMMAND,
        ),
    ],
)
def test_tool_interruption_appends_skipped_results_and_cancels_run(
    interruption: ToolExecutionInterruption,
    reason: AgentCancellationReason,
) -> None:
    order: list[str] = []
    first = AgentToolCall("p1", "fixture", ProductContent("{}"))
    tools = _Tools(
        order,
        [ToolExecutionOutcome(_tool_result(first), interruption=interruption)],
    )
    status = _StatusPolicy(order)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling",
                    calls=(_provider_call("p1"), _provider_call("p2")),
                )
            )
        ],
        tools=tools,
        status_policy=status,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.CANCELLED
    assert outcome.result.cancellation_reason is reason
    completed = [
        event for event in events.events if isinstance(event, ToolCallCompleted)
    ]
    assert len(completed) == 1
    appended = list(outcome.final_history)
    assert isinstance(appended[-2], AgentToolResultMessage)
    assert appended[-2].content.value == "tool skipped because the turn was interrupted"
    assert isinstance(appended[-1], AgentAssistantMessage)
    assert appended[-1].stop_reason is AgentStopReason.ABORTED
    assert appended[-1].content.value == ""
    assert len(tools.executed) == 1
    assert any(isinstance(event, RunCancelled) for event in events.events)
    assert "status:provider_cancelled" not in order
    assert status.tool_states == [outcome.final_tool_state]
    assert status.tool_states[0].tool_invocation_count == 0
    assert status.tool_states[0].invocations_this_turn == 0
    assert order[-3:] == [
        "status:tool_state",
        "event:AgentRunCompleted",
        "event:AgentRunSettled",
    ]


def test_readiness_wait_runs_after_the_policy_and_before_the_tool() -> None:
    order: list[str] = []
    waiters: list[object] = []

    def ready(
        call: AgentToolCall, waiter: ToolInterruptWaiter | None, /
    ) -> ToolExecutionInterruption:
        order.append(f"ready:{call.provider_correlation_id}")
        waiters.append(waiter)
        return ToolExecutionInterruption.SETTLED

    tools = _Tools(order)
    loop, _provider, _events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        tool_readiness=ready,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    steps = [
        step for step in order if step.split(":")[0] in {"policy", "ready", "tool"}
    ]
    assert steps[:3] == ["policy:before:p1", "ready:p1", "tool:execute:p1"]
    # The loop has no tool waiter here, so the wait gets none either.
    assert waiters == [None]


def test_the_turn_start_hook_runs_before_the_tools_of_every_turn_are_read() -> None:
    # SES-18: what the hook makes available is declared to the same turn.
    order: list[str] = []

    def before_turn() -> None:
        order.append("before_turn")

    loop, _provider, _events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        before_turn=before_turn,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    steps = [
        step
        for step in order
        if step in ("before_turn", "tools:definitions") or step.startswith("request:")
    ]
    assert steps == [
        "before_turn",
        "tools:definitions",
        "request:0",
        "before_turn",
        "tools:definitions",
        "request:1",
    ]


def test_a_turn_start_hook_that_cancels_ends_the_run_without_a_request() -> None:
    order: list[str] = []
    loop, provider, events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        before_turn=lambda: AgentCancellationReason.OPERATOR_ABORT,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.CANCELLED
    assert outcome.result.cancellation_reason is AgentCancellationReason.OPERATOR_ABORT
    # Neither the request source nor the provider was asked.
    assert not [step for step in order if step.startswith("request:")]
    assert provider.calls == 0
    assert any(isinstance(event, RunCancelled) for event in events.events)
    # The accepted prompt stays in the history, as after any cancelled turn.
    assert isinstance(outcome.final_history[0], AgentUserMessage)


def test_a_turn_start_hook_must_return_a_reason_or_nothing() -> None:
    order: list[str] = []
    loop, _provider, _events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        before_turn=lambda: "operator_abort",  # type: ignore[arg-type,return-value]
    )

    with pytest.raises(TypeError, match="before_turn must return"):
        loop.run(_run_input())
    with pytest.raises(TypeError, match="before_turn must be callable or None"):
        _make_loop(order, [], before_turn="soon")  # type: ignore[arg-type]


def test_a_blocked_call_does_not_wait_for_readiness() -> None:
    order: list[str] = []
    waited: list[str] = []

    def ready(
        call: AgentToolCall, waiter: ToolInterruptWaiter | None, /
    ) -> ToolExecutionInterruption:
        waited.append(call.provider_correlation_id)
        return ToolExecutionInterruption.SETTLED

    loop, _provider, _events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tool_policy=_ToolPolicy(order, blocked=True),
        tool_readiness=ready,
    )

    loop.run(_run_input())

    assert waited == []


@pytest.mark.parametrize(
    ("interruption", "reason", "text"),
    [
        (
            ToolExecutionInterruption.OPERATOR_ABORT,
            AgentCancellationReason.OPERATOR_ABORT,
            "tool cancelled by escape",
        ),
        (
            ToolExecutionInterruption.LOCAL_COMMAND,
            AgentCancellationReason.LOCAL_COMMAND,
            "tool cancelled by local command",
        ),
    ],
)
def test_an_interrupted_readiness_wait_cancels_the_call_and_the_run(
    interruption: ToolExecutionInterruption,
    reason: AgentCancellationReason,
    text: str,
) -> None:
    # SES-10: the wait ends with the turn; the tool never runs.
    order: list[str] = []
    tools = _Tools(order)
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p1"), _provider_call("p2"))
                )
            )
        ],
        tools=tools,
        tool_readiness=lambda call, waiter: interruption,
    )

    outcome = loop.run(_run_input())

    assert outcome.result.outcome is AgentRunOutcome.CANCELLED
    assert outcome.result.cancellation_reason is reason
    assert tools.executed == []
    completed = [
        event.result for event in events.events if isinstance(event, ToolCallCompleted)
    ]
    assert [(result.is_error, result.content.value) for result in completed] == [
        (True, text)
    ]
    results = [
        message
        for message in outcome.final_history
        if isinstance(message, AgentToolResultMessage)
    ]
    assert [result.content.value for result in results] == [
        text,
        "tool skipped because the turn was interrupted",
    ]
    assert outcome.final_tool_state.tool_invocation_count == 0


def test_readiness_must_return_an_interruption() -> None:
    order: list[str] = []
    loop, _provider, _events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            )
        ],
        tool_readiness=lambda call, waiter: True,  # type: ignore[arg-type,return-value]
    )

    with pytest.raises(TypeError, match="tool readiness must return"):
        loop.run(_run_input())


def test_provider_failure_publishes_usage_then_fails_without_retry() -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    status=HarnessStatus.FAILED,
                    usage={"input_tokens": 3, "total_tokens": 3},
                )
            )
        ],
    )

    outcome = loop.run(_run_input())

    assert provider.calls == 1
    assert len(usage.publications) == 1
    assert outcome.result.outcome is AgentRunOutcome.FAILED
    assert outcome.result.will_retry is False
    assert outcome.terminate_session is False
    assert outcome.provider_status is not None
    failed = next(event for event in events.events if isinstance(event, ProviderFailed))
    assert failed.will_retry is False
    assert not any(type(event).__name__.startswith("Retry") for event in events.events)
    assert order.index("usage:publish") < order.index("event:ProviderFailed")
    assert order.index("event:ProviderFailed") < order.index("status:provider_failed")
    assert order.index("status:provider_failed") < max(
        index for index, label in enumerate(order) if label == "event:MessageCompleted"
    )


def test_iteration_guard_falls_through_as_success_without_new_termination_policy() -> (
    None
):
    order: list[str] = []
    tool_budget = 1
    repeated = _provider_result(
        "again", calls=(_provider_call("missing", name="missing"),)
    )
    request = _RequestSource(order, authorized_names=())
    loop, provider, _events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=repeated) for _ in range(tool_budget + 2)],
        request_source=request,
    )

    outcome = loop.run(_run_input(tool_budget=tool_budget))

    assert provider.calls == tool_budget + 2
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED
    assert outcome.terminate_session is False


@pytest.mark.parametrize(
    "failure_point",
    [
        "run_entered",
        "input_accepted",
        "provider_result",
        "provider_succeeded",
        "final_assistant",
        "tool_state",
    ],
)
def test_status_callback_failure_propagates_before_later_work(
    failure_point: str,
) -> None:
    order: list[str] = []
    loop, _provider, _events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        status_policy=_StatusPolicy(order, fail_on=failure_point),
    )

    with pytest.raises(RuntimeError, match=f"status {failure_point} failed"):
        loop.run(_run_input())

    assert "event:AgentRunCompleted" not in order


def test_provider_cancellation_callback_failure_cuts_off_terminal_events() -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                cancellation_reason=AgentCancellationReason.PROVIDER_CANCELLED
            )
        ],
        status_policy=_StatusPolicy(order, fail_on="provider_cancelled"),
    )

    with pytest.raises(RuntimeError, match="status provider_cancelled failed"):
        loop.run(_run_input())

    assert provider.calls == 1
    assert usage.publications == []
    assert isinstance(events.events[-1], RunCancelled)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)
    assert not any(isinstance(event, AgentRunCompleted) for event in events.events)


def test_provider_failed_callback_failure_cuts_off_terminal_events() -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result(status=HarnessStatus.FAILED))],
        status_policy=_StatusPolicy(order, fail_on="provider_failed"),
    )

    with pytest.raises(RuntimeError, match="status provider_failed failed"):
        loop.run(_run_input())

    assert provider.calls == 1
    assert len(usage.publications) == 1
    assert isinstance(events.events[-1], ProviderFailed)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)
    assert not any(isinstance(event, AgentRunCompleted) for event in events.events)


def test_malformed_fatal_callback_failure_cuts_off_terminal_events() -> None:
    order: list[str] = []
    call = AgentToolCall("p3", "fixture", ProductContent("{"))
    tools = _Tools(
        order,
        [
            ToolExecutionOutcome(
                _tool_result(call, "invalid arguments", is_error=True),
                malformed_arguments=True,
            )
        ],
    )
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p3", arguments="{"),)
                )
            )
        ],
        tools=tools,
        status_policy=_StatusPolicy(order, fail_on="loop_failed"),
    )

    with pytest.raises(RuntimeError, match="status loop_failed failed"):
        loop.run(_run_input(tool_budget=2, malformed_count=2, malformed_streak=2))

    assert provider.calls == 1
    assert isinstance(events.events[-1], ToolCallCompleted)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)
    assert not any(isinstance(event, AgentRunCompleted) for event in events.events)


def test_event_usage_and_tool_policy_callback_failures_propagate() -> None:
    factories: tuple[tuple[str, Callable[[list[str]], _FailureOverrides]], ...] = (
        (
            "event callback failed",
            lambda order: _FailureOverrides(
                event_sink=_EventSink(order, fail_on=TurnStarted)
            ),
        ),
        (
            "usage callback failed",
            lambda order: _FailureOverrides(
                usage_publisher=_UsagePublisher(order, fail=True)
            ),
        ),
        (
            "tool preflight failed",
            lambda order: _FailureOverrides(
                tool_policy=_ToolPolicy(order, fail_before=True)
            ),
        ),
        (
            "tool postflight failed",
            lambda order: _FailureOverrides(
                tool_policy=_ToolPolicy(order, fail_transform=True)
            ),
        ),
    )
    for message, make_overrides in factories:
        order: list[str] = []
        needs_tool = "tool " in message
        result = (
            _provider_result("calling", calls=(_provider_call("p1"),))
            if needs_tool
            else _provider_result()
        )
        overrides = make_overrides(order)
        loop, _provider, _events, _usage = _make_loop(
            order,
            [ProviderTurnOutcome(result=result)],
            event_sink=overrides.event_sink,
            usage_publisher=overrides.usage_publisher,
            tool_policy=overrides.tool_policy,
        )

        with pytest.raises(RuntimeError, match=message):
            loop.run(_run_input())

        assert "event:AgentRunCompleted" not in order


@pytest.mark.parametrize(
    "invalid_surface",
    ["history", "active_input", "overlay_history", "delivery"],
)
def test_recursive_invalid_run_input_is_rejected_before_side_effects(
    invalid_surface: str,
) -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
    )
    run_input = _run_input()
    invalid_message = AgentUserMessage(
        ProductContent(_StringSubclass("invalid nested content"))
    )
    if invalid_surface == "history":
        object.__setattr__(run_input, "history", (invalid_message,))
    elif invalid_surface == "active_input":
        object.__setattr__(
            run_input,
            "active_input",
            AgentActiveInput(
                run_input.active_input.accepted_message,
                (invalid_message,),
            ),
        )
    elif invalid_surface == "overlay_history":
        overlay = AgentUserMessage(ProductContent("request only"))
        object.__setattr__(run_input, "history", (overlay,))
        object.__setattr__(
            run_input,
            "active_input",
            AgentActiveInput(run_input.active_input.accepted_message, (overlay,)),
        )
    else:
        object.__setattr__(
            run_input,
            "accepted_queued_input",
            AgentQueuedInput(
                invalid_message.content,
                AgentQueuedInputKind.FOLLOW_UP,
            ),
        )

    with pytest.raises((TypeError, ValueError)):
        loop.run(run_input)

    assert order == []
    assert provider.calls == 0
    assert events.events == []
    assert usage.publications == []


@pytest.mark.parametrize(
    "invalid_semantics",
    [
        "tool_budget",
        "pricing",
        "accepted_content",
        "history_content",
        "accepted_in_overlay",
    ],
)
def test_semantically_mutated_run_input_is_rejected_before_side_effects(
    invalid_semantics: str,
) -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
    )
    run_input = _run_input()
    if invalid_semantics == "tool_budget":
        object.__setattr__(run_input.tool_policy_state, "tool_budget", 0)
    elif invalid_semantics == "pricing":
        assert run_input.pricing is not None
        object.__setattr__(run_input.pricing, "input_per_million", -1.0)
    elif invalid_semantics == "accepted_content":
        object.__setattr__(
            run_input.active_input.accepted_message.content,
            "value",
            "x" * (AgentUserMessage.CONTENT_MAX_LENGTH + 1),
        )
    elif invalid_semantics == "history_content":
        history_message = AgentUserMessage(ProductContent("prior"))
        object.__setattr__(
            history_message.content,
            "value",
            "x" * (AgentUserMessage.CONTENT_MAX_LENGTH + 1),
        )
        object.__setattr__(run_input, "history", (history_message,))
    else:
        object.__setattr__(
            run_input.active_input,
            "request_overlay",
            (run_input.active_input.accepted_message,),
        )

    with pytest.raises((TypeError, ValueError)):
        loop.run(run_input)

    assert order == []
    assert provider.calls == 0
    assert events.events == []
    assert usage.publications == []


def test_recursive_invalid_prepared_history_stops_before_turn_and_provider() -> None:
    class _InvalidPreparedHistorySource(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            turn_index: int,
            available_tools: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            preparation = super().prepare(
                history,
                active_input,
                turn_index,
                available_tools,
            )
            invalid_assistant = AgentAssistantMessage(
                ProductContent(_StringSubclass("invalid prepared content"))
            )
            return AgentLoopRequestPreparation(
                (*preparation.history, invalid_assistant),
                preparation.snapshot,
            )

    order: list[str] = []
    loop, provider, events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        request_source=_InvalidPreparedHistorySource(order),
    )

    with pytest.raises(TypeError):
        loop.run(_run_input())

    assert provider.calls == 0
    assert not any(isinstance(event, TurnStarted) for event in events.events)
    assert "status:provider_result" not in order


@pytest.mark.parametrize("anchor_shape", ["missing", "duplicate"])
def test_prepared_history_requires_one_accepted_identity_before_provider(
    anchor_shape: str,
) -> None:
    class _InvalidAnchorSource(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            turn_index: int,
            available_tools: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            preparation = super().prepare(
                history,
                active_input,
                turn_index,
                available_tools,
            )
            accepted = active_input.accepted_message
            prepared_history = () if anchor_shape == "missing" else (accepted, accepted)
            return AgentLoopRequestPreparation(
                prepared_history,
                preparation.snapshot,
            )

    order: list[str] = []
    loop, provider, events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        request_source=_InvalidAnchorSource(order),
    )

    with pytest.raises(
        ValueError,
        match="accepted_message must occur exactly once",
    ):
        loop.run(_run_input())

    assert provider.calls == 0
    assert not any(isinstance(event, TurnStarted) for event in events.events)
    assert "status:provider_result" not in order


def test_prepared_history_rejects_request_overlay_before_provider() -> None:
    class _LeakingOverlaySource(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            turn_index: int,
            available_tools: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            preparation = super().prepare(
                history,
                active_input,
                turn_index,
                available_tools,
            )
            return AgentLoopRequestPreparation(
                (*preparation.history, *active_input.request_overlay),
                preparation.snapshot,
            )

    order: list[str] = []
    overlay = AgentUserMessage(ProductContent("request only"))
    run_input = _run_input()
    object.__setattr__(
        run_input,
        "active_input",
        AgentActiveInput(run_input.active_input.accepted_message, (overlay,)),
    )
    loop, provider, events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        request_source=_LeakingOverlaySource(order),
    )

    with pytest.raises(ValueError, match="request_overlay messages"):
        loop.run(run_input)

    assert provider.calls == 0
    assert not any(isinstance(event, TurnStarted) for event in events.events)


def test_invalid_provider_usage_semantics_stop_before_status_callback() -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result(usage={"input_tokens": -1}))],
    )

    with pytest.raises(ValueError):
        loop.run(_run_input())

    assert provider.calls == 1
    assert "status:provider_result" not in order
    assert usage.publications == []
    assert not any(isinstance(event, TurnCompleted) for event in events.events)


@pytest.mark.parametrize(
    "invalid_semantics",
    [
        "pending",
        "running",
        "provider_mismatch",
        "model_mismatch",
    ],
)
def test_semantically_invalid_provider_result_stops_before_callbacks(
    invalid_semantics: str,
) -> None:
    if invalid_semantics == "pending":
        result = _provider_result(status=HarnessStatus.PENDING)
    elif invalid_semantics == "running":
        result = _provider_result(status=HarnessStatus.RUNNING)
    elif invalid_semantics == "provider_mismatch":
        result = replace(_provider_result(), provider_name="other-provider")
    else:
        result = replace(_provider_result(), model_id="other-model")
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=result)],
    )

    with pytest.raises((TypeError, ValueError)):
        loop.run(_run_input())

    assert provider.calls == 1
    assert "status:provider_result" not in order
    assert "status:provider_succeeded" not in order
    assert "status:provider_failed" not in order
    assert usage.publications == []
    assert not any(isinstance(event, ProviderFailed) for event in events.events)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)
    assert not any(isinstance(event, AgentRunCompleted) for event in events.events)


@pytest.mark.parametrize(
    "invalid_result",
    [
        replace(
            _provider_result(),
            tool_calls=cast(
                tuple[ProviderToolCall, ...],
                [_provider_call("provider-list")],
            ),
        ),
        replace(_provider_result(), provider_name=_StringSubclass("fake")),
        replace(_provider_result(), model_id=_StringSubclass("fake-model")),
        replace(_provider_result(), final_text=_StringSubclass("done")),
        replace(_provider_result(), started_at=_DatetimeSubclass.now(UTC)),
        replace(
            _provider_result(),
            usage={"nested": [_StringSubclass("invalid usage")]},
        ),
        replace(
            _provider_result(),
            metadata={"nested": [_StringSubclass("invalid metadata")]},
        ),
        _provider_result(
            calls=(_ProviderToolCallSubclass("provider-id", "fixture", "{}"),)
        ),
        _provider_result(
            calls=(
                ProviderToolCall(
                    _StringSubclass("provider-id"),
                    "fixture",
                    "{}",
                ),
            )
        ),
        _provider_result(
            calls=(
                ProviderToolCall(
                    "provider-id",
                    _StringSubclass("fixture"),
                    "{}",
                ),
            )
        ),
        _provider_result(
            calls=(
                ProviderToolCall(
                    "provider-id",
                    "fixture",
                    _StringSubclass("{}"),
                ),
            )
        ),
    ],
)
def test_recursive_invalid_provider_result_stops_before_status_and_usage(
    invalid_result: ProviderResult,
) -> None:
    order: list[str] = []
    loop, provider, events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=invalid_result)],
    )

    with pytest.raises(TypeError):
        loop.run(_run_input())

    assert provider.calls == 1
    assert "status:provider_result" not in order
    assert usage.publications == []
    assert not any(isinstance(event, ProviderFailed) for event in events.events)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)
    assert not any(isinstance(event, AgentRunCompleted) for event in events.events)


def test_port_outputs_require_exact_runtime_values_before_publication() -> None:
    class _ProviderResultSubclass(ProviderResult):
        pass

    class _ToolResultSubclass(AgentToolResultMessage):
        pass

    class _InvalidDefinitionTools(_Tools):
        def definitions(
            self,
            allowed_names: Sequence[str] | None = None,
            /,
        ) -> tuple[ToolDefinition, ...]:
            del allowed_names
            return cast(tuple[ToolDefinition, ...], [_TOOL])

    class _InvalidPolicyResultTools(_Tools):
        def error_result(
            self,
            call: AgentToolCall,
            output_text: str,
            /,
        ) -> AgentToolResultMessage:
            del output_text
            return _ToolResultSubclass(
                tool_request_id=f"pipy-tool-{call.provider_correlation_id}",
                tool_name=call.tool_name,
                content=ProductContent("invalid subclass"),
                provider_correlation_id=call.provider_correlation_id,
                is_error=True,
            )

    order: list[str] = []
    loop, _provider, _events, _usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=_provider_result())],
        tools=_InvalidDefinitionTools(order),
    )
    with pytest.raises(TypeError, match="tool definitions must be an exact tuple"):
        loop.run(_run_input())

    exact = _provider_result()
    subclass_result = _ProviderResultSubclass(
        status=exact.status,
        provider_name=exact.provider_name,
        model_id=exact.model_id,
        started_at=exact.started_at,
        ended_at=exact.ended_at,
        final_text=exact.final_text,
    )
    order = []
    loop, _provider, _events, usage = _make_loop(
        order,
        [ProviderTurnOutcome(result=subclass_result)],
    )
    with pytest.raises(TypeError, match="exact ProviderResult"):
        loop.run(_run_input())
    assert usage.publications == []
    assert "status:provider_result" not in order

    order = []
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    calls=(_provider_call("unknown", name="unknown"),)
                )
            )
        ],
        tools=_InvalidPolicyResultTools(order),
    )
    with pytest.raises(TypeError, match="exact AgentToolResultMessage"):
        loop.run(_run_input())
    assert not any(isinstance(event, ToolCallCompleted) for event in events.events)


@pytest.mark.parametrize(
    "invalid_semantics",
    ["tool_name", "provider_correlation_id", "tool_request_id"],
)
def test_invalid_executed_tool_result_stops_before_completion_and_effect(
    invalid_semantics: str,
) -> None:
    class _InvalidExecutionTools(_Tools):
        def execute(
            self,
            call: AgentToolCall,
            *,
            output_sink: ToolOutputSink | None = None,
            wait_for_interrupt: ToolInterruptWaiter | None = None,
            arguments: Any = None,
        ) -> ToolExecutionOutcome:
            del output_sink, wait_for_interrupt
            self._order.append(f"tool:execute:{call.provider_correlation_id}")
            self.executed.append(call)
            result = _tool_result(call)
            if invalid_semantics == "tool_name":
                object.__setattr__(result, "tool_name", "other-tool")
            elif invalid_semantics == "provider_correlation_id":
                object.__setattr__(result, "provider_correlation_id", "other-call")
            else:
                object.__setattr__(result, "tool_request_id", "provider-owned")
            return ToolExecutionOutcome(result)

    order: list[str] = []
    tools = _InvalidExecutionTools(order)
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(calls=(_provider_call("provider-1"),))
            )
        ],
        tools=tools,
    )

    with pytest.raises((TypeError, ValueError)):
        loop.run(_run_input())

    assert provider.calls == 1
    assert len(tools.executed) == 1
    assert not any(isinstance(event, ToolCallCompleted) for event in events.events)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)


def test_invalid_policy_error_result_stops_before_completion() -> None:
    class _MismatchedErrorResultTools(_Tools):
        def error_result(
            self,
            call: AgentToolCall,
            output_text: str,
            /,
        ) -> AgentToolResultMessage:
            result = super().error_result(call, output_text)
            object.__setattr__(result, "provider_correlation_id", "other-call")
            return result

    order: list[str] = []
    tools = _MismatchedErrorResultTools(order)
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(calls=(_provider_call("provider-1"),))
            )
        ],
        request_source=_RequestSource(order, authorized_names=()),
        tools=tools,
    )

    with pytest.raises((TypeError, ValueError)):
        loop.run(_run_input())

    assert provider.calls == 1
    assert not any(isinstance(event, ToolCallCompleted) for event in events.events)
    assert not any(isinstance(event, TurnCompleted) for event in events.events)


def test_invalid_skipped_tool_result_stops_before_turn_completion() -> None:
    class _InvalidSkippedResultTools(_Tools):
        def error_result(
            self,
            call: AgentToolCall,
            output_text: str,
            /,
        ) -> AgentToolResultMessage:
            result = super().error_result(call, output_text)
            object.__setattr__(result, "tool_name", "other-tool")
            return result

    order: list[str] = []
    first = AgentToolCall("provider-1", "fixture", ProductContent("{}"))
    tools = _InvalidSkippedResultTools(
        order,
        [
            ToolExecutionOutcome(
                _tool_result(first),
                interruption=ToolExecutionInterruption.OPERATOR_ABORT,
            )
        ],
    )
    loop, provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    calls=(
                        _provider_call("provider-1"),
                        _provider_call("provider-2"),
                    )
                )
            )
        ],
        tools=tools,
    )

    with pytest.raises((TypeError, ValueError)):
        loop.run(_run_input())

    assert provider.calls == 1
    completed = [
        event for event in events.events if isinstance(event, ToolCallCompleted)
    ]
    assert len(completed) == 1
    assert not any(isinstance(event, TurnCompleted) for event in events.events)


@pytest.mark.parametrize("shape", ["neither", "both", "reason-type", "snapshot-type"])
def test_preparation_requires_exactly_one_valid_snapshot_or_cancellation(
    shape: str,
) -> None:
    active = _run_input().active_input
    prepared = _RequestSource([]).prepare((active.accepted_message,), active, 0, ())
    snapshot = prepared.snapshot if shape == "both" else None
    reason = AgentCancellationReason.OPERATOR_ABORT if shape == "both" else None
    if shape == "reason-type":
        reason = cast(AgentCancellationReason, "operator_abort")
    if shape == "snapshot-type":
        snapshot = cast(AgentProviderRequestSnapshot, object())
    with pytest.raises((TypeError, ValueError)):
        AgentLoopRequestPreparation(prepared.history, snapshot, reason)


@pytest.mark.parametrize("turn_index", [0, 1])
@pytest.mark.parametrize("reason", list(AgentCancellationReason))
def test_preparation_cancellation_uses_canonical_settlement_and_allows_next_run(
    turn_index: int, reason: AgentCancellationReason
) -> None:
    order: list[str] = []

    class Source(_RequestSource):
        cancel_enabled = True

        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            current: int,
            definitions: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            if self.cancel_enabled and current == turn_index:
                order.append(f"request:{current}")
                return AgentLoopRequestPreparation(history, cancellation_reason=reason)
            return super().prepare(history, active_input, current, definitions)

    source = Source(order)
    prior_results = (
        [
            ProviderTurnOutcome(
                result=_provider_result(calls=(_provider_call("prior-tool"),))
            )
        ]
        if turn_index
        else []
    )
    queued = AgentQueuedInput(
        ProductContent("queued once"), AgentQueuedInputKind.FOLLOW_UP
    )
    queue = _QueuedInputs((queued,), order=order)
    tools = _Tools(order)
    loop, provider, events, usage = _make_loop(
        order,
        [*prior_results, ProviderTurnOutcome(result=_provider_result())],
        request_source=source,
        queued_input_port=queue,
        tools=tools,
    )
    run_input = _run_input()
    outcome = loop.run(run_input)
    assert outcome.result.cancellation_reason is reason
    assert provider.calls == turn_index
    assert len(tools.executed) == turn_index
    assert len(usage.publications) == turn_index
    assert outcome.next_input is queued and queue.calls == 1
    assert (
        sum(
            message is run_input.active_input.accepted_message
            for message in outcome.final_history
        )
        == 1
    )
    assert (
        sum(
            isinstance(message, AgentToolResultMessage)
            for message in outcome.final_history
        )
        == turn_index
    )
    assert (
        sum(
            isinstance(event, MessageCompleted)
            and event.message is run_input.active_input.accepted_message
            for event in events.events
        )
        == 1
    )
    assert order[-3:] == [
        "event:AgentRunCompleted",
        "event:AgentRunSettled",
        "queue:take_next",
    ]
    assert order.index("event:RunCancelled") < order.index("status:provider_cancelled")
    assert isinstance(events.events[-4], MessageCompleted)
    assert isinstance(events.events[-3], TurnCompleted)
    assert events.events[-3].outcome is AgentTurnOutcome.CANCELLED
    source.cancel_enabled = False
    resumed = loop.run(_run_input())
    assert resumed.result.outcome is AgentRunOutcome.SUCCEEDED
    assert provider.calls == turn_index + 1


@pytest.mark.parametrize("history_shape", ["missing", "duplicate", "overlay"])
def test_cancelled_preparation_validates_anchor_and_overlay_before_turn_start(
    history_shape: str,
) -> None:
    class Source(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            current: int,
            definitions: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            del history, current, definitions
            accepted = active_input.accepted_message
            histories = {
                "missing": (),
                "duplicate": (accepted, accepted),
                "overlay": (accepted, *active_input.request_overlay),
            }
            return AgentLoopRequestPreparation(
                histories[history_shape],
                cancellation_reason=AgentCancellationReason.OPERATOR_ABORT,
            )

    order: list[str] = []
    run_input = _run_input()
    run_input = replace(
        run_input,
        active_input=AgentActiveInput(
            run_input.active_input.accepted_message,
            (AgentUserMessage(ProductContent("private overlay")),),
        ),
    )
    loop, provider, events, usage = _make_loop(order, [], request_source=Source(order))
    with pytest.raises(ValueError):
        loop.run(run_input)
    assert provider.calls == 0 and usage.publications == []
    assert not any(
        isinstance(event, (TurnStarted, RunCancelled)) for event in events.events
    )


@pytest.mark.parametrize("turn_index", [0, 1])
def test_preparation_refusal_preserves_prior_effects_and_normal_handoff(
    turn_index: int,
) -> None:
    order: list[str] = []
    failure = AgentFailure("RequestPreparation", ProductContent("private reason"))

    class Source(_RequestSource):
        refuse = True

        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            current: int,
            definitions: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            if self.refuse and current == turn_index:
                return AgentLoopRequestPreparation(history, preparation_failure=failure)
            return super().prepare(history, active_input, current, definitions)

    source = Source(order)
    previous = (
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    calls=(_provider_call("prior"),), usage={"input_tokens": 7}
                )
            )
        ]
        if turn_index
        else []
    )
    queued = AgentQueuedInput(ProductContent("next"), AgentQueuedInputKind.FOLLOW_UP)
    queue = _QueuedInputs((queued,), order=order)
    tools = _Tools(order)
    loop, provider, sink, usage = _make_loop(
        order,
        [*previous, ProviderTurnOutcome(result=_provider_result())],
        request_source=source,
        tools=tools,
        queued_input_port=queue,
    )
    run_input = _run_input()
    outcome = loop.run(run_input)
    assert outcome.result.outcome is AgentRunOutcome.FAILED
    assert outcome.result.failure is failure and not outcome.terminate_session
    assert outcome.next_input is queued and queue.calls == 1
    assert provider.calls == turn_index and len(tools.executed) == turn_index
    assert len(usage.publications) == turn_index
    assert outcome.result.usage.input_tokens == 7 * turn_index
    assert (
        sum(m is run_input.active_input.accepted_message for m in outcome.final_history)
        == 1
    )
    assert (
        sum(isinstance(m, AgentToolResultMessage) for m in outcome.final_history)
        == turn_index
    )
    assert not any(isinstance(e, (ProviderFailed, RunCancelled)) for e in sink.events)
    refused_events = [
        e for e in sink.events if getattr(e, "turn_index", None) == turn_index
    ]
    assert [type(e) for e in refused_events] == (
        [TurnStarted, MessageStarted, MessageCompleted, TurnCompleted]
        if turn_index == 0
        else [TurnStarted, TurnCompleted]
    )
    assert isinstance(refused_events[-1], TurnCompleted)
    assert refused_events[-1].outcome is AgentTurnOutcome.FAILED
    assert refused_events[-1].message == AgentAssistantMessage(ProductContent(""))
    assert order[-3:] == [
        "event:AgentRunCompleted",
        "event:AgentRunSettled",
        "queue:take_next",
    ]
    assert "status:preparation_failed" in order
    source.refuse = False
    assert loop.run(_run_input()).result.outcome is AgentRunOutcome.SUCCEEDED
    assert provider.calls == turn_index + 1


@pytest.mark.parametrize("combination", ["request", "cancel", "all"])
def test_preparation_failure_is_exclusive(combination: str) -> None:
    active = _run_input().active_input
    normal = _RequestSource([]).prepare((active.accepted_message,), active, 0, ())
    with pytest.raises(ValueError, match="exactly one"):
        AgentLoopRequestPreparation(
            normal.history,
            snapshot=normal.snapshot if combination != "cancel" else None,
            cancellation_reason=AgentCancellationReason.OPERATOR_ABORT
            if combination != "request"
            else None,
            preparation_failure=AgentFailure("refused", ProductContent("reason")),
        )


@pytest.mark.parametrize(
    "field,value",
    [("error_type", ""), ("error_type", 42), ("message", "raw"), ("retryable", 1)],
)
def test_preparation_failure_is_recursively_revalidated(
    field: str, value: object
) -> None:
    failure = AgentFailure("refused", ProductContent("reason"))
    object.__setattr__(failure, field, value)
    with pytest.raises((TypeError, ValueError)):
        AgentLoopRequestPreparation((), preparation_failure=failure)


@pytest.mark.parametrize("history_shape", ["missing", "duplicate", "overlay"])
def test_refused_preparation_validates_history_before_turn_start(
    history_shape: str,
) -> None:
    class Source(_RequestSource):
        def prepare(
            self,
            history: tuple[AgentMessage, ...],
            active_input: AgentActiveInput,
            current: int,
            definitions: tuple[ToolDefinition, ...],
        ) -> AgentLoopRequestPreparation:
            accepted = active_input.accepted_message
            histories = {
                "missing": (),
                "duplicate": (accepted, accepted),
                "overlay": (accepted, *active_input.request_overlay),
            }
            return AgentLoopRequestPreparation(
                histories[history_shape],
                preparation_failure=AgentFailure("refused", ProductContent("reason")),
            )

    order: list[str] = []
    run_input = _run_input()
    run_input = replace(
        run_input,
        active_input=AgentActiveInput(
            run_input.active_input.accepted_message,
            (AgentUserMessage(ProductContent("overlay")),),
        ),
    )
    loop, provider, events, usage = _make_loop(order, [], request_source=Source(order))
    with pytest.raises(ValueError):
        loop.run(run_input)
    assert provider.calls == 0 and not usage.publications
    assert not any(isinstance(e, TurnStarted) for e in events.events)


@pytest.mark.parametrize(
    "action",
    [
        AgentToolPolicyAction.SETTLED,
        AgentToolPolicyAction.UNAUTHORIZED,
        AgentToolPolicyAction.BLOCKED,
        AgentToolPolicyAction.BUDGET_EXHAUSTED,
        AgentToolPolicyAction.MALFORMED,
        AgentToolPolicyAction.INTERRUPTED,
    ],
)
def test_settle_seam_returns_result_and_transition_without_recording(
    action: AgentToolPolicyAction,
) -> None:
    order: list[str] = []
    call = AgentToolCall("child", "fixture", ProductContent("{}"))
    execution = ToolExecutionOutcome(
        _tool_result(call),
        malformed_arguments=action is AgentToolPolicyAction.MALFORMED,
        interruption=(
            ToolExecutionInterruption.OPERATOR_ABORT
            if action is AgentToolPolicyAction.INTERRUPTED
            else ToolExecutionInterruption.SETTLED
        ),
        execution_seconds=0.25,
    )
    status = _StatusPolicy(order)
    policy = _ToolPolicy(order, blocked=action is AgentToolPolicyAction.BLOCKED)
    loop, provider, events, _ = _make_loop(
        order,
        [],
        tools=_Tools(order, [execution]),
        tool_policy=policy,
        status_policy=status,
    )
    run_input = _run_input(tool_budget=1)
    preparation = _RequestSource(
        order,
        authorized_names=() if action is AgentToolPolicyAction.UNAUTHORIZED else None,
    ).prepare(
        (run_input.active_input.accepted_message,), run_input.active_input, 0, (_TOOL,)
    )
    assert preparation.snapshot is not None
    tool_state = replace(
        run_input.tool_policy_state,
        invocations_this_turn=int(action is AgentToolPolicyAction.BUDGET_EXHAUSTED),
    )
    published: list[AgentToolPolicyState] = []

    def publish_budget(state: AgentToolPolicyState) -> None:
        order.append("budget:publish")
        published.append(state)

    settled = loop._settle_tool_call(
        tool_state, preparation.snapshot, call, 0, publish_budget
    )

    assert settled.transition.action is action
    assert settled.result.provider_correlation_id == "child"
    assert provider.calls == 0
    assert status.tool_states == []
    executed = action in {
        AgentToolPolicyAction.SETTLED,
        AgentToolPolicyAction.MALFORMED,
        AgentToolPolicyAction.INTERRUPTED,
    }
    assert _event_names(events.events) == (
        ["ToolCallStarted", "ToolCallUpdated", "ToolCallCompleted"]
        if executed
        else ["ToolCallStarted", "ToolCallCompleted"]
    )
    completed = events.events[-1]
    assert isinstance(completed, ToolCallCompleted)
    assert (completed.duration_seconds is not None) is executed
    # Pi's durationMs is the tool's own run as the executor measured it,
    # without the hooks around it; absent when the tool never ran.
    assert completed.execution_seconds == (0.25 if executed else None)
    assert ("policy:transform:child" in order) is executed
    assert policy.before_calls == int(
        action
        not in {
            AgentToolPolicyAction.UNAUTHORIZED,
            AgentToolPolicyAction.BUDGET_EXHAUSTED,
        }
    )
    if action is AgentToolPolicyAction.BUDGET_EXHAUSTED:
        assert published == [settled.transition.state]
        assert order.index("budget:publish") < order.index("tool:error:child")
    else:
        assert published == []
    if action is AgentToolPolicyAction.INTERRUPTED:
        assert settled.transition.state is tool_state


@pytest.mark.parametrize("field", ["reserved_parent_slot", "nested_malformed_count"])
def test_new_run_rejects_inherited_nested_lifecycle(field: str) -> None:
    run_input = _run_input()
    tool_state = replace(run_input.tool_policy_state)
    object.__setattr__(
        tool_state, field, True if field == "reserved_parent_slot" else 1
    )
    with pytest.raises(ValueError, match="inherit nested lifecycle"):
        replace(run_input, tool_policy_state=tool_state)


def test_finished_run_rejects_leaked_parent_reservation() -> None:
    loop, _, _, _ = _make_loop([], [ProviderTurnOutcome(result=_provider_result())])
    outcome = loop.run(_run_input())
    with pytest.raises(ValueError, match="retain a parent reservation"):
        replace(
            outcome,
            final_tool_state=replace(
                outcome.final_tool_state, reserved_parent_slot=True
            ),
        )


def test_headless_loop_passes_retry_observer_and_accepts_each_attempt() -> None:
    from pipy_harness.native.agent.provider_retry import ProviderManagedRetryPolicy
    from pipy_harness.native.agent.provider_turn import (
        ProviderRetryObserver,
        ProviderTurnExecutor,
    )
    from pipy_harness.native.agent_loop_policy import materialize_provider_request

    class Provider:
        name = "fake"
        model_id = "fake-model"
        supports_tool_calls = True
        calls = 0

        def complete(
            self, request: ProviderRequest, **kwargs: object
        ) -> ProviderResult:
            del request, kwargs
            self.calls += 1
            return (
                replace(
                    _provider_result(status=HarnessStatus.FAILED),
                    metadata={"retryable": True},
                )
                if self.calls == 1
                else _provider_result()
            )

    provider = Provider()

    class Turn:
        def complete(
            self,
            snapshot: AgentProviderRequestSnapshot,
            event_sink: AgentEventSink,
            turn_index: int,
            /,
        ) -> ProviderTurnOutcome:
            assert isinstance(event_sink, ProviderRetryObserver)
            return ProviderTurnExecutor(retry_sleep=lambda _: None).complete(
                provider,
                materialize_provider_request(snapshot),
                event_sink,
                turn_index=turn_index,
                retry_policy=ProviderManagedRetryPolicy(2, 0, 0),
                before_reissue=lambda: None,
            )

    order: list[str] = []
    events = _EventSink(order)
    source = _RequestSource(order)
    loop = AgentLoop(
        request_source=source,
        provider_turn=Turn(),
        tool_capabilities=_Tools(order),
        tool_policy=_ToolPolicy(order),
        event_sink=events,
        usage_publisher=_UsagePublisher(order),
        queued_input_port=_QueuedInputs(),
        status_policy=_StatusPolicy(order),
    )
    outcome = loop.run(_run_input())
    assert provider.calls == 2
    assert len(source.histories) == 1
    completions = [e for e in events.events if isinstance(e, AgentRunCompleted)]
    assert [e.result.will_retry for e in completions] == [True, False]
    assert len([e for e in events.events if isinstance(e, AgentRunSettled)]) == 1
    assert outcome.result.outcome is AgentRunOutcome.SUCCEEDED


# -- Pi ``prepareToolCall``: validation, then the tool_call policy ----------


def test_arguments_that_fail_validation_reach_no_tool_policy() -> None:
    # Pi validates the arguments before ``beforeToolCall``; a call that fails
    # validation settles without the tool_call or tool_result hooks.
    order: list[str] = []
    tools = _Tools(order)
    policy = _ToolPolicy(order)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p1", arguments="[1]"),)
                )
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        tool_policy=policy,
    )

    outcome = loop.run(_run_input())

    assert policy.before_calls == 0
    assert not any(entry.startswith("policy:") for entry in order)
    assert tools.executed == []
    completed = next(e for e in events.events if isinstance(e, ToolCallCompleted))
    assert completed.result.is_error
    assert completed.result.content.value == "bad arguments"
    assert outcome.final_tool_state.malformed_argument_count == 1


def test_the_arguments_a_tool_policy_leaves_are_what_runs() -> None:
    # Pi: "To modify arguments, mutate ``event.input`` in place"; the
    # transcript keeps the call the model made.
    order: list[str] = []
    tools = _Tools(order)

    def change(arguments: dict[str, Any]) -> None:
        arguments["path"] = "changed"

    policy = _ToolPolicy(order, change_arguments=change)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling",
                    calls=(_provider_call("p1", arguments='{"path": "asked"}'),),
                )
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        tool_policy=policy,
    )

    outcome = loop.run(_run_input())

    assert policy.seen == [("p1", {"path": "asked"}, None)]
    (ran,) = tools.executed
    assert json.loads(ran.arguments_json.value) == {"path": "changed"}
    assert tools.arguments == [{"path": "changed"}]
    assistant = next(
        m for m in outcome.result.messages if isinstance(m, AgentAssistantMessage)
    )
    assert assistant.tool_calls[0].arguments_json.value == '{"path": "asked"}'
    started = next(e for e in events.events if isinstance(e, ToolCallStarted))
    assert started.call.arguments_json.value == '{"path": "asked"}'
    assert outcome.final_tool_state.tool_invocation_count == 1


def test_arguments_a_tool_policy_left_as_they_were_run_the_call_itself() -> None:
    order: list[str] = []
    tools = _Tools(order)
    policy = _ToolPolicy(order, change_arguments=lambda arguments: None)
    loop, _provider, _events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling",
                    calls=(_provider_call("p1", arguments='{ "b": 1, "a": [2] }'),),
                )
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        tool_policy=policy,
    )

    loop.run(_run_input())

    (ran,) = tools.executed
    assert ran.arguments_json.value == '{ "b": 1, "a": [2] }'


def test_arguments_a_tool_policy_made_invalid_are_not_malformed() -> None:
    # The tool validates changed arguments again; what fails is the hook's
    # doing, so the model's malformed count does not grow.
    order: list[str] = []
    invalid = ToolExecutionOutcome(
        _tool_result(
            AgentToolCall("p1", "fixture", ProductContent("{}")),
            "fixture.path: expected string",
            is_error=True,
        ),
        malformed_arguments=True,
    )
    tools = _Tools(order, [invalid])

    def change(arguments: dict[str, Any]) -> None:
        arguments["path"] = 3

    policy = _ToolPolicy(order, change_arguments=change)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result(
                    "calling", calls=(_provider_call("p1", arguments='{"path": "a"}'),)
                )
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        tool_policy=policy,
    )

    outcome = loop.run(_run_input())

    completed = next(e for e in events.events if isinstance(e, ToolCallCompleted))
    assert completed.result.is_error
    assert outcome.final_tool_state.malformed_argument_count == 0
    assert outcome.final_tool_state.consecutive_malformed_streak == 0


def test_arguments_a_tool_policy_left_that_are_not_json_block_the_call() -> None:
    order: list[str] = []
    tools = _Tools(order)

    def change(arguments: dict[str, Any]) -> None:
        arguments["path"] = object()

    policy = _ToolPolicy(order, change_arguments=change)
    loop, _provider, events, _usage = _make_loop(
        order,
        [
            ProviderTurnOutcome(
                result=_provider_result("calling", calls=(_provider_call("p1"),))
            ),
            ProviderTurnOutcome(result=_provider_result()),
        ],
        tools=tools,
        tool_policy=policy,
    )

    loop.run(_run_input())

    assert tools.executed == []
    completed = next(e for e in events.events if isinstance(e, ToolCallCompleted))
    assert completed.result.is_error
    assert completed.result.content.value == (
        "blocked by extension: tool_call hooks left arguments that are not JSON"
    )
