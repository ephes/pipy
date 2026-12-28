"""Durable codemode discovery values (DE34c, Pi durable 1.5.0
``codemode/describe.ts`` and the discovery part of ``codemode/codemode.ts``).

What a durable codemode call knows about the tools its script may call,
as values: the ``codemode`` prompt section (the callable tools as
declarations, grouped by namespace, within a token budget), the start
record a call stores once before its script runs (the callable tools with
their samples, and their namespaces), and :func:`discover`, which answers
the script's ``search_tools``/``describe_tool``/``describe_namespace``
from that record alone. A rerun after a restart therefore answers what the
first run would have answered, whatever the registry holds by then.

The module gives values only; DE35's codemode tool stores the record in its
run document. The ordinary loop's ``coding/codemode_discovery.py`` is not
used: the durable record keys tools by Pi's identifier, not by the ordinary
prelude's collision keys.

Pipy's codemode runs Python, so the values are Pi's in Python spelling: the
declarations of ``codemode/declarations.py``, Python identifiers (a keyword
gets a trailing ``_``), the helper names ``search_tools``,
``describe_tool`` and ``describe_namespace`` with keyword arguments, and
``tools.<name>(args)`` without ``await`` in the section. The record keeps
Pi's field names (``jsName``). See
``docs/specs/2026-12-08-durable-de34-slices.md`` (decisions 6, 11-14).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pipy_harness.native.codemode.declarations import (
    render_tool_sample,
    to_codemode_identifier,
)

from .search import SearchDocument, rank_documents

if TYPE_CHECKING:
    from .generation_agent import DurableTool

__all__ = [
    "CODEMODE_INTERNAL_PREFIX",
    "DEFAULT_CODEMODE_INLINE_BUDGET",
    "DEFAULT_SEARCH_LIMIT",
    "CodemodeNamespace",
    "DiscoveryError",
    "all_tools",
    "codemode_section",
    "declaration_of",
    "discover",
    "discovery_record",
    "namespace_of",
    "sample_of",
    "script_tools",
    "section_tools",
]

# Names of code mode's own internal tools (Pi ``pi.codemode.``, which a
# pipy tool name cannot hold): scripts reach them only through a global,
# never through ``tools``, ``ALL_TOOLS`` or search (DE38 adds them).
CODEMODE_INTERNAL_PREFIX = "pi_codemode__"
# Default token budget of the tool declarations in the section, as in the
# coding agent.
DEFAULT_CODEMODE_INLINE_BUDGET = 3000
# ``search_tools`` without a limit.
DEFAULT_SEARCH_LIMIT = 8
_CHARS_PER_TOKEN = 4
_TEXT_OUTPUT_SCHEMA: Mapping[str, Any] = {"type": "string"}
_SECTION_INTRO = "Tools scripts can call (`tools.<name>(args)`):"
_UNLISTED = "Some tools are not listed: find them with `search_tools()`."

Json = Any


class DiscoveryError(ValueError):
    """A discovery call Pi answers with a thrown error; the message is the
    error's (a failed global for the script)."""


@dataclass(frozen=True, slots=True)
class CodemodeNamespace:
    """A group of tools named by a common prefix, such as an MCP server's
    ``mcp__github__`` (Pi ``CodemodeNamespace``)."""

    name: str
    prefix: str
    description: str | None = None
    instructions: str | None = None


def namespace_of(
    name: str, namespaces: Sequence[CodemodeNamespace]
) -> CodemodeNamespace | None:
    """The namespace with the longest prefix ``name`` starts with; the first
    of two equally long ones."""

    found: CodemodeNamespace | None = None
    for namespace in namespaces:
        if name.startswith(namespace.prefix) and (
            found is None or len(namespace.prefix) > len(found.prefix)
        ):
            found = namespace
    return found


def declaration_of(tool: DurableTool) -> dict[str, Any]:
    """What a script sees of a tool (Pi ``declarationOf``): a tool without
    an output schema resolves to its text."""

    definition = tool.definition
    return {
        "name": definition.name,
        "description": definition.description,
        "inputSchema": definition.input_schema,
        "outputSchema": (
            _TEXT_OUTPUT_SCHEMA
            if definition.output_schema is None
            else definition.output_schema
        ),
    }


def sample_of(tool: DurableTool) -> str:
    """The tool's description and declaration (Pi ``sampleOf``)."""

    declared = declaration_of(tool)
    return render_tool_sample(
        declared["name"],
        declared["description"],
        declared["inputSchema"],
        declared["outputSchema"],
    )


def section_tools(callable_tools: Sequence[DurableTool]) -> tuple[DurableTool, ...]:
    """The tools the section lists: the callable ones without code mode's
    internal tools and without deferred tools, which scripts find with
    ``search_tools`` (Pi ``createCodemodeExtension``)."""

    return tuple(
        tool
        for tool in callable_tools
        if not tool.name.startswith(CODEMODE_INTERNAL_PREFIX) and not tool.deferred
    )


# -- the section ------------------------------------------------------------


def _units(text: str) -> int:
    """JavaScript's ``length``: UTF-16 code units."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


# ICU root collation of ASCII, as Node's ``localeCompare`` orders namespace
# names: white space, then punctuation and symbols in this order, then
# digits, then letters without case; lower case before upper case when
# nothing else differs. Other characters follow by code point.
_ASCII_PRIMARY = "\t\n\v\f\r _-,;:!?.'\"()[]{}@*/\\&#%`^+<=>|~$0123456789"


def _primary(char: str) -> int:
    index = _ASCII_PRIMARY.find(char)
    if index >= 0:
        return index
    if "a" <= char.lower() <= "z" and char.isascii():
        return len(_ASCII_PRIMARY) + ord(char.lower()) - ord("a")
    return len(_ASCII_PRIMARY) + 26 + ord(char)


def _locale_key(name: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
    return (
        tuple(_primary(char) for char in name),
        tuple(int(char.isupper()) for char in name),
    )


@dataclass(slots=True)
class _Group:
    namespace: CodemodeNamespace | None
    entries: list[tuple[str, str, int]]


def _select(groups: Sequence[_Group], budget: float) -> set[str]:
    """Pi ``selectCatalog``: in each round every group places its cheapest
    remaining tool; a group whose next tool does not fit drops out."""

    queues = [sorted(group.entries, key=lambda entry: entry[2]) for group in groups]
    shown: set[str] = set()
    remaining = budget
    active = [queue for queue in queues if queue]
    while active:
        still: list[list[tuple[str, str, int]]] = []
        for queue in active:
            name, _section, cost = queue[0]
            if cost > remaining:
                continue
            remaining -= cost
            shown.add(name)
            queue.pop(0)
            if queue:
                still.append(queue)
        active = still
    return shown


def _tool_section(tool: DurableTool) -> str:
    identifier = to_codemode_identifier(tool.name)
    heading = (
        f"### `{identifier}`"
        if identifier == tool.name
        else f"### `{identifier}` (`{tool.name}`)"
    )
    return f"{heading}\n{sample_of(tool).strip()}"


def codemode_section(
    tools: Sequence[DurableTool],
    namespaces: Sequence[CodemodeNamespace],
    budget: float = DEFAULT_CODEMODE_INLINE_BUDGET,
) -> str | None:
    """The ``codemode`` prompt section (Pi ``codemodeSection``): ``tools``
    grouped by namespace, tools without one first, then namespaces by name,
    with their declarations as far as ``budget`` (estimated tokens) allows.
    ``None`` without tools."""

    if not tools:
        return None
    groups: dict[str, _Group] = {"": _Group(None, [])}
    for tool in tools:
        namespace = namespace_of(tool.name, namespaces)
        key = "" if namespace is None else f"ns:{namespace.name}"
        group = groups.setdefault(key, _Group(namespace, []))
        section = _tool_section(tool)
        cost = math.ceil(_units(section) / _CHARS_PER_TOKEN)
        group.entries.append((tool.name, section, cost))
    ordered = sorted(
        groups.values(),
        key=lambda group: (
            (0, ((), ()))
            if group.namespace is None
            else (1, _locale_key(group.namespace.name))
        ),
    )
    shown = _select(ordered, budget)
    parts = [_SECTION_INTRO]
    for group in ordered:
        if not group.entries:
            continue
        visible = [entry for entry in group.entries if entry[0] in shown]
        if group.namespace is not None:
            listing = (
                ""
                if len(visible) == len(group.entries)
                else " (tools not listed)"
                if not visible
                else " (some tools not listed)"
            )
            description = (group.namespace.description or "").strip()
            parts.append(
                f"## {group.namespace.name}{listing}"
                + (f"\n{description}" if description else "")
            )
        elif len(visible) < len(group.entries):
            parts.append(_UNLISTED)
        parts.extend(section for _name, section, _cost in visible)
    return "\n\n".join(parts)


# -- the start record and discover() ------------------------------------------


def discovery_record(
    callable_tools: Sequence[DurableTool], namespaces: Sequence[CodemodeNamespace]
) -> dict[str, Json]:
    """The discovery part of a codemode call's start (Pi ``Start.tools`` and
    ``Start.namespaces``), from ``agent.callable``: every callable tool,
    deferred ones included, with its identifier and sample, ``structured``
    when it declares an output schema and ``hidden`` for code mode's
    internal tools; and the namespaces of the tools that are not hidden.

    A canonical-codec value: build it once and store it; answers come from
    it alone (decision 6)."""

    tools: list[dict[str, Json]] = []
    for tool in callable_tools:
        entry: dict[str, Json] = {
            "name": tool.name,
            "jsName": to_codemode_identifier(tool.name),
            "description": sample_of(tool),
        }
        if tool.definition.output_schema is not None:
            entry["structured"] = True
        if tool.name.startswith(CODEMODE_INTERNAL_PREFIX):
            entry["hidden"] = True
        tools.append(entry)
    found: dict[str, dict[str, Json]] = {}
    for tool in callable_tools:
        if tool.name.startswith(CODEMODE_INTERNAL_PREFIX):
            continue
        namespace = namespace_of(tool.name, namespaces)
        if namespace is None:
            continue
        group = found.get(namespace.name)
        if group is None:
            group = {"name": namespace.name}
            if namespace.description is not None:
                group["description"] = namespace.description
            if namespace.instructions is not None:
                group["instructions"] = namespace.instructions
            group["tools"] = []
            found[namespace.name] = group
        group["tools"].append(tool.name)
    return {"tools": tools, "namespaces": list(found.values())}


def script_tools(record: Mapping[str, Json]) -> list[Json]:
    """The record's tools a script calls: every one that is not hidden."""

    return [tool for tool in record["tools"] if tool.get("hidden") is not True]


def all_tools(record: Mapping[str, Json]) -> list[dict[str, str]]:
    """``ALL_TOOLS``: ``{name: identifier, description}`` for the tools a
    script calls; the first tool of an identifier two names share."""

    seen: set[str] = set()
    listed: list[dict[str, str]] = []
    for tool in script_tools(record):
        if tool["jsName"] in seen:
            continue
        seen.add(tool["jsName"])
        listed.append({"name": tool["jsName"], "description": tool["description"]})
    return listed


def _names(namespace: Mapping[str, Json], query: str) -> bool:
    return namespace["name"] == query or to_codemode_identifier(
        namespace["name"]
    ) == to_codemode_identifier(query)


def _limit(value: object) -> int:
    if value is None:
        return DEFAULT_SEARCH_LIMIT
    # Pi ``Number.isInteger``: an integral float such as 8.0 is a limit.
    if type(value) is float and math.isfinite(value) and value.is_integer():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise DiscoveryError("search_tools() limit must be a positive integer")
    return value


def _describe_tool(record: Mapping[str, Json], args: Mapping[str, Json]) -> Json:
    name = args.get("name")
    if not isinstance(name, str):
        raise DiscoveryError("describe_tool() expects a tool name")
    return next(
        (
            tool["description"]
            for tool in script_tools(record)
            if tool["name"] == name or tool["jsName"] == name
        ),
        None,
    )


def _describe_namespace(record: Mapping[str, Json], args: Mapping[str, Json]) -> Json:
    name = args.get("name")
    if not isinstance(name, str):
        raise DiscoveryError("describe_namespace() expects a namespace name")
    namespace = next((n for n in record["namespaces"] if _names(n, name)), None)
    if namespace is None:
        return None
    described: dict[str, Json] = {"name": namespace["name"]}
    for field in ("description", "instructions"):
        if field in namespace:
            described[field] = namespace[field]
    described["tools"] = [to_codemode_identifier(t) for t in namespace["tools"]]
    return described


def _search_tools(record: Mapping[str, Json], args: Mapping[str, Json]) -> Json:
    query = args.get("query")
    if not isinstance(query, str):
        raise DiscoveryError("search_tools() expects a query string")
    limit = _limit(args.get("limit"))
    wanted = args.get("namespace")
    if wanted is not None and not isinstance(wanted, str):
        raise DiscoveryError("search_tools() namespace must be a string")
    tools = script_tools(record)
    namespaces: list[Mapping[str, Json]] = record["namespaces"]
    documents: list[SearchDocument] = []
    for tool in tools:
        own = next((n for n in namespaces if tool["name"] in n["tools"]), None)
        if wanted and (own is None or not _names(own, wanted)):
            continue
        # Within one namespace its text is left out: every candidate shares
        # it, so its words would match every tool (Pi ``searchCatalog``).
        text = (
            ""
            if own is None or wanted
            else " ".join(
                [own["name"], own.get("description", ""), own.get("instructions", "")]
            )
        )
        # The text is the sample: the description and the declaration, with
        # the parameters' names and descriptions.
        documents.append(SearchDocument(tool["name"], tool["description"], text))
    # The first tool of a name, as Pi's ``find``.
    by_name = {tool["name"]: tool for tool in reversed(tools)}
    return [
        {"name": by_name[name]["jsName"], "description": by_name[name]["description"]}
        for name in rank_documents(query, documents, limit)
    ]


_HELPERS = {
    "search_tools": _search_tools,
    "describe_tool": _describe_tool,
    "describe_namespace": _describe_namespace,
}


def discover(
    record: Mapping[str, Json], helper: str, arguments: Mapping[str, Json]
) -> Json:
    """Answer one discovery call from ``record`` (Pi ``discover``):
    ``search_tools(query, limit=8, namespace=None)``,
    ``describe_tool(name)`` or ``describe_namespace(name)``. ``None`` is
    the script's ``None``; what Pi throws raises :class:`DiscoveryError`."""

    answer = _HELPERS.get(helper)
    if answer is None:
        raise DiscoveryError(f"Unknown global {helper}")
    return answer(record, arguments if isinstance(arguments, Mapping) else {})
