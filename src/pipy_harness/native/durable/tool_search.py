"""The durable ``tool_search`` tool and ``tool-search`` extension (DE34b).

Pi durable ``src/tool-search/tool-search.ts`` (1.12.0 bridge, B17), a
copy of the coding agent's tool: the model searches the deferred tools it is
not offered yet (``api.agent().deferred``, the agent the call's tool phase
resolved) with the DE34a ranker, and the matches are loaded with the
result's ``add_tools`` control, so the round's settlement appends them to
the conversation's ``modelTools`` (``add``) and the next request appends
their declarations. The tool is model-only (``callers=("model",)``) and
replay-safe: a rerun after a restart searches the same phase agent again,
and loading a name twice changes nothing.

Pi throws for an empty query or a limit that is not a positive integer; its
Harness stores an error result without output and with a ``tool_error``
diagnostic and ends the tool task ``failed``. Native returns that result
and reports the diagnostic (as DE33b's edit does, decision 14), so the task
ends ``completed``; DE34e declares the difference.

Nothing installs the extension by default: a host that wants the model to
find deferred tools installs :func:`tool_search_extension` (DE34d does that
for the durable host). See ``docs/specs/2026-12-08-durable-de34-slices.md``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.codemode.declarations import resolve_schema_ref
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

from .registry import Extension
from .search import SearchDocument, js_trim, rank_documents

if TYPE_CHECKING:
    from .generation_agent import DurableTool
    from .tool_conversations import DurableToolApi
    from .tool_execution import ToolRegistration

TOOL_SEARCH_TOOL_NAME = "tool_search"
TOOL_SEARCH_EXTENSION = "tool-search"
DEFAULT_TOOL_SEARCH_LIMIT = 8

# Fixed, so it does not change while deferred tools are registered, for
# example as MCP servers connect.
TOOL_SEARCH_DESCRIPTION = (
    "# Tool discovery\n\n"
    "Searches over deferred tool metadata with BM25 and exposes matching tools "
    "for the next model call.\n\n"
    "Some of the tools, such as tools of MCP servers, may not have been provided "
    "to you upfront, and you should use this tool (`tool_search`) to search for "
    "the required tools. For MCP tool discovery, always use `tool_search`."
)
# Pi's ``obj({...}, {open: true})``: no ``additionalProperties``.
TOOL_SEARCH_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Search query for deferred tools."},
        "limit": {
            "type": "number",
            "description": "Maximum number of tools to return. Defaults to "
            f"{DEFAULT_TOOL_SEARCH_LIMIT}.",
        },
    },
    "required": ["query"],
}
# ``number`` is outside pipy's strict schema subset: Pi's schema is held as
# a foreign one (``tools/foreign_schema.py`` checks the arguments).
TOOL_SEARCH_TOOL = ToolDefinition(
    TOOL_SEARCH_TOOL_NAME,
    TOOL_SEARCH_DESCRIPTION,
    dict(TOOL_SEARCH_SCHEMA),
    schema_mode="foreign",
)
# The tool's implementation identity in a recovery catalog (DE24e1); the
# revision is a digest of its model declaration (decision 5).
IMPLEMENTATION = "pi.tool-search.tool_search"
_DECLARATION = tool_declaration(TOOL_SEARCH_TOOL)
REVISION = hashlib.sha256(
    json.dumps(
        [_DECLARATION.name, _DECLARATION.description, _DECLARATION.parameters_json],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
).hexdigest()

EMPTY_QUERY = "query must not be empty"
INVALID_LIMIT = "limit must be a positive integer"
NO_MATCH = "No matching tools found."
_LINE_BREAK = re.compile(r"\r?\n")


def _schema_text(
    schema: object, root: object, parts: list[str], seen: set[int]
) -> None:
    """Schema descriptions and property names, recursively, following local
    ``$ref``s into ``root`` (Pi ``schemaText``). ``seen`` holds the
    subschemas already reached through a reference, so recursive and shared
    definitions are read once; a definition nothing refers to is not read."""

    if type(schema) is not dict:
        return
    ref = schema.get("$ref")
    if type(ref) is str:
        target = resolve_schema_ref(ref, root)
        if type(target) is dict and id(target) not in seen:
            seen.add(id(target))
            _schema_text(target, root, parts, seen)
    description = schema.get("description")
    if type(description) is str:
        parts.append(description)
    properties = schema.get("properties")
    if type(properties) is dict:
        for name, value in properties.items():
            parts.append(name)
            _schema_text(value, root, parts, seen)
    _schema_text(schema.get("items"), root, parts, seen)
    for key in ("anyOf", "oneOf", "allOf"):
        variants = schema.get(key)
        if type(variants) is list:
            for variant in variants:
                _schema_text(variant, root, parts, seen)


def search_text(definition: ToolDefinition) -> str:
    """A tool's search text: its description and its parameters' names and
    descriptions, following local ``$ref``s; the ranker reads the name (Pi
    ``toolSearchText``)."""

    parts = [definition.description]
    schema = definition.input_schema
    _schema_text(schema, schema, parts, {id(schema)})
    return " ".join(part for part in parts if js_trim(part) != "")


def _limit(arguments: Mapping[str, Any]) -> int | None:
    """The limit, or ``None`` when it is not a positive integer (Pi
    ``Number.isInteger(max) && max > 0``; JSON ``2.0`` is the integer 2)."""

    value = arguments.get("limit")
    if value is None:
        return DEFAULT_TOOL_SEARCH_LIMIT
    if type(value) is float and value.is_integer():
        value = int(value)
    if type(value) is not int or value <= 0:
        return None
    return value


def loaded_text(loaded: list[str], candidates: tuple[DurableTool, ...]) -> str:
    """The result text: the loaded tools with the first line of their
    descriptions, or that nothing matched."""

    if not loaded:
        return NO_MATCH
    lines = []
    for name in loaded:
        description = next(
            (t.definition.description for t in candidates if t.name == name), ""
        )
        lines.append(f"- {name}: {_LINE_BREAK.split(js_trim(description))[0]}")
    plural = "" if len(loaded) == 1 else "s"
    return (
        f"Loaded {len(loaded)} tool{plural}. They are available from your next "
        "call:\n" + "\n".join(lines)
    )


def _error(message: str, request: Any, context: Any) -> ToolExecutionResult:
    """Pi's thrown error as its Harness stores it: an error result without
    output and with a ``tool_error`` diagnostic."""

    context.report_diagnostic(severity="error", message=message, code="tool_error")
    return ToolExecutionResult(
        request.tool_request_id,
        "",
        is_error=True,
        provider_correlation_id=request.provider_correlation_id,
    )


class ToolSearchTool:
    """Pi ``createToolSearchTool`` as a native tool port."""

    definition = TOOL_SEARCH_TOOL

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        api: DurableToolApi | None = getattr(context, "api", None)
        if api is None:
            raise RuntimeError("The tool_search tool runs only as a durable tool")
        arguments = request.arguments
        query = arguments.get("query")
        if type(query) is not str or js_trim(query) == "":
            return _error(EMPTY_QUERY, request, context)
        limit = _limit(arguments)
        if limit is None:
            return _error(INVALID_LIMIT, request, context)
        candidates = api.agent().deferred
        documents = [
            SearchDocument(tool.name, search_text(tool.definition))
            for tool in candidates
        ]
        loaded = rank_documents(query, documents, limit)
        return ToolExecutionResult(
            request.tool_request_id,
            loaded_text(loaded, candidates),
            provider_correlation_id=request.provider_correlation_id,
            details={"loaded": loaded},
            add_tools=tuple(loaded),
        )


def tool_search_registration() -> ToolRegistration:
    """The tool's replay-safe registration."""
    from .tool_execution import ToolRegistration

    return ToolRegistration(ToolSearchTool(), IMPLEMENTATION, REVISION, "safe")


def tool_search_tool() -> DurableTool:
    """The model-only registry tool that runs its own registration."""
    from .tool_resolution import executable_tool

    return executable_tool(tool_search_registration(), callers=("model",))


def tool_search_extension() -> Extension[DurableTool]:
    """The ``tool-search`` extension: install it and select it where the
    model should find deferred tools (the request's seed must authorize the
    tool and the tools it loads)."""
    return Extension(TOOL_SEARCH_EXTENSION, tools=(tool_search_tool(),))


__all__ = [
    "DEFAULT_TOOL_SEARCH_LIMIT",
    "EMPTY_QUERY",
    "IMPLEMENTATION",
    "INVALID_LIMIT",
    "NO_MATCH",
    "REVISION",
    "TOOL_SEARCH_DESCRIPTION",
    "TOOL_SEARCH_EXTENSION",
    "TOOL_SEARCH_SCHEMA",
    "TOOL_SEARCH_TOOL",
    "TOOL_SEARCH_TOOL_NAME",
    "ToolSearchTool",
    "loaded_text",
    "search_text",
    "tool_search_extension",
    "tool_search_registration",
    "tool_search_tool",
]
