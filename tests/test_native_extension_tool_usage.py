"""DE45c-R5: ``tool_result`` handlers see and replace a result's usage (P19).

Pi 1.5.0 (pin ``f9a26365``) ``packages/coding-agent/src/core/extensions/
types.ts``: ``ToolResultEvent.usage`` is the tool execution's own usage, and
a handler's ``ToolResultEventResult.usage`` replaces it. Native: the
``ToolResultEvent`` carries ``usage``, a ``ToolResultTransform`` with
``usage`` replaces it, and the ordinary policy returns it as the
``AgentToolResultTransform``'s ``usage`` (``None`` keeps the result's).
"""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from session_generation_test_support import build_test_projection

from pipy_harness.extensions import ToolResultTransform
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentMessageUsage, AgentUsageCost
from pipy_harness.native.extension_hooks import (
    _compose_extension_bundle,
    dispatch_tool_result_hooks,
)
from pipy_harness.native.extension_types import ExtensionModelRuntimeControl
from pipy_harness.native.extensions.message_routing import GenerationMessageRouting
from pipy_harness.native.repl.extension_operations import SessionExtensionOperations
from pipy_harness.native.session_generation import (
    SessionExtensionGeneration,
    SessionGenerationRef,
)

SPENT = AgentMessageUsage(
    input=1,
    output=2,
    cache_read=3,
    cache_write=4,
    total_tokens=10,
    cost=AgentUsageCost(
        input=0.1, output=0.2, cache_read=0.3, cache_write=0.4, total=1
    ),
)
REPLACED = AgentMessageUsage(
    input=5, output=0, total_tokens=5, cost=AgentUsageCost(0, 0, 0, 0, 0)
)


def dispatch(*hooks: Any, usage: AgentMessageUsage | None = SPENT) -> Any:
    return dispatch_tool_result_hooks(
        hooks,
        tool_name="spend",
        content="spent",
        is_error=False,
        cwd=".",
        has_ui=False,
        usage=usage,
    )


def test_a_handler_sees_the_usage_and_replaces_it():
    seen: list[object] = []

    def observe(event: Any, ctx: Any) -> None:
        seen.append(event.usage)

    def flag(event: Any, ctx: Any) -> ToolResultTransform:
        return ToolResultTransform(is_error=False)

    def spend_less(event: Any, ctx: Any) -> ToolResultTransform:
        return ToolResultTransform(usage=REPLACED)

    result = dispatch(observe, flag, observe, spend_less, observe)
    assert seen == [SPENT, SPENT, REPLACED]
    assert result is not None and result.usage == REPLACED


def test_a_transform_without_usage_keeps_it():
    def flag(event: Any, ctx: Any) -> ToolResultTransform:
        return ToolResultTransform(is_error=True)

    result = dispatch(flag)
    assert result is not None and result.is_error is True and result.usage == SPENT
    # A result without usage stays without one.
    assert dispatch(flag, usage=None).usage is None


def test_a_handler_adds_usage_to_a_result_without_one():
    def spend(event: Any, ctx: Any) -> ToolResultTransform:
        assert event.usage is None
        return ToolResultTransform(usage=REPLACED)

    assert dispatch(spend, usage=None).usage == REPLACED


@pytest.mark.parametrize(
    "usage", [{"input": 1}, 3, True, AgentMessageUsage(cache_read=2**53)]
)
def test_a_usage_of_another_kind_changes_nothing(usage):
    def odd(event: Any, ctx: Any) -> ToolResultTransform:
        return ToolResultTransform(content="changed", usage=usage)

    assert dispatch(odd) is None


def _operations(tmp_path: Path, hook: Any) -> SessionExtensionOperations:
    lock = threading.RLock()
    user_outbox: list[Any] = []
    custom_outbox: list[Any] = []
    routing = GenerationMessageRouting(user_outbox, custom_outbox, mutex=lock)
    runtime = _compose_extension_bundle((), user_outbox, custom_outbox, routing)
    projection = build_test_projection(runtime, {}, queue_mutex=lock)
    projection = replace(
        projection, hooks=replace(projection.hooks, tool_result=(hook,))
    )
    generation = SessionExtensionGeneration(runtime, projection)
    model_runtime = ExtensionModelRuntimeControl()
    return SessionExtensionOperations(
        generation_ref=SessionGenerationRef(generation, lock=lock),
        cwd=str(tmp_path),
        has_ui=False,
        notify_sink=None,
        ui_driver=None,
        project_trusted=True,
        model_runtime_factory=lambda _generation_id, _allow_model: model_runtime,
    )


def test_the_ordinary_policy_passes_the_usage_through_the_handlers(tmp_path):
    seen: list[object] = []

    def spend_less(event: Any, ctx: Any) -> ToolResultTransform:
        seen.append(event.usage)
        return ToolResultTransform(usage=REPLACED)

    transformed = _operations(tmp_path, spend_less).transform_tool_result(
        tool_name="spend",
        content=ProductContent("spent"),
        is_error=False,
        usage=SPENT,
    )
    assert seen == [SPENT]
    assert transformed.usage == REPLACED


def test_the_ordinary_policy_keeps_the_usage_a_handler_leaves(tmp_path):
    def flag(event: Any, ctx: Any) -> ToolResultTransform:
        return ToolResultTransform(is_error=True)

    transformed = _operations(tmp_path, flag).transform_tool_result(
        tool_name="spend",
        content=ProductContent("spent"),
        is_error=False,
        usage=SPENT,
    )
    assert transformed.is_error is True and transformed.usage == SPENT
