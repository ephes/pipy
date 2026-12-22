"""Tool arguments validated as Pi 1.5.0 validates them (DE45c-R3, U49).

Adapted from pi-ai ``utils/validation.ts`` (``validateToolArguments``) and
pi-schema ``coerce.ts``, ``explain.ts`` and ``checks.ts`` at pin
``f9a26365``. The durable Harness checks a call's arguments with
`pi_tool_arguments` before and after ``beforeTool``:

1. **Coercion** in pi-schema's three passes: an optional property sent as
   ``null`` that its schema refuses is dropped; TypeBox's conversions
   (``Value.Convert``) follow the schema's ``$ref``, ``const``, ``enum``,
   unions, ``allOf``, ``type``, items and properties (``"3.5"`` to 3 for an
   integer, ``null`` to ``"null"`` for a string, a single value wrapped
   into a one-item array, the first union branch the value converts to);
   then primitives are coerced by ``type``, also for type lists. Every pass
   is copy-on-write; the call's arguments are never changed.
2. **The check** is `foreign_schema._Validator`'s keyword set, read as
   draft 2020-12 whatever ``$schema`` names (Pi compiles tool schemas
   without a draft option), with pi-schema's exact ``multipleOf`` and a
   local `$ref` that names nothing refusing the value at its place
   (``unresolvedRefs: "reject"``).
3. **The refusal** names each failing keyword as pi-schema's ``Explainer``
   does, at the dotted path of the value it failed on:
   ``Validation failed for tool "<name>":``, a ``  - <path>: <message>``
   line per error, then ``Received arguments:`` and the arguments as
   JavaScript's ``JSON.stringify(arguments, null, 2)`` prints them.

The durable Harness's structured-output check reports pi-schema's first
error (`pi_schema_errors`). The ordinary loop keeps ``foreign_schema``'s
``validate_foreign_arguments`` and the strict validator.

Limits (the native keyword set's, `foreign_schema`): ``unevaluated*``,
``$dynamicRef``, a `$ref` under a nested ``$id`` or into another document
and the formats ``json_formats`` does not check pass; patterns are
Python's ``re``; string lengths count code points.
"""

from __future__ import annotations

import copy
import math
import operator
import re
from collections.abc import Callable, Mapping
from typing import Any, TypeGuard
from urllib.parse import unquote

from pipy_harness.native.tools.base import ToolArgumentError
from pipy_harness.native.tools.foreign_schema import (
    _MISSING,
    _SAFE_INTEGER,
    _TYPE_CHECKS,
    _all_unique,
    _is_integer,
    _is_json_data,
    _js_number,
    _js_number_string,
    _js_trim,
    _json_equal,
    _number,
    _schema_types,
    _subschemas,
    _Validator,
)
from pipy_harness.native.tools.json_formats import format_matches

__all__ = ["js_json", "pi_error_path", "pi_schema_errors", "pi_tool_arguments"]


def pi_tool_arguments(
    *,
    tool_name: str,
    schema: Mapping[str, Any],
    arguments: Any,
) -> dict[str, Any]:
    """Pi ``validateToolArguments``: ``arguments`` coerced towards
    ``schema`` as a detached copy, or `ToolArgumentError` with Pi's text
    (``Validation failed for tool "<name>":``, a line per error, then the
    arguments as received). ``arguments`` itself is never changed."""

    if not isinstance(tool_name, str) or not tool_name:
        raise ValueError("pi_tool_arguments requires a non-empty tool_name")
    if not isinstance(schema, Mapping):
        raise ValueError("pi_tool_arguments schema must be a mapping")
    validator = _PiValidator(tool_name, schema)
    try:
        if not _is_json_data(arguments):
            raise ToolArgumentError(tool_name, "arguments must be JSON values")
        coerced = _PiCoercer(validator).coerce(arguments)
        if validator.accepts(schema, coerced):
            if isinstance(coerced, dict):
                return copy.deepcopy(coerced)
            errors = [("", f"expected object, got {_type_name(coerced)}")]
        else:
            errors = _PiExplainer(validator).errors(coerced)
    except RecursionError:
        raise ToolArgumentError(
            tool_name,
            f'Validation failed for tool "{tool_name}":\n  - root: nested too deeply',
            qualified=False,
        ) from None
    lines = "\n".join(f"  - {pi_error_path(path)}: {text}" for path, text in errors)
    try:
        received = js_json(arguments, indent="  ")
    except RecursionError:
        received = "[nested too deeply]"
    raise ToolArgumentError(
        tool_name,
        f'Validation failed for tool "{tool_name}":\n{lines}\n\n'
        f"Received arguments:\n{received}",
        qualified=False,
    )


def pi_schema_errors(schema: Mapping[str, Any], value: object) -> list[tuple[str, str]]:
    """pi-schema ``Validator.errors`` without coercion: ``(JSON Pointer,
    message)`` per failing keyword, ``[]`` for a valid value. May raise
    `RecursionError` for a value nested too deeply."""

    validator = _PiValidator("schema", schema)
    if validator.accepts(schema, value):
        return []
    return _PiExplainer(validator).errors(value)


def pi_error_path(pointer: str) -> str:
    """Pi ``formatValidationPath``: ``/edits/0/oldText`` as
    ``edits.0.oldText``, the empty pointer as ``root``."""

    if pointer == "":
        return "root"
    return ".".join(
        segment.replace("~1", "/").replace("~0", "~")
        for segment in pointer[1:].split("/")
    )


class _PiValidator(_Validator):
    """`_Validator` as pi-schema checks tool arguments: always draft
    2020-12, pi-schema's exact ``multipleOf``, and a local `$ref` that names
    nothing refuses the value at its place (``unresolvedRefs: "reject"``)."""

    __slots__ = ("_anchors",)
    _reads_dialect = False

    def __init__(self, tool_name: str, root: Mapping[str, Any]) -> None:
        super().__init__(tool_name, root)
        self._anchors: dict[str, Mapping[str, Any]] | None = None

    @staticmethod
    def _multiple(value: float, divisor: float) -> bool:
        return _pi_is_multiple(value, divisor)

    def _check_keywords(
        self, schema: Mapping[str, Any], value: object, path: tuple[str, ...]
    ) -> None:
        if self.unresolved(schema):
            raise self._fail(f"unresolved reference {schema['$ref']}", path)
        super()._check_keywords(schema, value, path)

    def unresolved(self, schema: Mapping[str, Any]) -> bool:
        """Whether ``schema`` has a JSON Pointer `$ref` that names nothing
        (one under a nested `$id` or to another document pipy cannot judge,
        so it is not refused)."""

        ref = schema.get("$ref")
        return (
            isinstance(ref, str)
            and ref.startswith("#")
            and id(schema) not in self._scoped
            and self._resolve_ref(ref) is _MISSING
        )

    def target(self, schema: Mapping[str, Any]) -> object:
        return self._ref_target(schema)

    def _resolve_ref(self, ref: object) -> object:
        """A JSON Pointer as `_Validator` resolves it, or a named anchor
        (``$anchor``, ``$dynamicAnchor``) of the root resource, as
        pi-schema's resolver indexes them."""

        if isinstance(ref, str) and ref.startswith("#"):
            fragment = unquote(ref[1:])
            if fragment and not fragment.startswith("/"):
                return self._anchor_index().get(fragment, _MISSING)
        return super()._resolve_ref(ref)

    def _anchor_index(self) -> dict[str, Mapping[str, Any]]:
        if self._anchors is None:
            self._anchors = _anchors_of(self._root, self._scoped)
        return self._anchors

    def enforced(self, schema: object) -> bool:
        """`_Validator.enforced`, where a local `$ref` that names nothing
        decides its schema whatever its siblings hold: pi-schema resolves it
        to ``false``, which refuses every value, so nothing under it counts."""

        if not isinstance(schema, Mapping):
            return True
        known = self._enforced_cache.get(id(schema))
        if known is not None:
            return known
        seen: set[int] = set()
        pending: list[object] = [schema]
        result = True
        while pending and result:
            node = pending.pop()
            if not isinstance(node, Mapping) or id(node) in seen:
                continue
            seen.add(id(node))
            if self.unresolved(node):
                continue
            if self._skips_a_keyword(node):
                result = False
                break
            target = self._ref_target(node)
            if target is not _MISSING:
                pending.append(target)
            pending.extend(_subschemas(node))
        self._enforced_cache[id(schema)] = result
        return result


# pi-schema's resolver indexes anchors through these keywords only.
_INDEXED_SCHEMA_KEYWORDS = (
    "additionalProperties",
    "propertyNames",
    "contains",
    "not",
    "if",
    "then",
    "else",
    "unevaluatedProperties",
    "unevaluatedItems",
    "additionalItems",
    "contentSchema",
    "items",
)
_INDEXED_MAP_KEYWORDS = (
    "properties",
    "patternProperties",
    "$defs",
    "definitions",
    "dependentSchemas",
    "dependencies",
)
_INDEXED_LIST_KEYWORDS = ("allOf", "anyOf", "oneOf", "prefixItems", "items")


def _anchors_of(
    root: Mapping[str, Any], scoped: set[int]
) -> dict[str, Mapping[str, Any]]:
    """The named anchors of the root resource (none under a nested `$id`,
    whose anchors belong to that resource), each schema visited once."""

    anchors: dict[str, Mapping[str, Any]] = {}
    seen: set[int] = set()
    pending: list[object] = [root]
    while pending:
        node = pending.pop()
        if not _is_schema_object(node) or id(node) in seen or id(node) in scoped:
            continue
        seen.add(id(node))
        for keyword in ("$anchor", "$dynamicAnchor"):
            name = node.get(keyword)
            if isinstance(name, str):
                anchors.setdefault(name, node)
        children: list[object] = [node.get(key) for key in _INDEXED_SCHEMA_KEYWORDS]
        for key in _INDEXED_MAP_KEYWORDS:
            mapping = node.get(key)
            if _is_schema_object(mapping):
                children.extend(mapping.values())
        for key in _INDEXED_LIST_KEYWORDS:
            listed = node.get(key)
            if isinstance(listed, list):
                children.extend(listed)
        pending.extend(reversed(children))
    return anchors


def _pi_is_multiple(value: float, divisor: float) -> bool:
    """pi-schema ``isMultiple``: exact on the decimal spellings."""

    try:
        quotient = value / divisor
    except (OverflowError, ZeroDivisionError):
        return False
    if math.isfinite(quotient) and quotient == int(quotient):
        return True
    if not math.isfinite(quotient):
        return math.fmod(value, divisor) == 0
    v_digits, v_exponent = _js_decimal(value)
    d_digits, d_exponent = _js_decimal(divisor)
    if v_exponent >= d_exponent:
        scaled: int = v_digits * 10 ** (v_exponent - d_exponent)
        return scaled % d_digits == 0
    scale: int = d_digits * 10 ** (d_exponent - v_exponent)
    return v_digits % scale == 0


def _js_decimal(number: float) -> tuple[int, int]:
    mantissa, _, exponent = _js_number_string(abs(number)).partition("e")
    point = mantissa.find(".")
    fraction = 0 if point < 0 else len(mantissa) - point - 1
    return int(mantissa.replace(".", "")), int(exponent or "0") - fraction


def _is_schema_object(value: object) -> TypeGuard[Mapping[str, Any]]:
    """pi-schema ``isSchemaObject``: a JSON object (not ``true``/``false``)."""
    return isinstance(value, Mapping)


def _properties_of(node: Mapping[str, Any]) -> Mapping[str, Any]:
    declared = node.get("properties")
    return declared if _is_schema_object(declared) else {}


def _is_plain_object(value: object) -> bool:
    return isinstance(value, dict)


def _js_keys(value: Mapping[str, Any]) -> list[str]:
    """JavaScript's ``Object.keys`` order: array-index keys ascending, then
    the others in insertion order."""

    indexes = [key for key in value if _is_array_index(key)]
    if not indexes:
        return list(value)
    rest = [key for key in value if not _is_array_index(key)]
    return sorted(indexes, key=int) + rest


def _is_array_index(key: str) -> bool:
    return (
        key.isascii()
        and key.isdigit()
        and (key == "0" or not key.startswith("0"))
        and len(key) <= 10
        and int(key) < 2**32 - 1
    )


def _pattern_test(pattern: str, key: str) -> bool:
    try:
        return re.search(pattern, key) is not None
    except (re.error, RecursionError, OverflowError):
        return False


def _pattern_entries(schema: Mapping[str, Any]) -> list[tuple[str, object]]:
    patterns = schema.get("patternProperties")
    if not _is_schema_object(patterns):
        return []
    return [(str(pattern), patterns[pattern]) for pattern in _js_keys(patterns)]


def _js_is_number(value: object) -> bool:
    return type(value) in (int, float)


def _js_strict_equal(left: object, right: object) -> bool:
    """JavaScript's ``===`` on JSON values: objects by identity."""

    if isinstance(left, (dict, list)) or isinstance(right, (dict, list)):
        return left is right
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if _js_is_number(left) and _js_is_number(right):
        return left == right
    return type(left) is type(right) and left == right


def _same_value(left: object, right: object) -> bool:
    """JavaScript's ``Object.is`` on JSON values."""
    return _js_strict_equal(left, right)


def _item_schema_at(schema: Mapping[str, Any], index: int) -> object:
    """pi-schema ``itemSchemaAt``: `_MISSING` when nothing applies."""

    items = schema.get("items", _MISSING)
    if isinstance(items, list):
        return items[index] if index < len(items) else _MISSING
    prefix = schema.get("prefixItems")
    if isinstance(prefix, list) and index < len(prefix):
        return prefix[index]
    return items


def _map_items(items: list[Any], map_item: Callable[[Any, int], Any]) -> list[Any]:
    """``items`` mapped; the same list when every item maps to itself."""

    out: list[Any] | None = None
    for index, item in enumerate(items):
        mapped = map_item(item, index)
        if _js_strict_equal(mapped, item):
            continue
        if out is None:
            out = list(items)
        out[index] = mapped
    return items if out is None else out


class _PiCoercer:
    """pi-schema ``Coercer`` (``coerce.ts``): optional nulls dropped, then
    TypeBox's conversions, then primitive coercion by type. Copy-on-write:
    an unchanged value comes back as itself."""

    __slots__ = ("_cuts", "_entered", "_memo", "_root", "_validator")

    def __init__(self, validator: _PiValidator) -> None:
        self._validator = validator
        self._root = validator._root
        # (node, value) pairs pass 2 converts through a re-entry point.
        self._entered: list[tuple[object, object]] = []
        self._cuts = 0
        # id(node) -> memo key -> (value, result); the value keeps the id.
        self._memo: dict[int, dict[object, tuple[object, object]]] = {}

    def coerce(self, value: object) -> object:
        without_nulls = self._drop_optional_nulls(value, self._root)
        try:
            converted = self._convert(self._root, without_nulls)
        finally:
            self._memo = {}
            self._cuts = 0
        return self._coerce_types(converted, self._root)

    def _passes(self, node: object, value: object) -> bool:
        return self._validator.accepts(node, value)

    # Pass 1: optional nulls ------------------------------------------------

    def _drop_optional_nulls(self, value: object, schema: object) -> object:
        if not _is_schema_object(schema):
            return value
        assert isinstance(schema, Mapping)
        if isinstance(value, list):

            def item(child: object, index: int) -> object:
                item_schema = _item_schema_at(schema, index)
                if item_schema is _MISSING:
                    return child
                return self._drop_optional_nulls(child, item_schema)

            return _map_items(value, item)
        if not _is_plain_object(value):
            return value
        assert isinstance(value, dict)
        patterns = _pattern_entries(schema)
        additional = _schema_or_missing(schema.get("additionalProperties"))
        declared = _is_schema_object(schema.get("properties"))
        if not patterns and additional is _MISSING and not declared:
            return value
        properties = _properties_of(schema)
        out = _CopyOnWrite(value)
        self._drop_property_nulls(out, schema, properties)
        if patterns or additional is not _MISSING:
            for key in _js_keys(value):
                self._drop_member_nulls(
                    out, key, key in properties, patterns, additional
                )
        return out.result()

    def _drop_member_nulls(
        self,
        out: _CopyOnWrite,
        key: str,
        matched: bool,
        patterns: list[tuple[str, object]],
        additional: object,
    ) -> None:
        """Pattern and additional property values are walked for their own
        optional nulls; the keys themselves are not optional properties."""
        for pattern, item_schema in patterns:
            if _pattern_test(pattern, key):
                matched = True
                if key in out.current:
                    current = out.current[key]
                    out.put(key, self._drop_optional_nulls(current, item_schema))
        if not matched and additional is not _MISSING:
            child = out.original[key]
            out.put(key, self._drop_optional_nulls(child, additional))

    def _drop_property_nulls(
        self,
        out: _CopyOnWrite,
        schema: Mapping[str, Any],
        properties: Mapping[str, Any],
    ) -> None:
        value = out.original
        required = schema.get("required")
        required_names = set(required) if isinstance(required, list) else set()
        for key in _js_keys(properties):
            property_schema = properties[key]
            if key not in value:
                continue
            is_ref = _is_schema_object(property_schema) and isinstance(
                property_schema.get("$ref"), str
            )
            if (
                value[key] is None
                and key not in required_names
                and not is_ref
                and not self._passes(property_schema, None)
            ):
                out.delete(key)
                continue
            out.put(key, self._drop_optional_nulls(value[key], property_schema))

    # Pass 2: TypeBox's conversion rules -------------------------------------

    def _convert(self, node: object, value: object) -> object:
        if not _is_schema_object(node):
            return value
        assert isinstance(node, Mapping)
        if isinstance(node.get("$ref"), str):
            target = self._validator.target(node)
            if not _is_schema_object(target):
                return value
            return self._reenter(target, value, memoize=True)
        return self._convert_node(node, value)

    def _reenter(self, node: object, value: object, *, memoize: bool) -> object:
        for entered_node, entered_value in self._entered:
            if entered_node is node and _same_value(entered_value, value):
                self._cuts += 1
                return value
        key = _memo_key(value)
        known = self._memo.get(id(node), {}).get(key) if memoize else None
        if known is not None:
            return known[1]
        cuts = self._cuts
        self._entered.append((node, value))
        try:
            result = self._convert(node, value)
        finally:
            self._entered.pop()
        if memoize and self._cuts == cuts:
            self._memo.setdefault(id(node), {})[key] = (value, result)
        return result

    def _convert_node(self, node: Mapping[str, Any], value: object) -> object:
        if "const" in node:
            return _convert_literal(node["const"], value)
        if isinstance(node.get("enum"), list):
            return self._convert_enum(node, node["enum"], value)
        if isinstance(node.get("anyOf"), list):
            return self._convert_union(node, node["anyOf"], value)
        if isinstance(node.get("oneOf"), list):
            return self._convert_union(node, node["oneOf"], value)
        if isinstance(node.get("allOf"), list):
            converted = value
            for member in node["allOf"]:
                converted = self._convert(member, converted)
            return self._convert_members(node, converted)
        declared = node.get("type", _MISSING)
        if declared is _MISSING:
            return self._convert_untyped(node, value)
        if declared == "array":
            return self._convert_array(node, value)
        if declared == "object":
            return self._convert_object(node, value)
        convert = _CONVERSIONS.get(declared) if isinstance(declared, str) else None
        return value if convert is None else convert(value)

    def _convert_untyped(self, node: Mapping[str, Any], value: object) -> object:
        if "properties" in node or "patternProperties" in node:
            return self._convert_object(node, value)
        if "items" in node or "prefixItems" in node:
            return self._convert_array(node, value)
        return value

    def _convert_enum(
        self, node: Mapping[str, Any], values: list[Any], value: object
    ) -> object:
        if any(_js_strict_equal(member, value) for member in values):
            return value
        for member in values:
            candidate = _convert_literal(member, value)
            if not _js_strict_equal(candidate, value) and self._passes(node, candidate):
                return candidate
        return value

    def _convert_union(
        self, node: Mapping[str, Any], branches: list[Any], value: object
    ) -> object:
        if any(self._passes(branch, value) for branch in branches):
            return self._convert_members(node, value)
        for branch in branches:
            candidate = self._convert_members(node, self._convert(branch, value))
            if self._passes(node, candidate):
                return candidate
        return self._convert_members(node, value)

    def _convert_members(self, node: Mapping[str, Any], value: object) -> object:
        declares = (
            "properties" in node
            or "patternProperties" in node
            or "additionalProperties" in node
        )
        return self._convert_object(node, value) if declares else value

    def _convert_array(self, node: Mapping[str, Any], value: object) -> object:
        items = node.get("items", _MISSING)
        prefix_items = node.get("prefixItems")
        prefix = (
            items
            if isinstance(items, list)
            else prefix_items
            if isinstance(prefix_items, list)
            else None
        )
        if prefix is not None:
            # A tuple converts its items and never wraps a single value.
            if not isinstance(value, list):
                return value
            rest = _MISSING if isinstance(items, list) else items

            def convert_item(child: object, index: int) -> object:
                item_schema = prefix[index] if index < len(prefix) else rest
                if item_schema is _MISSING:
                    return child
                return self._convert(item_schema, child)

            return _map_items(value, convert_item)
        if isinstance(value, list):
            if items is _MISSING:
                return value
            return _map_items(value, lambda child, _index: self._convert(items, child))
        # The wrapped single value is converted by the item schema with the
        # same value: a re-entry point.
        if _is_schema_object(items):
            return [self._reenter(items, value, memoize=False)]
        return [value]

    def _convert_object(self, node: Mapping[str, Any], value: object) -> object:
        if not _is_plain_object(value):
            return value
        assert isinstance(value, dict)
        properties = _properties_of(node)
        patterns = _pattern_entries(node)
        additional = node.get("additionalProperties")
        out: dict[str, Any] | None = None
        for key in _js_keys(value):
            converted = value[key]
            matched = key in properties
            if matched:
                converted = self._convert(properties[key], converted)
            for pattern, item_schema in patterns:
                if not _pattern_test(pattern, key):
                    continue
                matched = True
                converted = self._convert(item_schema, converted)
            if not matched and _is_schema_object(additional):
                converted = self._convert(additional, converted)
            if converted is not value[key]:
                if out is None:
                    out = dict(value)
                out[key] = converted
        return value if out is None else out

    # Pass 3: primitive coercion by type -------------------------------------

    def _coerce_types(self, value: object, schema: object) -> object:
        if not _is_schema_object(schema):
            return value
        assert isinstance(schema, Mapping)
        coerced = value
        all_of = schema.get("allOf")
        if isinstance(all_of, list):
            for member in all_of:
                coerced = self._coerce_types(coerced, member)
        for keyword in ("anyOf", "oneOf"):
            branches = schema.get(keyword)
            if isinstance(branches, list):
                coerced = self._coerce_union(coerced, branches)
        types = _schema_types(schema)
        coerced = _coerce_by_types(coerced, types)
        if "object" in types and _is_plain_object(coerced):
            assert isinstance(coerced, dict)
            coerced = self._coerce_properties(coerced, schema)
        if "array" in types and isinstance(coerced, list):
            coerced = _map_items(
                coerced, lambda child, index: self._coerce_item(child, schema, index)
            )
        return coerced

    def _coerce_item(
        self, child: object, schema: Mapping[str, Any], index: int
    ) -> object:
        item_schema = _item_schema_at(schema, index)
        if not _is_schema_object(item_schema):
            return child
        return self._coerce_types(child, item_schema)

    def _coerce_union(self, value: object, branches: list[Any]) -> object:
        for branch in branches:
            if self._passes(branch, value):
                return value
        for branch in branches:
            coerced = self._coerce_types(value, branch)
            if self._passes(branch, coerced):
                return coerced
        return value

    def _coerce_properties(
        self, value: dict[str, Any], schema: Mapping[str, Any]
    ) -> dict[str, Any]:
        properties = _properties_of(schema)
        patterns = _pattern_entries(schema)
        additional = schema.get("additionalProperties")
        out = _CopyOnWrite(value)
        for key in _js_keys(properties):
            if key in value:
                out.put(key, self._coerce_types(value[key], properties[key]))
        for key in _js_keys(value):
            matched = key in properties
            for pattern, item_schema in patterns:
                if _pattern_test(pattern, key):
                    matched = True
                    out.put(key, self._coerce_types(out.current[key], item_schema))
            if not matched and _is_schema_object(additional):
                out.put(key, self._coerce_types(value[key], additional))
        return out.result()


class _CopyOnWrite:
    """An object's members changed copy-on-write: ``result()`` is the
    original itself while no member changed."""

    __slots__ = ("_copy", "original")

    def __init__(self, original: dict[str, Any]) -> None:
        self.original = original
        self._copy: dict[str, Any] | None = None

    @property
    def current(self) -> dict[str, Any]:
        return self.original if self._copy is None else self._copy

    def put(self, key: str, child: object) -> None:
        current = self.current
        if key in current and _js_strict_equal(child, current[key]):
            return
        if self._copy is None:
            self._copy = dict(self.original)
        self._copy[key] = child

    def delete(self, key: str) -> None:
        if self._copy is None:
            self._copy = dict(self.original)
        del self._copy[key]

    def result(self) -> dict[str, Any]:
        return self.current


def _schema_or_missing(value: object) -> object:
    return value if _is_schema_object(value) else _MISSING


def _memo_key(value: object) -> object:
    """A key for ``value`` as a JavaScript ``Map`` keys it: primitives by
    value (``1`` and ``1.0`` are one number), objects by identity."""

    if isinstance(value, (dict, list)):
        return ("object", id(value))
    if type(value) is bool:
        return ("boolean", value)
    if _js_is_number(value):
        return ("number", value)
    return (type(value).__name__, value)


# TypeBox's conversions of one value: ``(result,)``, or None for none.


def _or_value(result: tuple[object] | None, value: object) -> object:
    return value if result is None else result[0]


def _js_trunc(number: object) -> object:
    if type(number) is int:
        return number
    assert isinstance(number, float)
    whole = math.trunc(number)
    return whole if abs(whole) <= _SAFE_INTEGER else float(whole)


def _convert_literal(literal: object, value: object) -> object:
    """A literal (``const``, an enum value) taken from a value of another
    type that converts to exactly it."""

    if _js_strict_equal(literal, value):
        return value
    if isinstance(literal, str):
        result = _try_string(value)
    elif type(literal) is bool:
        result = _try_boolean(value)
    elif _js_is_number(literal):
        result = _try_number(value)
    else:
        result = None
    if result is not None and _js_strict_equal(result[0], literal):
        return result[0]
    return value


def _is_finite_number(value: object) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _try_string(value: object) -> tuple[object] | None:
    if type(value) is bool:
        return ("true" if value else "false",)
    if _is_finite_number(value):
        assert isinstance(value, (int, float))
        return (_number_text(value),)
    if value is None:
        return ("null",)
    if isinstance(value, str):
        return (value,)
    return None


def _try_number(value: object) -> tuple[object] | None:
    if type(value) is bool:
        return (1 if value else 0,)
    if _is_finite_number(value):
        return (value,)
    if value is None:
        return (0,)
    if not isinstance(value, str):
        return None
    parsed = 0 if _js_trim(value) == "" else _coerced_number(value)
    if parsed is not None:
        return (parsed,)
    lowercase = value.lower()
    if lowercase == "false":
        return (0,)
    if lowercase == "true":
        return (1,)
    whole = _big_int_of_string(value)
    if whole is not None and abs(whole) <= 2**53 - 1:
        return (whole,)
    return None


# Digits of the largest safe integer (9007199254740991).
_SAFE_DIGITS = 16
_BIGINT_SUFFIXED = re.compile(r"-?(?:0|[1-9][0-9]*)n")
_BIGINT_FRACTION = re.compile(r"-?(?:0|[1-9][0-9]*)\.[0-9]+")
_BIGINT_WHOLE = re.compile(r"-?(?:0|[1-9][0-9]*)")


def _big_int_of_string(value: str) -> int | None:
    """TypeBox's ``TryBigInt`` of a string: ``12n``, ``12.5`` (truncated)
    or ``12``. Text of more digits than any safe integer has is out of
    range; it is not converted (Python bounds ``int`` of long text)."""

    if len(value.lstrip("-").split(".")[0].rstrip("n")) > _SAFE_DIGITS:
        return None
    if _BIGINT_SUFFIXED.fullmatch(value):
        return int(value[:-1])
    if _BIGINT_FRACTION.fullmatch(value):
        return int(value.split(".")[0])
    if _BIGINT_WHOLE.fullmatch(value):
        return int(value)
    return None


def _try_boolean(value: object) -> tuple[object] | None:
    if type(value) is bool:
        return (value,)
    if _is_finite_number(value):
        if value == 0:
            return (False,)
        return (True,) if value == 1 else None
    if value is None:
        return (False,)
    if not isinstance(value, str):
        return None
    lowercase = value.lower()
    if lowercase == "false" or value == "0":
        return (False,)
    if lowercase == "true" or value == "1":
        return (True,)
    return None


def _try_null(value: object) -> tuple[object] | None:
    if type(value) is bool:
        return (None,) if value is False else None
    if _is_finite_number(value):
        return (None,) if value == 0 else None
    if value is None:
        return (None,)
    if not isinstance(value, str):
        return None
    lowercase = value.lower()
    if lowercase in ("undefined", "null") or value in ("", "0"):
        return (None,)
    return None


def _pi_matches_type(value: object, name: str) -> bool:
    if name == "number":
        return _js_is_number(value)
    if name == "integer":
        return _js_is_number(value) and _is_integer(value)
    if name == "boolean":
        return type(value) is bool
    if name == "string":
        return isinstance(value, str)
    if name == "null":
        return value is None
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return _is_plain_object(value)
    return False


def _coerce_by_types(value: object, types: list[str]) -> object:
    """Pass 3 for one value: the first type that changes it, unless it
    already has one of several types."""

    if not types or (len(types) > 1 and any(_pi_matches_type(value, t) for t in types)):
        return value
    for name in types:
        coerce = _PRIMITIVE_COERCIONS.get(name)
        candidate = value if coerce is None else coerce(value)
        if not _js_strict_equal(candidate, value):
            return candidate
    return value


def _coerced_number(text: str) -> int | float | None:
    """:func:`_js_number`, but an integer beyond 2^53 keeps its digits (a
    deviation from Pi): it is mostly an ID, and a rounded one names another
    object."""
    number = _js_number(text)
    literal = _js_trim(text)
    if number is not None and re.fullmatch(r"[+-]?[0-9]+", literal):
        return int(literal)
    return number


def _number_text(value: int | float) -> str:
    """JavaScript's ``String(value)``, but see :func:`_coerced_number`."""
    if type(value) is int and abs(value) > _SAFE_INTEGER:
        return str(value)
    return _js_number_string(value)


def _coerce_to_number(value: object, *, integer: bool) -> object:
    if value is None:
        return 0
    if isinstance(value, str) and _js_trim(value) != "":
        parsed = _coerced_number(value)
        if parsed is not None and (not integer or _is_integer(parsed)):
            return parsed
    if type(value) is bool:
        return 1 if value else 0
    return value


def _coerce_to_boolean(value: object) -> object:
    if value is None:
        return False
    if value == "true" or (_js_is_number(value) and value == 1):
        return True
    if value == "false" or (_js_is_number(value) and value == 0):
        return False
    return value


def _coerce_to_string(value: object) -> object:
    if value is None:
        return ""
    if type(value) is bool:
        return "true" if value else "false"
    if _js_is_number(value):
        assert isinstance(value, (int, float))
        return _number_text(value)
    return value


def _coerce_to_null(value: object) -> object:
    if value == "" and isinstance(value, str):
        return None
    if value is False or (_js_is_number(value) and value == 0):
        return None
    return value


_PRIMITIVE_COERCIONS: dict[str, Callable[[object], object]] = {
    "number": lambda value: _coerce_to_number(value, integer=False),
    "integer": lambda value: _coerce_to_number(value, integer=True),
    "boolean": _coerce_to_boolean,
    "string": _coerce_to_string,
    "null": _coerce_to_null,
}


def _convert_integer(value: object) -> object:
    result = _try_number(value)
    return value if result is None else _js_trunc(result[0])


_CONVERSIONS: dict[str, Callable[[object], object]] = {
    "string": lambda value: _or_value(_try_string(value), value),
    "number": lambda value: _or_value(_try_number(value), value),
    "integer": _convert_integer,
    "boolean": lambda value: _or_value(_try_boolean(value), value),
    "null": lambda value: _or_value(_try_null(value), value),
}


# pi-schema's explanations (``explain.ts``) -----------------------------------


class _PiExplainer:
    """Why a value fails: one ``(JSON Pointer, message)`` per failing
    keyword, at the value it failed on (pi-schema ``Explainer``)."""

    __slots__ = ("_validator",)

    def __init__(self, validator: _PiValidator) -> None:
        self._validator = validator

    def errors(self, value: object) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        self._walk(self._validator._root, value, "", out)
        return out or [("", "invalid")]

    def _ok(self, node: object, value: object) -> bool:
        return self._validator.accepts(node, value)

    def _walk(
        self, node: object, value: object, path: str, out: list[tuple[str, str]]
    ) -> None:
        if node is True:
            return
        if node is False:
            out.append((path, "no value is allowed here"))
            return
        if not _is_schema_object(node):
            return
        assert isinstance(node, Mapping)
        if self._ok(node, value):
            return
        if "type" in node:
            declared = node["type"]
            names = declared if isinstance(declared, list) else [declared]
            if not any(
                isinstance(name, str)
                and name in _TYPE_CHECKS
                and _pi_matches_type(value, name)
                for name in names
            ):
                listed = " or ".join(_js_join_item(name) for name in names)
                out.append((path, f"expected {listed}, got {_type_name(value)}"))
                return
        self._walk_value(node, value, path, out)
        self._walk_applicators(node, value, path, out)

    def _walk_value(
        self,
        node: Mapping[str, Any],
        value: object,
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        enum = node.get("enum")
        if isinstance(enum, list) and not any(_json_equal(value, m) for m in enum):
            out.append((path, f"expected one of {_list_values(enum)}"))
        if "const" in node and not _json_equal(value, node["const"]):
            out.append((path, f"expected {js_json(node['const'])}"))
        if isinstance(value, str):
            self._walk_string(node, value, path, out)
        if _js_is_number(value):
            assert isinstance(value, (int, float))
            self._walk_number(node, value, path, out)
        if isinstance(value, dict):
            self._walk_object(node, value, path, out)
        if isinstance(value, list):
            self._walk_array(node, value, path, out)

    def _walk_applicators(
        self,
        node: Mapping[str, Any],
        value: object,
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        all_of = node.get("allOf")
        for member in all_of if isinstance(all_of, list) else ():
            self._walk(member, value, path, out)
        if isinstance(node.get("anyOf"), list):
            self._walk_union(node["anyOf"], value, path, out, exactly_one=False)
        if isinstance(node.get("oneOf"), list):
            self._walk_union(node["oneOf"], value, path, out, exactly_one=True)
        if "not" in node and self._ok(node["not"], value):
            out.append((path, "must not match the schema in not"))
        if "if" in node:
            chosen = "then" if self._ok(node["if"], value) else "else"
            branch = node.get(chosen, _MISSING)
            if branch is not _MISSING:
                self._walk(branch, value, path, out)
        if isinstance(node.get("$ref"), str):
            self._walk_ref(node, value, path, out)

    def _walk_ref(
        self,
        node: Mapping[str, Any],
        value: object,
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        if self._validator.unresolved(node):
            out.append((path, f"unresolved reference {node['$ref']}"))
            return
        target = self._validator.target(node)
        if target is not _MISSING:
            self._walk(target, value, path, out)

    def _walk_string(
        self,
        node: Mapping[str, Any],
        value: str,
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        count = len(value)
        least = _number(node.get("minLength"))
        if least is not None and count < least:
            out.append((path, f"expected at least {_js_num(least)} characters"))
        most = _number(node.get("maxLength"))
        if most is not None and count > most:
            out.append((path, f"expected at most {_js_num(most)} characters"))
        pattern = node.get("pattern")
        if isinstance(pattern, str):
            try:
                matched = re.search(pattern, value) is not None
            except (re.error, RecursionError, OverflowError):
                matched = True
            if not matched:
                out.append((path, f"expected to match {pattern}"))
        name = node.get("format")
        if isinstance(name, str) and not format_matches(name, value):
            out.append((path, f"expected format {name}"))

    def _walk_number(
        self,
        node: Mapping[str, Any],
        value: float,
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        for keyword, fails, sign in _NUMBER_BOUNDS:
            limit = _number(node.get(keyword))
            if limit is not None and fails(value, limit):
                out.append((path, f"expected {sign} {_js_num(limit)}"))
        divisor = _number(node.get("multipleOf"))
        if divisor is not None and divisor > 0 and not _pi_is_multiple(value, divisor):
            out.append((path, f"expected a multiple of {_js_num(divisor)}"))

    def _walk_object(
        self,
        node: Mapping[str, Any],
        value: dict[str, Any],
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        properties = _properties_of(node)
        required = node.get("required")
        for name in required if isinstance(required, list) else ():
            if isinstance(name, str) and name not in value:
                out.append((_pointer(path, name), "missing"))
        for name in _js_keys(properties):
            if name in value:
                self._walk(properties[name], value[name], _pointer(path, name), out)
        for name in _js_keys(value):
            self._walk_member(node, properties, value, name, _pointer(path, name), out)
        count = len(value)
        least = _number(node.get("minProperties"))
        if least is not None and count < least:
            out.append((path, f"expected at least {_js_num(least)} properties"))
        most = _number(node.get("maxProperties"))
        if most is not None and count > most:
            out.append((path, f"expected at most {_js_num(most)} properties"))
        self._walk_dependencies(node, value, path, out)

    def _walk_member(
        self,
        node: Mapping[str, Any],
        properties: Mapping[str, Any],
        value: dict[str, Any],
        name: str,
        at: str,
        out: list[tuple[str, str]],
    ) -> None:
        """``patternProperties``, ``additionalProperties`` and
        ``propertyNames`` for one member."""
        matched = name in properties
        for pattern, item_schema in _pattern_entries(node):
            if _pattern_test(pattern, name):
                matched = True
                self._walk(item_schema, value[name], at, out)
        additional = node.get("additionalProperties", _MISSING)
        if not matched and additional is False:
            out.append((at, "unknown field"))
        elif not matched and additional is not _MISSING:
            self._walk(additional, value[name], at, out)
        names = node.get("propertyNames", _MISSING)
        if names is not _MISSING and not self._ok(names, name):
            out.append((at, "invalid property name"))

    def _walk_dependencies(
        self,
        node: Mapping[str, Any],
        value: dict[str, Any],
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        dependencies: dict[str, Any] = {}
        for keyword in ("dependentRequired", "dependencies"):
            if _is_schema_object(node.get(keyword)):
                dependencies.update(node[keyword])
        for name in _js_keys(dependencies):
            rule = dependencies[name]
            if name not in value:
                continue
            if not isinstance(rule, list):
                self._walk(rule, value, path, out)
                continue
            message = f"required when {name} is present"
            out.extend(
                (_pointer(path, str(wanted)), message)
                for wanted in rule
                if wanted not in value
            )
        schemas = node.get("dependentSchemas")
        if _is_schema_object(schemas):
            for name in _js_keys(schemas):
                rule = schemas[name]
                if name in value:
                    self._walk(rule, value, path, out)

    def _walk_array(
        self,
        node: Mapping[str, Any],
        value: list[Any],
        path: str,
        out: list[tuple[str, str]],
    ) -> None:
        items = node.get("items", _MISSING)
        prefix: list[Any] = []
        if isinstance(items, list):
            prefix, rest = items, node.get("additionalItems", _MISSING)
        else:
            prefix_items = node.get("prefixItems")
            if isinstance(prefix_items, list):
                prefix = prefix_items
            rest = items
        for index, item in enumerate(value):
            item_schema = prefix[index] if index < len(prefix) else rest
            if item_schema is not _MISSING:
                self._walk(item_schema, item, f"{path}/{index}", out)
        least = _number(node.get("minItems"))
        if least is not None and len(value) < least:
            out.append((path, f"expected at least {_js_num(least)} items"))
        most = _number(node.get("maxItems"))
        if most is not None and len(value) > most:
            out.append((path, f"expected at most {_js_num(most)} items"))
        if node.get("uniqueItems") is True and not _all_unique(value):
            out.append((path, "expected unique items"))
        if "contains" in node:
            low = _number(node.get("minContains"))
            high = _number(node.get("maxContains"))
            fewest = 1 if low is None else low
            found = sum(1 for item in value if self._ok(node["contains"], item))
            if found < fewest or (high is not None and found > high):
                out.append((path, _contains_message(fewest, high)))

    def _walk_union(
        self,
        branches: list[Any],
        value: object,
        path: str,
        out: list[tuple[str, str]],
        *,
        exactly_one: bool,
    ) -> None:
        matches = sum(1 for branch in branches if self._ok(branch, value))
        if matches == 1 or (not exactly_one and matches > 0):
            return
        if matches > 1:
            out.append((path, "matches more than one alternative"))
            return
        # A tagged union reports the branch its tag selects; otherwise the
        # branch declaring most of an object's properties, then the branch
        # whose first error is deepest.
        tag = self._tag_of(branches)
        if tag is not None and _is_plain_object(value):
            assert isinstance(value, dict)
            key, values = tag
            found = value.get(key, _MISSING)
            index = next(
                (i for i, each in enumerate(values) if _js_strict_equal(each, found)),
                -1,
            )
            if index < 0:
                out.append(
                    (_pointer(path, key), f"expected one of {_list_values(values)}")
                )
            else:
                self._walk(branches[index], value, path, out)
            return
        best: tuple[list[tuple[str, str]], int] | None = None
        for branch in branches:
            errors: list[tuple[str, str]] = []
            self._walk(branch, value, path, errors)
            if not errors:
                continue
            declared = self._declared_keys(branch, value)
            better = best is None or (
                declared > best[1]
                or (
                    declared == best[1]
                    and _utf16_length(errors[0][0]) > _utf16_length(best[0][0][0])
                )
            )
            if better:
                best = (errors, declared)
        if best is None:
            out.append((path, "matches no alternative"))
        else:
            out.extend(best[0])

    def _resolved(self, branch: object) -> object:
        if _is_schema_object(branch) and isinstance(branch.get("$ref"), str):
            return self._validator.target(branch)
        return branch

    def _declared_keys(self, branch: object, value: object) -> int:
        if not _is_plain_object(value):
            return 0
        assert isinstance(value, dict)
        node = self._resolved(branch)
        properties = node.get("properties") if isinstance(node, Mapping) else None
        if not _is_schema_object(properties):
            return 0
        assert isinstance(properties, Mapping)
        return sum(1 for key in value if key in properties)

    def _tag_of(self, branches: list[Any]) -> tuple[str, list[Any]] | None:
        resolved = [self._resolved(branch) for branch in branches]
        first = resolved[0] if resolved else _MISSING
        if not isinstance(first, Mapping) or not _is_schema_object(
            first.get("properties")
        ):
            return None
        for key in _js_keys(first["properties"]):
            values = []
            for node in resolved:
                properties = (
                    node.get("properties") if isinstance(node, Mapping) else None
                )
                tag = properties.get(key) if isinstance(properties, Mapping) else None
                values.append(
                    tag["const"]
                    if isinstance(tag, Mapping) and "const" in tag
                    else _MISSING
                )
            primitive = all(
                each is not _MISSING and not isinstance(each, (dict, list))
                for each in values
            )
            if primitive and len({_memo_key(each) for each in values}) == len(values):
                return key, values
        return None


# pi-schema's number bounds: keyword, whether a value fails it, and the sign
# of the message.
_NUMBER_BOUNDS: tuple[tuple[str, Callable[[float, float], bool], str], ...] = (
    ("minimum", operator.lt, ">="),
    ("maximum", operator.gt, "<="),
    ("exclusiveMinimum", operator.le, ">"),
    ("exclusiveMaximum", operator.ge, "<"),
)


def _pointer(path: str, key: str) -> str:
    return f"{path}/{key.replace('~', '~0').replace('/', '~1')}"


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _type_name(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, list):
        return "array"
    if type(value) is bool:
        return "boolean"
    if _js_is_number(value):
        return "integer" if _is_integer(value) else "number"
    if isinstance(value, str):
        return "string"
    return "object"


def _js_num(number: float) -> str:
    return _js_number_string(number)


def _js_join_item(item: object) -> str:
    """An item of ``Array.prototype.join``: strings as they are."""
    if isinstance(item, str):
        return item
    if item is None:
        return ""
    return js_json(item)


# Enum errors name at most this many allowed values.
_LISTED_VALUES = 20


def _list_values(values: list[Any]) -> str:
    if len(values) <= _LISTED_VALUES:
        return js_json(values)
    listed = js_json(values[:_LISTED_VALUES])
    return f"{listed[:-1]}, ... and {len(values) - _LISTED_VALUES} more]"


def _contains_message(least: float, most: float | None) -> str:
    if most is None:
        noun = "item" if least == 1 else "items"
        return f"expected at least {_js_num(least)} matching {noun}"
    if least == 0:
        noun = "item" if most == 1 else "items"
        return f"expected at most {_js_num(most)} matching {noun}"
    return f"expected between {_js_num(least)} and {_js_num(most)} matching items"


# JavaScript's ``JSON.stringify`` --------------------------------------------

_JS_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}
_JS_STRING_ESCAPED = re.compile('["\\\\\x00-\x1f\ud800-\udfff]')


def _js_string(text: str) -> str:
    def escape(found: re.Match[str]) -> str:
        char = found.group()
        known = _JS_ESCAPES.get(char)
        return known if known is not None else f"\\u{ord(char):04x}"

    return '"' + _JS_STRING_ESCAPED.sub(escape, text) + '"'


def js_json(value: object, *, indent: str | None = None, _level: int = 0) -> str:
    """JavaScript's ``JSON.stringify(value)`` (with ``indent`` as its
    ``space``) of a JSON value: numbers as JavaScript prints them, keys in
    ``Object.keys`` order, lone surrogates escaped."""

    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if _js_is_number(value):
        assert isinstance(value, (int, float))
        return _js_number_string(value) if _is_finite_number(value) else "null"
    if isinstance(value, str):
        return _js_string(value)
    if isinstance(value, list):
        parts = [js_json(item, indent=indent, _level=_level + 1) for item in value]
        return _js_join(parts, "[", "]", indent, _level)
    if isinstance(value, Mapping):
        separator = ": " if indent else ":"
        parts = [
            _js_string(key)
            + separator
            + js_json(value[key], indent=indent, _level=_level + 1)
            for key in _js_keys(value)
        ]
        return _js_join(parts, "{", "}", indent, _level)
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def _js_join(
    parts: list[str], left: str, right: str, indent: str | None, level: int
) -> str:
    if not parts:
        return left + right
    if not indent:
        return left + ",".join(parts) + right
    inner = "\n" + indent * (level + 1)
    return left + inner + ("," + inner).join(parts) + "\n" + indent * level + right
