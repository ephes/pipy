"""The hidden children of ``models.classify`` and ``models.generate_images``
(DE38b5).

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/models.ts``
(``CLASSIFY_TOOL``, ``GENERATE_IMAGES_TOOL``, ``MODEL_CALLS``,
``MAX_CONCURRENT_MODEL_CALLS``, ``createModelTools``) and
``src/codemode/codemode.ts`` (``asToolCall``), in Python spelling (DE38
decisions 5 to 7):

- A script's call of ``models.classify(model, context)`` or
  ``models.generate_images(model, context)`` is a paid effect, so the
  durable tool turns it, before any row or replay match, into a call of a
  hidden tool with the same call id (:func:`as_tool_call`): a nested call
  keyed ``c<id>`` with its own task, live row, abort, usage and replay
  policy. Its arguments are ``{"model", "context"}``, a missing one
  ``None``; a model that names a provider and an id keeps only those two
  (decision 6), so nothing else the script put on it reaches the receipt.
- The two tools (:data:`CLASSIFY_TOOL`, :data:`GENERATE_IMAGES_TOOL`) take
  open parameters, declare an output schema that accepts any value, are
  callable only by tools and keep the default ``unsafe`` replay policy
  (:func:`model_tools`). Their names carry code mode's internal prefix, so
  no listing, search, namespace or section shows them; the codemode
  extension installs them with the tool when it has a catalog and a model
  operations port.
- Each child runs DE38b1's request and result contract
  (``codemode_model_calls.py``) with the child's cancellation and its own
  phase span as telemetry; a lookup or validation failure is the child's
  error result with the message as an error diagnostic, so the script's
  call raises ``ValueError`` with it and nothing is sent.
- At most :data:`MAX_CONCURRENT_MODEL_CALLS` paid calls of one script run
  at once (``codemode_journal.py``); the others wait in issue order.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b5).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.catalog_types import ModelCatalogPort
from pipy_harness.native.codemode.deterministic import HostCall
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperationsPort
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

from .codemode_discovery import CODEMODE_INTERNAL_PREFIX
from .codemode_model_calls import (
    CLASSIFY,
    GENERATE_IMAGES,
    ModelCallError,
    ModelCallResult,
    classify_call,
    generate_images_call,
)

if TYPE_CHECKING:
    from .generation_agent import DurableTool
    from .tool_execution import ToolRegistration

CLASSIFY_TOOL: Final = CODEMODE_INTERNAL_PREFIX + "models_classify"
GENERATE_IMAGES_TOOL: Final = CODEMODE_INTERNAL_PREFIX + "models_generate_images"
# The hidden tool of each paid global (Pi ``MODEL_CALLS``).
MODEL_CALLS: Final[Mapping[str, str]] = MappingProxyType(
    {CLASSIFY: CLASSIFY_TOOL, GENERATE_IMAGES: GENERATE_IMAGES_TOOL}
)
# The public name a call row shows for each hidden tool (decision 5).
PUBLIC_NAMES: Final[Mapping[str, str]] = MappingProxyType(
    {tool: name for name, tool in MODEL_CALLS.items()}
)
# Paid calls one script may have running; the others wait (Pi).
MAX_CONCURRENT_MODEL_CALLS: Final = 4
# Pi ``obj({ model: unknown(), context: unknown() }, { open: true })``.
MODEL_CALL_PARAMETERS: Final[Mapping[str, Any]] = MappingProxyType(
    {"type": "object", "properties": {"model": {}, "context": {}}}
)
# Pi ``structuredOutputSchema: unknown()``: any value.
ANY_OUTPUT: Final[Mapping[str, Any]] = MappingProxyType({})
IMPLEMENTATIONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        CLASSIFY_TOOL: "pi.codemode.models.classify",
        GENERATE_IMAGES_TOOL: "pi.codemode.models.generateImages",
    }
)


def as_tool_call(call: HostCall) -> HostCall:
    """Pi ``asToolCall``: a script's call of a paid global as the call of
    its hidden tool, with the same id; any other call unchanged."""

    tool = MODEL_CALLS.get(call.name) if call.target == "global" else None
    if tool is None:
        return call
    args = call.args if type(call.args) is list else []
    model = args[0] if args else None
    context = args[1] if len(args) > 1 else None
    return HostCall(
        call.id, "tool", tool, {"model": model_identity(model), "context": context}
    )


def model_identity(model: Any) -> Any:
    """A model that names a provider and an id as those two alone
    (decision 6); anything else as the script gave it, for the child to
    refuse with its own message."""

    if (
        type(model) is dict
        and type(model.get("provider")) is str
        and type(model.get("id")) is str
    ):
        return {"provider": model["provider"], "id": model["id"]}
    return model


def count_images(value: Any) -> int:
    """Pi ``countImages``: the image blocks in a ``models.generate_images``
    result's ``output`` list; anything else counts none."""

    output = value.get("output") if type(value) is dict else None
    if type(output) is not list:
        return 0
    return sum(
        1 for item in output if type(item) is dict and item.get("type") == "image"
    )


def _definition(tool: str, public: str) -> ToolDefinition:
    return ToolDefinition(
        tool,
        f"{public}() of code mode scripts.",
        dict(MODEL_CALL_PARAMETERS),
        output_schema=dict(ANY_OUTPUT),
        schema_mode="foreign",
    )


def _revision(definition: ToolDefinition) -> str:
    declared = tool_declaration(definition)
    return hashlib.sha256(
        json.dumps(
            [
                declared.name,
                declared.description,
                declared.parameters_json,
                dict(ANY_OUTPUT),
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


Call = Callable[..., ModelCallResult]


class ModelCallTool:
    """One hidden child (Pi ``createModelTools``' ``execute``): the script's
    model and context, the trusted catalog, the host's operations, the
    child's cancellation and phase span."""

    def __init__(
        self,
        tool: str,
        call: Call,
        catalog: ModelCatalogPort,
        operations: ModelOperationsPort,
    ) -> None:
        self.definition = _definition(tool, PUBLIC_NAMES[tool])
        self._call = call
        self._catalog = catalog
        self._operations = operations

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        arguments = request.arguments
        options = ModelCallOptions(
            cancel=getattr(context, "cancel_event", None),
            telemetry=_span(context),
        )
        try:
            result = self._call(
                arguments.get("model"),
                arguments.get("context"),
                catalog=self._catalog,
                operations=self._operations,
                options=options,
            )
        except ModelCallError as error:
            # Pi: the tool throws, the Harness stores an error result with
            # the message, and the script's call rejects with it.
            context.report_diagnostic(
                severity="error", message=str(error), code="tool_error"
            )
            return ToolExecutionResult(
                request.tool_request_id,
                "",
                is_error=True,
                provider_correlation_id=request.provider_correlation_id,
            )
        return result.tool_result(
            request.tool_request_id, request.provider_correlation_id
        )


def _span(context: Any) -> Any:
    """The child's own phase span (Pi ``context.telemetry``): the telemetry
    context of the invocation running the hidden tool, or ``None``."""

    api = getattr(context, "api", None)
    runtime = getattr(api, "runtime", None)
    invocation = getattr(runtime, "_invocation", None)
    return getattr(invocation, "telemetry", None)


def model_registrations(
    catalog: ModelCatalogPort, operations: ModelOperationsPort
) -> tuple[ToolRegistration, ToolRegistration]:
    """The two hidden tools' registrations: Pi's identities, a revision
    digest of each declaration, the default ``unsafe`` replay policy."""
    from .tool_execution import ToolRegistration

    registrations = []
    for tool, call in (
        (CLASSIFY_TOOL, classify_call),
        (GENERATE_IMAGES_TOOL, generate_images_call),
    ):
        port = ModelCallTool(tool, call, catalog, operations)
        registrations.append(
            ToolRegistration(port, IMPLEMENTATIONS[tool], _revision(port.definition))
        )
    return registrations[0], registrations[1]


def model_tools(
    catalog: ModelCatalogPort, operations: ModelOperationsPort
) -> tuple[DurableTool, ...]:
    """The two hidden registry tools, callable only by tools (Pi
    ``callers: ["tools"]``)."""
    from .tool_resolution import executable_tool

    return tuple(
        executable_tool(registration, callers=("tools",))
        for registration in model_registrations(catalog, operations)
    )


__all__ = [
    "ANY_OUTPUT",
    "CLASSIFY_TOOL",
    "GENERATE_IMAGES_TOOL",
    "IMPLEMENTATIONS",
    "MAX_CONCURRENT_MODEL_CALLS",
    "MODEL_CALLS",
    "MODEL_CALL_PARAMETERS",
    "PUBLIC_NAMES",
    "ModelCallTool",
    "as_tool_call",
    "count_images",
    "model_identity",
    "model_registrations",
    "model_tools",
]
