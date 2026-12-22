"""MCP and extension tools as durable registry tools (DE24e2).

Adapted from Pi durable 1.5.0 (pin ``f9a26365``): ``harness/types.ts``
(``ToolRegistration.callers``, ``deferred``) and ``harness-callers``. Pi has
no separate MCP or extension tool type: an extension installs ordinary
executable registrations, and MCP tools behind code mode are
``callers: ["tools"]``. Native MCP and extension tools are ``ToolPort``\\ s;
these functions map their exposure onto a registry tool's ``callers`` and
``deferred`` and give each a trusted implementation and revision identity,
which ``execute`` recovery compares (DE24e1).

Exposure mapping (a tool that cannot be called maps to no registry tool):

========================  =====================================
exposure                  registry tool
========================  =====================================
``direct``                callers model and tools
``model-only``            ``callers=("model",)`` (extensions)
``codemode``              ``callers=("tools",)``
``deferred``              ``deferred=True`` (model after loading)
``hidden``                none (``None``)
========================  =====================================

Both default to ``replay="unsafe"``: annotations such as
``idempotentHint`` are hints, never a replay contract (DE08). The revision
is a digest of the declaration the host sees (description, input and
output schema), so a server or extension that changes a tool's declaration
changes its revision and an interrupted call ends ``interrupted`` instead
of replaying against the new declaration.

This module is a host-side constructor: the tool task reaches these tools
only through ``DurableTool.registration``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pipy_harness.native.tools.base import (
    ToolDefinition,
    materialize_tool_input_schema,
)

from .codec import OwnedJson
from .tool_execution import ToolRegistration, _RegistryPort
from .tool_output_values import OutputLimits
from .tool_resolution import executable_tool

if TYPE_CHECKING:
    from pipy_harness.native.extension_types import RegisteredTool
    from pipy_harness.native.mcp.tools import McpToolPort
    from pipy_harness.native.tools.base import ToolPort

    from .generation_agent import DurableTool
    from .registry import Caller

_MCP_EXPOSURES = ("direct", "codemode", "deferred", "hidden")


def declaration_revision(definition: ToolDefinition) -> str:
    """A digest of the declaration a host sees: description, input schema
    and output schema (not the name, which the implementation carries)."""
    body = json.dumps(
        {
            "description": definition.description,
            "input": definition.input_schema,
            "output": definition.output_schema,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_refuse,
    )
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


_BOUNDS = frozenset(("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"))
_LITERALS = frozenset(("enum", "const", "default", "examples"))
# Their keys are names the tool chose, not keywords.
_NAMED = frozenset(
    (
        "properties",
        "patternProperties",
        "$defs",
        "definitions",
        "dependentSchemas",
        "dependencies",
    )
)


def exact_bounds(schema: Any) -> Any:
    """``schema`` with integer bounds the store refuses (an ``int64``'s
    ``maximum`` 9223372036854775807) moved to the nearest 64-bit float
    value, so the tool is not lost for them; the server still checks its
    own. Any other such number (an ``enum`` value) would change meaning and
    stays."""
    if isinstance(schema, Mapping):
        return {
            key: _exact(value)
            if key in _BOUNDS and type(value) is int
            else value
            if key in _LITERALS
            else {name: exact_bounds(item) for name, item in value.items()}
            if key in _NAMED and isinstance(value, Mapping)
            else exact_bounds(value)
            for key, value in schema.items()
        }
    if isinstance(schema, list | tuple):
        return [exact_bounds(item) for item in schema]
    return schema


def _exact(value: int) -> int:
    try:
        return int(float(value))
    except OverflowError:
        return value


def storable(definition: ToolDefinition) -> bool:
    """Whether the store takes the declaration's schemas exactly. No request
    can offer a tool it does not."""
    try:
        for schema in (definition.input_schema, definition.output_schema):
            if schema is not None:
                OwnedJson(materialize_tool_input_schema(schema))
    except (TypeError, ValueError, RecursionError):
        return False
    return True


def _refuse(value: object) -> Any:
    raise ValueError("A tool declaration is not JSON")


def _reach(exposure: str) -> tuple[tuple[Caller, ...] | None, bool] | None:
    if exposure == "direct":
        return None, False
    if exposure == "model-only":
        return ("model",), False
    if exposure == "codemode":
        return ("tools",), False
    if exposure == "deferred":
        return None, True
    if exposure == "hidden":
        return None
    raise ValueError(f"Unknown tool exposure: {exposure!r}")


def _registry_tool(
    port: ToolPort,
    exposure: str,
    implementation: str,
    revision: str | None,
    replay: str,
    output_limits: OutputLimits | None,
    reaching: bool = False,
) -> DurableTool | None:
    if replay not in ("safe", "unsafe"):
        raise ValueError("replay is 'safe' or 'unsafe'")
    reach = _reach(exposure)
    if reach is None:
        return None
    callers, deferred = reach
    source = port.definition
    definition = replace(
        source,
        input_schema=exact_bounds(source.input_schema),
        output_schema=exact_bounds(source.output_schema),
    )
    declared = replace(definition, exposure="direct")
    if reaching:
        # The ordinary routes present the loadout at the binding (DE44zb,
        # :func:`presented_tool`), so the declaration keeps neither.
        declared = replace(declared, reaches_tools=None, prepare_loadout=None)
    shown = _RegistryPort(port, declared, definition)
    registration = ToolRegistration(
        shown,
        implementation,
        declaration_revision(source) if revision is None else revision,
        replay,
        output_limits,
    )
    return executable_tool(registration, callers=callers, deferred=deferred)


def mcp_tool(
    port: McpToolPort,
    exposure: str | None = None,
    *,
    revision: str | None = None,
    replay: str = "unsafe",
    output_limits: OutputLimits | None = None,
) -> DurableTool | None:
    """The registry tool of one MCP tool port (implementation
    ``mcp.<server>.<tool>``).

    ``exposure`` is the tool's MCP exposure (``get_mcp_tool_exposure``);
    without it the exposure the port was published with is used
    (``mcp_exposure``, DE38c1), so ``codemode`` stays apart from
    ``deferred``; a port without one falls back to its declared exposure,
    which maps both to ``deferred``. A ``hidden`` tool cannot be called and
    gives ``None``.
    """
    if exposure is None:
        exposure = getattr(port, "mcp_exposure", None) or port.definition.exposure
    if exposure not in _MCP_EXPOSURES:
        raise ValueError(f"Unknown MCP exposure: {exposure!r}")
    return _registry_tool(
        port,
        exposure,
        f"mcp.{port.server}.{port.tool}",
        revision,
        replay,
        output_limits,
    )


def mcp_resource_tool(
    port: ToolPort,
    exposure: str | None = None,
    *,
    revision: str | None = None,
    replay: str = "unsafe",
    output_limits: OutputLimits | None = None,
) -> DurableTool | None:
    """The registry tool of one MCP resource tool (``list_mcp_resources``,
    ``list_mcp_resource_templates``, ``read_mcp_resource``; implementation
    ``mcp-resources.<tool>``, apart from every ``mcp.<server>.<tool>``),
    with the MCP exposure the manager built it with (``mcp_exposure``, the
    widest of the servers it reaches) unless ``exposure`` is given, DE44y.
    A ``hidden`` one gives ``None``."""
    if exposure is None:
        exposure = getattr(port, "mcp_exposure", None) or port.definition.exposure
    if exposure not in _MCP_EXPOSURES:
        raise ValueError(f"Unknown MCP exposure: {exposure!r}")
    return _registry_tool(
        port,
        exposure,
        f"mcp-resources.{port.definition.name}",
        revision,
        replay,
        output_limits,
    )


def presented_registration(
    registration: ToolRegistration, description: str, presentable: bool = False
) -> ToolRegistration:
    """``registration`` declared with the ``description`` the ordinary
    loadout gives it (DE44zb, Pi ``prepareLoadout``): the same
    implementation, revision and port, its own declaration still what
    ``ctx.tools`` lists. The declaration leaves out ``prepare_loadout``
    (an SDK caller's presenter is presented at the binding, DE44zj).
    ``presentable``: a request may declare it with another description
    (presented per round, DE44zj)."""
    port = registration.port
    base = port.definition
    if type(port) is _RegistryPort:
        inner, source = port.port, port.source_definition
        presentable = presentable or port.presentable
        if source is not None:
            # Presented again (code mode's merge, DE44zj): from the tool's
            # own description and schema mode, so a short description is
            # declared strict again after an oversized one.
            base = replace(
                base, description=source.description, schema_mode=source.schema_mode
            )
    else:
        inner, source = port, port.definition
    # The ordinary declared copy: over the strict 4 KiB cap a foreign
    # schema (``tool_capabilities._redescribed``).
    from pipy_harness.native.tool_capabilities import _redescribed

    declared = replace(_redescribed(base, description), prepare_loadout=None)
    shown = _RegistryPort(inner, declared, source, presentable)
    return replace(registration, port=shown)


def presented_tool(
    tool: DurableTool, description: str, *, presentable: bool = False
) -> DurableTool:
    """The registry ``tool`` with :func:`presented_registration`."""
    return executable_tool(
        presented_registration(tool.registration, description, presentable),
        callers=tool.callers,
        deferred=tool.deferred,
    )


def extension_tool(
    registered: RegisteredTool,
    port: ToolPort,
    *,
    revision: str | None = None,
    replay: str = "unsafe",
    output_limits: OutputLimits | None = None,
    reaching: bool = False,
) -> DurableTool | None:
    """The registry tool of one tool an extension registered (the
    extension loader's ``RegisteredTool``) and the port the host built for
    it (implementation ``extension.<extension>.<tool>``). A ``hidden``
    tool is withdrawn and gives ``None``.

    ``reaching`` (the ordinary routes, DE44y): a tool that declares
    ``reaches_tools`` runs. Its calls of other tools are the keyed nested
    calls every running tool makes (``ToolContext.nested_tools``, DE24b);
    the reach itself is the ordinary session's wait for servers still
    connecting, which a durable host does not have (it binds the servers
    that connected at its open), so the registry declaration leaves it
    out. So does it leave out ``prepare_loadout`` (DE44zb): the ordinary
    routes apply the ordinary loadout when they bind the catalog
    (:func:`presented_tool`). Without it, as on the explicit hosts, such a
    tool is bound but not supported (its calls are blocked
    ``incompatible``)."""
    tool = registered.tool
    if port.definition.name != tool.name:
        raise ValueError(
            f"The port of extension tool {tool.name} declares another tool"
        )
    return _registry_tool(
        port,
        tool.exposure,
        f"extension.{registered.extension}.{tool.name}",
        revision,
        replay,
        output_limits,
        reaching,
    )
