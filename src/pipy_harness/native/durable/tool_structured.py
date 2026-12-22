"""A durable tool result's structured output after its hooks (DE24d).

Adapted from Pi durable 1.5.0 ``harness/tool.ts`` (pin ``f9a26365``:
``finalResult``, ``structuredOutputError``, ``outputValue``). After the
``afterTool`` hooks an executed call's ``structured_content`` is checked
against the tool's ``output_schema``:

- a tool without a schema returns no value; a schema tool returns one on
  success, and it matches the schema;
- a model-issued call that breaks this only loses the value (the model never
  reads it) and the host is told through the agent source's report sink;
- a nested call that breaks it gets an error result without the value and an
  ``invalid_structured_output`` diagnostic;
- a nested call of a tool without a schema gets its output text as the
  value, and a schema tool's error result without a value and without an
  error diagnostic gets its text as a ``tool_error`` diagnostic.

The ordinary (non-durable) loop does not check structured content; this is
a durable-only rule, as in Pi, where only the durable Harness has it.
The schema check is pi-schema's as ``tools.foreign_schema`` ports it
(``pi_schema_errors``, DE45c-R3): its first error names the mismatch.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from pipy_harness.native.agent.content import (
    NO_STRUCTURED_CONTENT,
    ImageContent,
    TextContent,
)
from pipy_harness.native.agent.messages import AgentToolCall, AgentToolResultMessage
from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
from pipy_harness.native.tools.base import ToolArgumentError, ToolPort
from pipy_harness.native.tools.pi_schema import (
    pi_error_path,
    pi_schema_errors,
    pi_tool_arguments,
)

from .codec import OwnedJson
from .tool_output_values import bound_text, exceeds_bound
from .tool_output_window import truncated_tree
from .tool_progress_values import (
    DIAGNOSTIC_CHARACTERS,
    HARNESS_DIAGNOSTIC_CHARACTERS,
    Diagnostic,
)

Tree = dict[str, Any]


class StructuredOutputBroken(Exception):
    """Reported to the host: a tool's structured output broke its contract."""


def contract_error(name: str, schema: Tree | None, result: Any) -> str | None:
    """Pi ``structuredOutputError``: why the result's structured output breaks
    the tool's contract (its ``output_schema``), or ``None``."""
    value = result.structured_content
    if schema is None:
        if value is NO_STRUCTURED_CONTENT:
            return None
        return (
            f"Tool {name} returned structuredOutput but declares no "
            "structuredOutputSchema"
        )
    if value is NO_STRUCTURED_CONTENT:
        return None if result.is_error else f"Tool {name} returned no structuredOutput"
    try:
        errors = pi_schema_errors(schema, value)
    except RecursionError:
        # A recursive schema follows the value down; one nested deeper than
        # the validator can go breaks the contract like any other mismatch.
        return (
            f"Tool {name} returned structuredOutput that does not match its "
            "schema: root: nested too deeply"
        )
    if errors:
        path, message = errors[0]
        return (
            f"Tool {name} returned structuredOutput that does not match its "
            f"schema: {pi_error_path(path)}: {message}"
        )
    return None


def harness_diagnostic(code: str, message: str, earlier: list[Tree]) -> Tree | None:
    """An error diagnostic of the Harness, shortened to the room the
    diagnostics budget has left after ``earlier`` (the tool's own and any
    Harness diagnostic already there, such as a retained-output
    truncation); ``None`` when not even its code fits."""
    used = sum(len(Diagnostic(**row).render()) + 1 for row in earlier)
    left = DIAGNOSTIC_CHARACTERS + HARNESS_DIAGNOSTIC_CHARACTERS - used
    prefix = len(f"[error ({code})] ") + 1
    room = min(HARNESS_DIAGNOSTIC_CHARACTERS, left) - prefix
    if room < 1:
        return None
    if len(message) > room:
        message = message[: room - 1] + "…"
    return Diagnostic("error", message, code).tree()


def harness_error_diagnostic(code: str, message: str) -> Tree:
    """The one ``error`` diagnostic of a result the Harness writes itself
    without running the tool (Pi ``harnessError``, DE24e2d). Such a result
    has no output and no diagnostics of the tool's, so its message may use
    a whole diagnostic's budget; a longer one is shortened with ``…``."""
    return Diagnostic("error", _shortened(message, len(code)), code).tree()


def _shortened(message: str, code: int) -> str:
    room = DIAGNOSTIC_CHARACTERS - code
    return message if len(message) <= room else message[: room - 1] + "…"


class HarnessExecutor(ToolExecutor):
    """The ``call`` phase's executor. Each error result it builds becomes a
    Harness diagnostic (DE24e2d), so its text is shortened to the
    diagnostic budget before the result is built: a tool's
    ``prepare_arguments`` error or a validator's message may be longer than
    the diagnostic budget, which would fault the task instead of settling
    ``invalid_arguments``.

    Arguments are checked as Pi's ``validateToolArguments`` checks them
    (DE45c-R3, U49): coerced by pi-schema's three passes and refused with
    its text, before and after ``beforeTool``. A schema pipy wrote itself
    (``schema_mode="strict"``) keeps pipy's rule that an object without
    ``additionalProperties`` is closed, as pi-schema's ``obj()`` is."""

    def error_result(
        self, call: AgentToolCall, output_text: str
    ) -> AgentToolResultMessage:
        return super().error_result(call, _shortened(output_text, 0))

    def _checked_arguments(
        self, call: AgentToolCall, tool: ToolPort, arguments: object
    ) -> dict[str, Any] | ToolExecutionOutcome:
        definition = tool.definition
        schema = definition.input_schema
        mode = getattr(tool, "checked_mode", None) or definition.schema_mode
        if mode != "foreign":
            schema = _closed(schema)
        try:
            return pi_tool_arguments(
                tool_name=call.tool_name, schema=schema, arguments=arguments
            )
        except ToolArgumentError as error:
            return ToolExecutionOutcome(
                self.error_result(call, str(error)), malformed_arguments=True
            )


class CommittedExecutor(ToolExecutor):
    """The ``execute`` phase's executor: the tool runs with the arguments
    its intent committed, as Pi's ``run`` executes what ``validate``
    returned, without checking or coercing them again (DE45c-R3). A check
    by other rules could refuse, or change, what the ``call`` phase
    accepted, on a fresh run and on a replay alike."""

    def _checked_arguments(
        self, call: AgentToolCall, tool: ToolPort, arguments: object
    ) -> dict[str, Any] | ToolExecutionOutcome:
        if type(arguments) is dict:
            return copy.deepcopy(arguments)
        return super()._checked_arguments(call, tool, arguments)


def _closed(schema: Any) -> Any:
    """A strict schema with ``additionalProperties: false`` written out on
    each object that leaves it out (pipy's strict default)."""
    if not isinstance(schema, Mapping):
        return schema
    closed = dict(schema)
    if closed.get("type") == "object":
        closed.setdefault("additionalProperties", False)
    properties = closed.get("properties")
    if isinstance(properties, Mapping):
        closed["properties"] = {
            name: _closed(child) for name, child in properties.items()
        }
    if isinstance(closed.get("items"), Mapping):
        closed["items"] = _closed(closed["items"])
    return closed


def output_value(result: Any, limits: Tree | None = None) -> object:
    """Pi ``outputValue``: the bounded text, or for a result with blocks the
    one image or text, or the list of its items. Block texts are not bounded
    (Pi bounds the whole content; DE25)."""
    if not result.blocks:
        text = result.content.value
        if limits is None and not exceeds_bound(text):
            return text
        return bound_text(text, limits).content
    items: list[object] = []
    for block in result.blocks:
        if type(block) is TextContent:
            items.append({"type": "text", "text": block.text})
        elif type(block) is ImageContent:
            items.append(
                {"type": "image", "data": block.data, "mimeType": block.mime_type}
            )
    if len(items) == 1:
        only = items[0]
        assert type(only) is dict
        return only["text"] if only["type"] == "text" else only
    return items


# The structured content a model-issued call stores, in bytes of JSON.
# The model never reads it, so more would only repeat a long output in the
# receipt, the entry and every later request's checkpoint.
MODEL_STRUCTURED_BYTES = 50 * 1024


def without_unstorable(outcome: ToolExecutionOutcome) -> ToolExecutionOutcome:
    """``outcome`` without structured content the store refuses (an integer
    with no exact 64-bit float value). The tool succeeded and its text says
    so: a failure would invite the model to repeat the action. An MCP result
    loses only its ``structuredContent``; its content blocks stay."""
    value = outcome.result.structured_content
    if value is NO_STRUCTURED_CONTENT or _storable(value):
        return outcome
    kept: object = NO_STRUCTURED_CONTENT
    if isinstance(value, Mapping) and "structuredContent" in value:
        rest = {k: v for k, v in value.items() if k != "structuredContent"}
        if _storable(rest):
            kept = rest
    return replace(outcome, result=replace(outcome.result, structured_content=kept))


def _storable(value: object) -> bool:
    try:
        OwnedJson(value)
    except (TypeError, ValueError, RecursionError, OverflowError):
        return False
    return True


def without_unread(outcome: ToolExecutionOutcome) -> ToolExecutionOutcome:
    """A model-issued call's ``outcome`` without structured content over
    ``MODEL_STRUCTURED_BYTES``."""
    value = outcome.result.structured_content
    if (
        value is NO_STRUCTURED_CONTENT
        or len(json.dumps(value, ensure_ascii=False).encode("utf-8", "surrogatepass"))
        <= MODEL_STRUCTURED_BYTES
    ):
        return outcome
    result = replace(outcome.result, structured_content=NO_STRUCTURED_CONTENT)
    return replace(outcome, result=result)


def final(
    name: str,
    schema: Tree | None,
    outcome: ToolExecutionOutcome,
    reported: list[Tree],
    *,
    nested: bool,
    limits: Tree | None = None,
) -> tuple[ToolExecutionOutcome, list[Tree], str | None]:
    """Pi ``finalResult`` after the hooks: the outcome, the Harness's own
    diagnostics to add after ``reported``, and the host report of a
    model-issued call whose structured output broke the contract."""
    result = outcome.result
    harness: list[Tree] = []
    if limits is not None and limits.get("bound") == "pi":
        # Pi bounds the result after the hooks and says so (DE33f).
        cut = bound_text(result.content.value, limits)
        if cut.truncated:
            harness.append(
                truncated_tree(cut.dropped_lines, cut.dropped_bytes, limits["retain"])
            )
    broken = contract_error(name, schema, result)
    if broken is not None:
        result = replace(result, structured_content=NO_STRUCTURED_CONTENT)
        if nested:
            result = replace(result, is_error=True)
            added = harness_diagnostic("invalid_structured_output", broken, reported)
            if added is not None:
                harness.append(added)
    if nested and schema is None:
        result = replace(result, structured_content=output_value(result, limits))
    if (
        nested
        and schema is not None
        and result.is_error
        and result.structured_content is NO_STRUCTURED_CONTENT
        and not any(
            isinstance(row, Mapping) and row.get("severity") == "error"
            for row in (*reported, *harness)
        )
    ):
        text = bound_text(result.content.value, limits).content
        added = (
            harness_diagnostic("tool_error", text, [*reported, *harness])
            if text
            else None
        )
        if added is not None:
            harness.append(added)
    if result is not outcome.result:
        outcome = replace(outcome, result=result)
    return outcome, harness, None if nested else broken
