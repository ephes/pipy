"""What scripts and the model learn about the tools scripts can call: the
``api()`` answers and the ``codemode`` prompt section (B35).

Adapted from Pi 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``packages/codemode/src/discovery.ts`` and ``declarations.ts``
(``describeToolOutput``), MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

The section lists namespaces and tool names, one line each, and says what the
tools the model is offered return to a script. A script asks ``api(...)`` for
the rest: a namespace, tools by name, or a search. The answers are compact
Python-like declarations, one line per type, with ``/* ... */`` notes on
parameters: the first sentence of a description in lists, the whole text when a
tool is asked for by name. A namespace too large to show whole is an index of
its tool names.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pipy_harness.native.codemode.declarations import (
    render_tool_output_type,
    render_tool_sample,
    resolve_schema_ref,
    to_codemode_identifier,
)

from .codemode_discovery import (
    CODEMODE_INTERNAL_PREFIX,
    CodemodeNamespace,
    _locale_key,
    namespace_of,
)
from .search import SearchDocument, rank_documents
from .tool_search import search_text

if TYPE_CHECKING:
    from .generation_agent import DurableTool

# Pi ``DEFAULT_CODEMODE_INLINE_BUDGET``: names only, no declarations.
DEFAULT_INLINE_BUDGET = 0
_CHARS_PER_TOKEN = 4
# Characters of the namespace lines together; descriptions shrink to fit.
_NAMESPACE_LINES_CHARS = 4096
_TEXT: Mapping[str, Any] = {"type": "string"}


# -- the catalog --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Catalog:
    """The tools a script can call, and the namespaces they are grouped in."""

    tools: Sequence[DurableTool]
    namespaces: Sequence[CodemodeNamespace]
    # Prefixes without ``__`` whose tools may still arrive.
    pending: frozenset[str] = frozenset()

    def connecting(self, namespace: CodemodeNamespace) -> bool:
        """Whether its tools may still arrive and none is there yet."""
        prefix = namespace.prefix.removesuffix("__")
        return prefix in self.pending and not self.of(namespace)

    def of(self, namespace: CodemodeNamespace) -> list[DurableTool]:
        return [tool for tool in self.tools if self.namespace(tool) is namespace]

    def namespace(self, tool: DurableTool) -> CodemodeNamespace | None:
        return namespace_of(tool.name, self.namespaces)


def script_catalog(
    callable_tools: Sequence[DurableTool],
    namespaces: Sequence[CodemodeNamespace],
    pending: Sequence[str] = (),
) -> Catalog:
    """The catalog of an agent's callable tools, without the internal ones.
    A ``pending`` namespace that ``namespaces`` does not describe is listed
    under its own name."""
    unique = {namespace.name: namespace for namespace in reversed(namespaces)}
    prefixes = {namespace.prefix for namespace in namespaces}
    for name in pending:
        if f"{name}__" not in prefixes:
            unique.setdefault(name, CodemodeNamespace(name, f"{name}__"))
    return Catalog(
        tuple(
            tool
            for tool in callable_tools
            if not tool.name.startswith(CODEMODE_INTERNAL_PREFIX)
        ),
        tuple(sorted(unique.values(), key=lambda each: _locale_key(each.name))),
        frozenset(pending),
    )


def _output(tool: DurableTool) -> Mapping[str, Any]:
    schema = tool.definition.output_schema
    return _TEXT if schema is None else schema


# -- the section --------------------------------------------------------------


def _follow(schema: object, root: object) -> Any:
    """The subschema a chain of local ``$ref``s names in ``root``."""
    seen: set[int] = set()
    while isinstance(schema, Mapping) and id(schema) not in seen:
        ref = schema.get("$ref")
        target = resolve_schema_ref(ref, root) if type(ref) is str else None
        if target is None:
            break
        seen.add(id(schema))
        schema = target
    return schema


def _fields(schema: object, root: object, depth: int) -> str | None:
    """An object schema's field names, ``{"output", "exit_code"?}``, with the
    fields of objects ``depth`` levels deep and the value of ``const`` ones."""
    found = _follow(schema, root)
    if not isinstance(found, Mapping) or found.get("type") != "object":
        return None
    properties = found.get("properties")
    if not isinstance(properties, Mapping):
        return None
    required = found.get("required")
    names = required if isinstance(required, list) else []
    fields = []
    for name, value in properties.items():
        target = _follow(value, root)
        if isinstance(target, Mapping) and "const" in target:
            shown: str | None = _literal(target["const"])
        else:
            shown = _fields(value, root, depth - 1) if depth > 0 else None
        text = json.dumps(name, ensure_ascii=False) + ("" if name in names else "?")
        fields.append(text if shown is None else f"{text}: {shown}")
    return "{" + ", ".join(fields) + "}"


def _variant_fields(schema: object, root: object) -> str | None:
    """The fields of each variant of a union of objects."""
    found = _follow(schema, root)
    if not isinstance(found, Mapping):
        return None
    variants = found.get("anyOf", found.get("oneOf"))
    if not isinstance(variants, list) or not variants:
        return None
    shown = [_fields(variant, root, 0) for variant in variants]
    known = [each for each in shown if each is not None]
    return " | ".join(known) if len(known) == len(shown) else None


def describe_output(tool: DurableTool) -> str | None:
    """What a call of ``tool`` returns to a script, on one line, or ``None``
    for text (Pi ``describeToolOutput``)."""
    schema = _output(tool)
    whole = render_tool_output_type(schema)
    if whole == "str":
        return None
    fields = _fields(schema, schema, 1) or _variant_fields(schema, schema)
    if fields is not None:
        return f"`{fields}`"
    if "\n" not in whole:
        return f"`{whole}`"
    return f"a value; `api({json.dumps(tool.name)})` shows its type"


def offered_line(tools: Sequence[DurableTool]) -> str | None:
    """What the tools the model is offered return to scripts, when that is not
    their text (Pi ``offeredToolsLine``). Without it a model guesses."""
    shapes: dict[str, list[str]] = {}
    for tool in tools:
        shape = describe_output(tool)
        if shape is not None:
            called = f"`tools.{to_codemode_identifier(tool.name)}()`"
            shapes.setdefault(shape, []).append(called)
    if not shapes:
        return None
    entries = "; ".join(f"{', '.join(c)} return {s}" for s, c in shapes.items())
    return f"In scripts, the tools you are offered return text, except: {entries}."


@dataclass(frozen=True, slots=True)
class _Entry:
    name: str
    text: str
    cost: int


def _entry(tool: DurableTool) -> _Entry:
    identifier = to_codemode_identifier(tool.name)
    own = "" if identifier == tool.name else f" (`{tool.name}`)"
    definition = tool.definition
    sample = render_tool_sample(
        tool.name, definition.description, definition.input_schema, _output(tool)
    ).strip()
    text = f"### `{identifier}`{own}\n{sample}"
    # JavaScript's ``length``, as Pi counts: UTF-16 code units.
    units = len(text.encode("utf-16-le", "surrogatepass")) // 2
    return _Entry(tool.name, text, math.ceil(units / _CHARS_PER_TOKEN))


def _select(groups: Sequence[Sequence[_Entry]], budget: float) -> set[str]:
    """In each round every group places its cheapest remaining tool; a group
    whose next tool does not fit drops out (Pi ``selectDeclarations``)."""
    active = [sorted(group, key=lambda e: e.cost, reverse=True) for group in groups]
    shown: set[str] = set()
    while active := [queue for queue in active if queue]:
        for queue in active:
            if queue[-1].cost > budget:
                queue.clear()
                continue
            entry = queue.pop()
            budget -= entry.cost
            shown.add(entry.name)
    return shown


def _shown(entries: Sequence[_Entry], shown: set[str]) -> list[str]:
    return [f"\n{entry.text}\n" for entry in entries if entry.name in shown]


# How a namespace whose tools may still arrive is marked while none is there.
PENDING_NOTE = (
    "connecting: its tools are not listed yet; a call to one by name waits for it"
)


def _summaries(
    namespaces: Sequence[CodemodeNamespace], connecting: Collection[str]
) -> list[str]:
    """One line per namespace; the descriptions shrink evenly to the limit."""
    heads = {
        each.name: each.name + (f" ({PENDING_NOTE})" if each.name in connecting else "")
        for each in namespaces
    }
    names = sum(len(head) + 3 for head in heads.values())
    room = (_NAMESPACE_LINES_CHARS - names) // max(len(namespaces), 1) - 2
    lines = []
    for namespace in namespaces:
        text = " ".join((namespace.description or "").split())
        if len(text) > room:
            text = f"{text[: room - 1].rstrip()}…" if room > 1 else ""
        lines.append(f"- {heads[namespace.name]}" + (f": {text}" if text else ""))
    return lines


def codemode_section(
    tools: Sequence[DurableTool],
    namespaces: Sequence[CodemodeNamespace],
    budget: float = DEFAULT_INLINE_BUDGET,
    offered: Sequence[DurableTool] = (),
    inline: Collection[str] = (),
    connecting: Collection[str] = (),
) -> str | None:
    """The ``codemode`` prompt section (Pi ``codemodeSection``). ``offered``
    tools the model has already: only what they return to a script is said. Of
    the other ``tools`` those without a namespace are named, then every
    namespace is listed; declarations follow as far as ``budget`` (estimated
    tokens, none by default) allows, and always for the tools named in
    ``inline``. ``connecting`` names the namespaces to mark as such. ``None``
    without any of them."""
    catalog = script_catalog(tools, namespaces)
    plain = [_entry(t) for t in catalog.tools if catalog.namespace(t) is None]
    groups = [[_entry(t) for t in catalog.of(n)] for n in catalog.namespaces]
    free = [[e for e in g if e.name not in inline] for g in (plain, *groups)]
    shown = _select(free, budget) | set(inline)
    line = offered_line(offered)
    parts = ([] if line is None else [line]) + _shown(plain, shown)
    names = [to_codemode_identifier(e.name) for e in plain if e.name not in shown]
    if names:
        parts.append(f"Tools scripts can call: {', '.join(names)}")
    if catalog.namespaces:
        parts.append(
            "Namespaces of tools scripts can call; a namespace is not a tool, "
            'api("<namespace>") shows its tools:'
        )
    summaries = _summaries(catalog.namespaces, connecting)
    for summary, group in zip(summaries, groups, strict=True):
        parts += [summary, *_shown(group, shown)]
    return "\n".join(parts) if parts else None


# -- names --------------------------------------------------------------------


def loose_name(name: str) -> str:
    """A name as models write it: lower case, ``.`` and ``/`` as ``__``, other
    characters invalid in identifiers as ``_``, without a leading ``mcp__``.
    ``GitHub``, ``mcp__github`` and ``github`` are one name."""
    spelled = re.sub(r"[./]", "__", name.strip())
    return re.sub(r"[^A-Za-z0-9_]", "_", spelled).lower().removeprefix("mcp__")


def _forms(tool: DurableTool) -> set[str]:
    """What names the tool: its name and its identifier, which differ for a
    keyword or a leading digit (``class`` and ``class_``)."""
    return {loose_name(tool.name), loose_name(to_codemode_identifier(tool.name))}


def _find_namespaces(catalog: Catalog, name: str) -> list[CodemodeNamespace]:
    wanted = loose_name(name)
    return [each for each in catalog.namespaces if loose_name(each.name) == wanted]


# Tools a bare name may mean are listed up to this many.
_MAX_NAME_MATCHES = 5


def _find_tools(catalog: Catalog, name: str) -> list[DurableTool]:
    """The tools ``name`` names: by the full name in any spelling, else with
    the namespace in front, else those whose name ends in ``__<name>``."""
    wanted = loose_name(name)
    named = [tool for tool in catalog.tools if wanted in _forms(tool)]
    if named:
        return named
    prefixed = [
        tool
        for tool in catalog.tools
        if (own := catalog.namespace(tool)) is not None
        and wanted in {f"{loose_name(own.name)}__{form}" for form in _forms(tool)}
    ]
    if prefixed:
        return prefixed
    ending = f"__{wanted}"
    found = [t for t in catalog.tools if any(f.endswith(ending) for f in _forms(t))]
    return found[:_MAX_NAME_MATCHES]


def _search(
    catalog: Catalog,
    query: str,
    limit: int,
    within: Sequence[CodemodeNamespace] | None,
) -> list[DurableTool]:
    """The best matches (Pi ``searchCatalog``). Within one namespace its text
    is left out: its words would match every tool."""
    documents, by_name = [], {}
    for tool in catalog.tools:
        own = catalog.namespace(tool)
        if tool.name in by_name or (within is not None and own not in within):
            continue
        by_name[tool.name] = tool
        text = (
            ""
            if own is None or within is not None
            else f"{own.name} {own.description or ''} {own.instructions or ''}"
        )
        documents.append(SearchDocument(tool.name, search_text(tool.definition), text))
    return [by_name[name] for name in rank_documents(query, documents, limit)]


# -- types on one line --------------------------------------------------------

# Characters of a parameter note in a summary.
_NOTE_CHARS = 120
# Object levels of an output a summary shows before ``{…}``.
_OUTLINE_DEPTH = 2
_MAX_REF_EXPANSIONS = 32
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_PRIMITIVES = {
    "string": "str",
    "number": "float",
    "integer": "int",
    "boolean": "bool",
    "null": "None",
}


def _comment(text: str) -> str:
    """Text that cannot end the note it is put in."""
    return text.replace("*/", "*\\/")


def _literal(value: object) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return "Any"
    return {"true": "True", "false": "False", "null": "None"}.get(text, text)


def _union(types: Sequence[str]) -> str:
    unique = list(dict.fromkeys(types))
    if "Any" in unique:
        return "Any"
    return " | ".join(unique) if unique else "Never"


@dataclass(slots=True)
class _Context:
    root: object
    notes: str  # "whole", "short" or "none"
    depth_limit: float
    resolving: set[str] = field(default_factory=set)
    expansions: int = 0


@dataclass(slots=True)
class _Types:
    """The named types of one answer: an object schema with a ``title`` inside
    a tool's type is declared once, ``type <Title> = {...}``."""

    named: dict[str, tuple[object, str, str]] = field(default_factory=dict)

    def fork(self) -> _Types:
        return _Types(dict(self.named))

    def declarations(self) -> list[str]:
        return [f"type {name} = {text}" for name, (_, _, text) in self.named.items()]

    def render(self, schema: object, *, full: bool, output: bool) -> str:
        """Inputs show notes; outputs show them only when ``full``, and are an
        outline otherwise."""
        notes = "whole" if full else "none" if output else "short"
        limit = _OUTLINE_DEPTH if output and not full else math.inf
        try:
            return self._type(schema, 0, _Context(schema, notes, limit))
        except RecursionError:
            return "Any"

    def _type(self, schema: object, depth: int, context: _Context) -> str:
        if schema is False:
            return "Never"
        if not isinstance(schema, Mapping):
            return "Any"
        if type(schema.get("$ref")) is str:
            return self._reference(schema["$ref"], depth, context)
        if "const" in schema:
            return _literal(schema["const"])
        if isinstance(schema.get("enum"), list):
            return _union([_literal(value) for value in schema["enum"]])
        combined = self._combined(schema, depth, context)
        return self._plain(schema, depth, context) if combined is None else combined

    def _combined(self, schema: Any, depth: int, context: _Context) -> str | None:
        for key in ("anyOf", "oneOf"):
            if isinstance(schema.get(key), list):
                return _union([self._type(v, depth, context) for v in schema[key]])
        if isinstance(schema.get("allOf"), list):
            parts = [self._type(part, depth, context) for part in schema["allOf"]]
            known = [f"({p})" if " | " in p else p for p in parts if p != "Any"]
            return " & ".join(known) or "Any"
        kinds = schema.get("type")
        if isinstance(kinds, list):
            # Each once: a repeated entry would render the schema below again.
            once = [each for at, each in enumerate(kinds) if each not in kinds[:at]]
            return _union(
                [self._type({**schema, "type": e}, depth, context) for e in once]
            )
        return None

    def _plain(self, schema: Any, depth: int, context: _Context) -> str:
        kind = schema.get("type")
        if kind is None:
            if (
                isinstance(schema.get("properties"), Mapping)
                or "additionalProperties" in schema
            ):
                kind = "object"
            elif "items" in schema:
                kind = "array"
        if kind == "object":
            return self._object(schema, depth, context)
        if kind == "array":
            items = schema.get("items")
            inner = None if isinstance(items, list) else items
            return f"list[{self._type(inner, depth, context)}]"
        return _PRIMITIVES.get(kind, "Any") if type(kind) is str else "Any"

    def _reference(self, ref: str, depth: int, context: _Context) -> str:
        if ref in context.resolving or context.expansions >= _MAX_REF_EXPANSIONS:
            return "Any"
        target = resolve_schema_ref(ref, context.root)
        if target is None:
            return "Any"
        context.expansions += 1
        context.resolving.add(ref)
        try:
            return self._type(target, depth, context)
        finally:
            context.resolving.discard(ref)

    def _object(self, schema: Any, depth: int, context: _Context) -> str:
        properties = schema.get("properties")
        if not isinstance(properties, Mapping) or not properties:
            extra = schema.get("additionalProperties")
            if isinstance(extra, Mapping):
                return f"dict[str, {self._type(extra, depth + 1, context)}]"
            empty = isinstance(properties, Mapping) and extra is not True
            return "{}" if empty else "dict[str, Any]"
        if depth >= context.depth_limit:
            return "{…}"
        title = schema.get("title")
        # An outline cuts a type at a depth that depends on where it is used,
        # so only whole ones are named, and only for the same notes.
        nameable = (
            depth > 0
            and context.depth_limit == math.inf
            and type(title) is str
            and _IDENTIFIER.match(title) is not None
        )
        known = self.named.get(title) if nameable else None
        if known is not None and known[0] is schema and known[1] == context.notes:
            return str(title)
        required = schema.get("required")
        names = required if isinstance(required, list) else []
        members = [
            f"{json.dumps(name, ensure_ascii=False)}{'' if name in names else '?'}: "
            f"{self._type(value, depth + 1, context)}{_note(value, context)}"
            for name, value in properties.items()
        ]
        text = "{" + ", ".join(members) + "}"
        if not nameable or title in self.named:
            return text
        self.named[str(title)] = (schema, context.notes, text)
        return str(title)


def _note(schema: object, context: _Context) -> str:
    """A property's description as `` /* note */``."""
    if context.notes == "none" or not isinstance(schema, Mapping):
        return ""
    description = schema.get("description")
    if type(description) is not str:
        return ""
    text = " ".join(description.split()).removesuffix(".")
    if context.notes == "short" and len(text) > _NOTE_CHARS:
        text = f"{text[: _NOTE_CHARS - 1].rstrip()}…"
    return f" /* {_comment(text)} */" if text else ""


# -- api() --------------------------------------------------------------------

# Results of an ``api()`` search unless it says ``limit``.
_SEARCH_LIMIT = 6
# Search results after this many are one line each.
_FULL_HITS = 2
# A search hit's description up to this many characters is shown whole.
_HIT_CHARS = 600
# A namespace whose signatures are longer is shown as an index of its tools.
_NAMESPACE_BUDGET = 6000
# Longer namespace instructions are not shown in answers.
_INSTRUCTIONS_CHARS = 400
_FIRST_SENTENCE = re.compile(r"(?:[^.\n]|\.(?=\S))*\.?")

USAGE = (
    '# api() takes tool and namespace names, {"query": ..., "namespace"?: ..., '
    '"limit"?: ...} and {"namespace": ...}'
)


def _first_sentence(text: str) -> str:
    """Up to the first period before white space, or the first line."""
    found = _FIRST_SENTENCE.match(text)
    return (found.group() if found else text).strip()


def _signature(tool: DurableTool, detail: str, types: _Types) -> str:
    """The description as comments, then ``tools.<id>(args: T) -> R``.
    ``detail``: ``summary``, ``hit`` (a short description whole) or ``full``."""
    description = tool.definition.description.strip()
    first = _first_sentence(description)
    if detail == "full" or (detail == "hit" and len(description) <= _HIT_CHARS):
        lines = description.splitlines()
    else:
        lines = [f"{first} …" if len(first) < len(description) else first]
    full = detail == "full"
    given = types.render(tool.definition.input_schema, full=full, output=False)
    result = types.render(_output(tool), full=full, output=True)
    called = f"tools.{to_codemode_identifier(tool.name)}(args: {given}) -> {result}"
    return "\n".join([*(f"# {line}" for line in lines if line.strip()), called])


def _brief(tool: DurableTool) -> str:
    """A search hit past the first few: ``name(a, b?) - summary``."""
    schema: Any = tool.definition.input_schema
    properties = schema.get("properties") if isinstance(schema, Mapping) else None
    required = schema.get("required") if isinstance(schema, Mapping) else None
    names = required if isinstance(required, list) else []
    parameters = ", ".join(
        name if name in names else f"{name}?"
        for name in (properties if isinstance(properties, Mapping) else ())
    )
    summary = _first_sentence(tool.definition.description.strip())
    return f"{to_codemode_identifier(tool.name)}({parameters}) - {summary}"


class _Answer:
    """One ``api()`` answer: its blocks, the namespace headers already shown
    and the named types it declares."""

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.blocks: list[str] = []
        self.headers: set[str] = set()
        self.types = _Types()

    def text(self) -> str:
        return "\n\n".join([*self.types.declarations(), *self.blocks])

    def named(self, name: str) -> None:
        """What a string argument names: namespaces, else tools, else a search."""
        namespaces = _find_namespaces(self.catalog, name)
        for namespace in namespaces:
            self.view(namespace)
        if namespaces:
            return
        tools = _find_tools(self.catalog, name)
        if tools:
            self.blocks.append(
                "\n".join(self._under(tool, "full", self.types) for tool in tools)
            )
            return
        self.blocks.append(f'# no namespace or tool named "{name}"; searching instead')
        self.search(name, None, _SEARCH_LIMIT)

    def asked(self, request: Mapping[str, Any]) -> None:
        """What a dict argument asks for: a search or a namespace."""
        raw, namespace = request.get("query"), request.get("namespace")
        query = raw.strip() if type(raw) is str else ""
        within = namespace if type(namespace) is str else None
        if query:
            self.search(query, within, _limit(request.get("limit")))
        elif within is None:
            self.blocks.append(USAGE)
        else:
            namespaces = _find_namespaces(self.catalog, within)
            if not namespaces:
                self.blocks.append(f'# no namespace named "{within}"')
            for each in namespaces:
                self.view(each)

    def view(self, namespace: CodemodeNamespace) -> None:
        """A namespace: its whole documentation when it fits, else its
        signatures, else an index of its tools."""
        if self._fits(namespace, "full") or self._fits(namespace, "summary"):
            return
        tools = self.catalog.of(namespace)
        prefix = namespace.prefix
        names = [tool.name.removeprefix(prefix) for tool in tools]
        called = (
            f", called as tools.{to_codemode_identifier(prefix)}<name>(args)"
            if all(tool.name.startswith(prefix) for tool in tools)
            else ""
        )
        examples = ", ".join(json.dumps(name) for name in names[:2])
        lines = [
            self._header(namespace),
            f"# {len(tools)} tools{called}. Signatures, several names at once: "
            f'api({examples}); search: api({{"query": "what you want to do", '
            f'"namespace": {json.dumps(namespace.name)}}}).',
            ", ".join(names),
        ]
        self.blocks.append("\n".join(filter(None, lines)))

    def search(self, query: str, namespace: str | None, limit: int) -> None:
        """The best matches, the first few as signatures. Within namespaces
        small enough to show whole, their whole documentation instead."""
        within = (
            None if namespace is None else _find_namespaces(self.catalog, namespace)
        )
        if within == []:
            self.blocks.append(f'# no namespace named "{namespace}"')
            return
        if within:
            trial = _Answer(self.catalog)
            trial.types, trial.headers = self.types.fork(), set(self.headers)
            if all(trial._fits(each, "full") for each in within):
                self.types, self.headers = trial.types, trial.headers
                self.blocks += trial.blocks
                return
        where = "" if namespace is None else f" in {namespace}"
        found = _search(self.catalog, query, limit, within)
        if not found:
            self.blocks.append(f'# nothing matches "{query}"{where}')
            self._unsearched(within)
            return
        lines = [f'# best matches for "{query}"{where}']
        lines += [self._under(tool, "hit", self.types) for tool in found[:_FULL_HITS]]
        lines += [_brief(tool) for tool in found[_FULL_HITS:]]
        if len(found) > _FULL_HITS:
            lines.append('# full signatures: api("<name>")')
        self.blocks.append("\n".join(lines))
        self._unsearched(within)

    def _unsearched(self, within: Sequence[CodemodeNamespace] | None) -> None:
        """The connecting namespaces a search could not search."""
        names = [
            each.name
            for each in (self.catalog.namespaces if within is None else within)
            if self.catalog.connecting(each)
        ]
        if names:
            self.blocks.append(
                f"# not searched, still connecting: {', '.join(names)}; look again "
                "in a later script, or call a tool by name"
            )

    def _under(self, tool: DurableTool, detail: str, types: _Types) -> str:
        """The tool's signature, under its namespace's header the first time."""
        own = self.catalog.namespace(tool)
        header = "" if own is None else self._header(own)
        return "\n".join(filter(None, (header, _signature(tool, detail, types))))

    def _fits(self, namespace: CodemodeNamespace, detail: str) -> bool:
        """Add the namespace's tools at ``detail`` when they, with the types
        they are the first to name, fit the budget."""
        types, seen = self.types.fork(), namespace.name in self.headers
        tools = [_signature(t, detail, types) for t in self.catalog.of(namespace)]
        if not tools and not self.catalog.connecting(namespace):
            tools = ["# scripts can call none of its tools"]
        text = "\n".join(filter(None, (self._header(namespace), *tools)))
        added = types.declarations()[len(self.types.named) :]
        if len(text) + sum(map(len, added)) > _NAMESPACE_BUDGET:
            if not seen:
                self.headers.discard(namespace.name)
            return False
        self.types = types
        if text:
            self.blocks.append(text)
        return True

    def _header(self, namespace: CodemodeNamespace) -> str:
        """``# <namespace>`` and its instructions, once per answer. Long
        instructions are left to ``describe_namespace()``."""
        name = namespace.name
        if name in self.headers:
            return ""
        self.headers.add(name)
        text = " ".join((namespace.instructions or "").split())
        note = f" ({PENDING_NOTE})" if self.catalog.connecting(namespace) else ""
        title = f"# {name}{note}"
        if not text:
            return title
        if len(text) > _INSTRUCTIONS_CHARS:
            return f"{title} (instructions: describe_namespace({json.dumps(name)}))"
        return f"{title}\n# {text}"


def _limit(value: object) -> int:
    if isinstance(value, int | float) and 0 < value < math.inf:
        return math.ceil(value)
    return _SEARCH_LIMIT


def answer_api(catalog: Catalog, args: Sequence[Any]) -> str:
    """``api(*args)``: each argument is a namespace, a tool by name, a search
    ``{"query", "namespace"?, "limit"?}``, ``{"namespace"}``, or a string that
    names nothing, which is searched for. Lists are taken apart."""
    answer = _Answer(catalog)
    flat = [each for arg in args for each in (arg if type(arg) is list else [arg])]
    for arg in flat:
        if isinstance(arg, Mapping):
            answer.asked(arg)
        else:
            answer.named(arg if type(arg) is str else _literal(arg))
    return answer.text() if flat else USAGE


__all__ = [
    "DEFAULT_INLINE_BUDGET",
    "Catalog",
    "answer_api",
    "codemode_section",
    "describe_output",
    "loose_name",
    "offered_line",
    "script_catalog",
]
