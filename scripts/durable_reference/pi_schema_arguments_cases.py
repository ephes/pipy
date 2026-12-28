"""The DE45c-R3 tool argument cases (``tests/fixtures/durable/pi-schema-arguments-v1.expected.json``).

Prints the case list as JSON; ``pi_schema_arguments_capture.mts`` runs Pi
1.12.0's ``validateToolArguments`` (arguments) and the durable Harness's
``structuredOutputError`` (structured output) over it and adds the expected
values:

    python -I scripts/durable_reference/pi_schema_arguments_cases.py > cases.json
    node scripts/durable_reference/pi_schema_arguments_capture.mts <pi checkout> cases.json

The first cases are the pinned tool cases' arguments (``harness-tools``,
``harness-tool-hooks``, ``harness-nested-tools``, ``tool-args-typebox``,
``harness-structured-output``), then each coercion pass and each error
message pi-schema has for the keywords the native validator enforces.
"""

import json
import sys

ECHO = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}
TYPEBOX = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "offset": {"type": "integer"},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["path", "tags"],
}
PRIMITIVES = {
    "type": "object",
    "properties": {
        "n": {"type": "number"},
        "i": {"type": "integer"},
        "b": {"type": "boolean"},
        "z": {"type": "null"},
        "s": {"type": "string"},
    },
    "additionalProperties": False,
}
LITERALS = {
    "type": "object",
    "properties": {
        "limit": {"type": ["integer", "null"]},
        "mode": {"enum": ["fast", "slow"]},
        "flag": {"const": True},
        "level": {"enum": [1, 2, 3]},
        "note": {"type": "string"},
    },
}
UNIONS = {
    "type": "object",
    "properties": {
        "v": {
            "anyOf": [
                {"type": "number"},
                {"type": "array", "items": {"type": "string"}},
            ]
        },
        "w": {"oneOf": [{"type": "integer"}, {"type": "boolean"}]},
        "u": {"anyOf": [{"type": "integer"}, {"type": "integer", "minimum": 0}]},
    },
}
REFS = {
    "$defs": {
        "pt": {
            "type": "object",
            "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
            "required": ["x", "y"],
        }
    },
    "type": "object",
    "properties": {
        "p": {"$ref": "#/$defs/pt"},
        "ps": {"type": "array", "items": {"$ref": "#/$defs/pt"}},
    },
}
DRAFT7 = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "definitions": {"n": {"type": "integer"}},
    "type": "object",
    "properties": {"a": {"$ref": "#/definitions/n", "type": "string"}},
}
EDITS = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "oldText": {"type": "string"},
                    "newText": {"type": "string"},
                },
                "required": ["oldText", "newText"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["path", "edits"],
    "additionalProperties": False,
}
BOUNDS = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "minLength": 2,
            "maxLength": 5,
            "pattern": "^[a-z]+$",
        },
        "n": {"type": "number", "minimum": 1, "maximum": 10, "multipleOf": 0.5},
        "ex": {"type": "integer", "exclusiveMinimum": 0, "exclusiveMaximum": 5},
        "list": {"type": "array", "minItems": 1, "maxItems": 2, "uniqueItems": True},
        "has": {"type": "array", "contains": {"type": "string"}},
        "few": {
            "type": "array",
            "contains": {"type": "string"},
            "minContains": 2,
            "maxContains": 3,
        },
        "big": {"enum": list(range(25))},
        "c": {"const": {"a": 1}},
    },
    "additionalProperties": False,
    "minProperties": 1,
}
OBJECTS = {
    "type": "object",
    "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
    "patternProperties": {"^x_": {"type": "integer"}},
    "additionalProperties": {"type": "boolean"},
    "propertyNames": {"maxLength": 6},
    "maxProperties": 3,
    "dependentRequired": {"a": ["b"]},
}
TAGGED = {
    "type": "object",
    "properties": {
        "shape": {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {
                        "kind": {"const": "circle"},
                        "r": {"type": "number"},
                    },
                    "required": ["kind", "r"],
                },
                {
                    "type": "object",
                    "properties": {
                        "kind": {"const": "square"},
                        "side": {"type": "number"},
                    },
                    "required": ["kind", "side"],
                },
            ]
        },
        "either": {
            "anyOf": [
                {
                    "type": "object",
                    "properties": {"a": {"type": "string"}},
                    "required": ["a"],
                },
                {
                    "type": "object",
                    "properties": {"b": {"type": "string"}, "c": {"type": "string"}},
                    "required": ["b", "c"],
                },
            ]
        },
        "both": {"oneOf": [{"type": "number"}, {"type": "integer"}]},
    },
}
LOGIC = {
    "type": "object",
    "properties": {
        "n": {"not": {"type": "string"}},
        "cond": {
            "if": {"type": "number"},
            "then": {"minimum": 0},
            "else": {"type": "string"},
        },
        "all": {"allOf": [{"type": "string"}, {"minLength": 3}]},
        "never": False,
        "tuple": {
            "type": "array",
            "prefixItems": [{"type": "integer"}, {"type": "string"}],
            "items": False,
        },
    },
}
FORMATS = {
    "type": "object",
    "properties": {
        "email": {"type": "string", "format": "email"},
        "date": {"type": "string", "format": "date"},
        "uuid": {"type": "string", "format": "uuid"},
    },
}
COUNT = {
    "type": "object",
    "properties": {"count": {"type": "number"}},
    "required": ["count"],
    "additionalProperties": False,
}
ANCHORED = {
    "type": "object",
    "properties": {"x": {"$ref": "#text"}},
    "$defs": {"t": {"$anchor": "text", "type": "string"}},
}
DANGLING_IF = {
    "type": "object",
    "properties": {
        "x": {"if": {"$ref": "#/$defs/missing"}, "else": {"type": "number"}}
    },
}
DANGLING_FORMAT = {
    "type": "object",
    "properties": {
        "x": {"if": {"$ref": "#missing", "format": "hostname"}, "else": False}
    },
}
BIG = {
    "type": "object",
    "properties": {"x": {"type": "integer"}},
    "additionalProperties": False,
}
INDEXED = {
    "type": "object",
    "properties": {
        "10": {"type": "integer"},
        "2": {"type": "integer"},
        "b": {"type": "integer"},
    },
}


def arguments(name, tool, schema, value):
    return {
        "name": name,
        "kind": "arguments",
        "tool": tool,
        "schema": schema,
        "value": value,
    }


def structured(name, schema, value):
    return {
        "name": name,
        "kind": "structured",
        "tool": "wrong",
        "schema": schema,
        "value": value,
    }


cases = [
    # The pinned cases: harness-tools "validates arguments before and after beforeTool".
    arguments("pinned: a number for a string is coerced", "echo", ECHO, {"text": 1}),
    arguments(
        "pinned: an object for a string is invalid",
        "echo",
        ECHO,
        {"text": {"not": "a string"}},
    ),
    arguments("pinned: the hook's replacement", "echo", ECHO, {"text": "x!"}),
    # tool-args-typebox: TypeBox's shapes; missing tags is invalid_arguments (DE24e2b).
    arguments(
        "typebox: valid", "read", TYPEBOX, {"path": "a", "offset": 2, "tags": ["t"]}
    ),
    arguments("typebox: missing tags", "read", TYPEBOX, {"path": "a"}),
    arguments(
        "typebox: a single tag is wrapped", "read", TYPEBOX, {"path": "a", "tags": "x"}
    ),
    arguments(
        "typebox: numeric tags", "read", TYPEBOX, {"path": "a", "tags": [1, 2.5, True]}
    ),
    arguments(
        "typebox: a numeric string offset",
        "read",
        TYPEBOX,
        {"path": "a", "offset": "3", "tags": []},
    ),
    arguments(
        "typebox: a fractional offset is truncated",
        "read",
        TYPEBOX,
        {"path": "a", "offset": "3.7", "tags": []},
    ),
    arguments(
        "typebox: a null optional is dropped",
        "read",
        TYPEBOX,
        {"path": "a", "offset": None, "tags": []},
    ),
    arguments(
        "typebox: a null required array", "read", TYPEBOX, {"path": "a", "tags": None}
    ),
    arguments(
        "typebox: a word offset",
        "read",
        TYPEBOX,
        {"path": "a", "offset": "x", "tags": []},
    ),
    arguments("typebox: nothing", "read", TYPEBOX, {}),
    arguments(
        "typebox: undeclared properties stay",
        "read",
        TYPEBOX,
        {"path": "a", "tags": [], "extra": 1},
    ),
    # echo: closed object (pi-schema's obj()).
    arguments("echo: nothing", "echo", ECHO, {}),
    arguments("echo: an unknown field", "echo", ECHO, {"text": "x", "extra": 1}),
    arguments("echo: null for a required string", "echo", ECHO, {"text": None}),
    arguments("echo: true", "echo", ECHO, {"text": True}),
    arguments("echo: a fraction", "echo", ECHO, {"text": 1.5}),
    arguments("echo: a whole float", "echo", ECHO, {"text": 12.0}),
    arguments("echo: a large number", "echo", ECHO, {"text": 1e21}),
    arguments("echo: a small number", "echo", ECHO, {"text": 1e-7}),
    arguments("echo: an array", "echo", ECHO, {"text": [1]}),
    arguments(
        "echo: JavaScript key order", "echo", ECHO, {"text": 5, "10": 1, "2": 2, "b": 3}
    ),
    arguments(
        "echo: unicode in the received arguments",
        "echo",
        ECHO,
        {"text": {"ü": ' \u0001"\\/'}},
    ),
    arguments(
        "echo: nested received arguments",
        "echo",
        ECHO,
        {"text": [[], {}, [1, {"a": [None]}]]},
    ),
    # Pass 2 and pass 3 conversions of primitives.
    arguments("number: numeric string", "prim", PRIMITIVES, {"n": "42"}),
    arguments("number: exponent", "prim", PRIMITIVES, {"n": "4.2e1"}),
    arguments("number: spaces", "prim", PRIMITIVES, {"n": " 7 "}),
    arguments("number: empty string", "prim", PRIMITIVES, {"n": ""}),
    arguments("number: hex", "prim", PRIMITIVES, {"n": "0x10"}),
    arguments("number: TRUE", "prim", PRIMITIVES, {"n": "TRUE"}),
    arguments("number: bigint spelling", "prim", PRIMITIVES, {"n": "12n"}),
    arguments("number: word", "prim", PRIMITIVES, {"n": "abc"}),
    arguments("number: boolean", "prim", PRIMITIVES, {"n": True}),
    arguments("number: null", "prim", PRIMITIVES, {"n": None}),
    arguments("number: Infinity", "prim", PRIMITIVES, {"n": "Infinity"}),
    arguments("integer: fraction string", "prim", PRIMITIVES, {"i": "3.5"}),
    arguments("integer: fraction", "prim", PRIMITIVES, {"i": 3.5}),
    arguments("integer: bigint spelling", "prim", PRIMITIVES, {"i": "12n"}),
    arguments("integer: exponent", "prim", PRIMITIVES, {"i": "1e3"}),
    arguments("integer: negative fraction", "prim", PRIMITIVES, {"i": "-2.9"}),
    arguments("boolean: TRUE", "prim", PRIMITIVES, {"b": "TRUE"}),
    arguments("boolean: one", "prim", PRIMITIVES, {"b": "1"}),
    arguments("boolean: zero", "prim", PRIMITIVES, {"b": 0}),
    arguments("boolean: yes", "prim", PRIMITIVES, {"b": "yes"}),
    arguments("boolean: two", "prim", PRIMITIVES, {"b": 2}),
    arguments("null: empty", "prim", PRIMITIVES, {"z": ""}),
    arguments("null: NULL", "prim", PRIMITIVES, {"z": "NULL"}),
    arguments("null: zero", "prim", PRIMITIVES, {"z": 0}),
    arguments("null: false", "prim", PRIMITIVES, {"z": False}),
    arguments("null: word", "prim", PRIMITIVES, {"z": "x"}),
    arguments("string: false", "prim", PRIMITIVES, {"s": False}),
    arguments("string: object", "prim", PRIMITIVES, {"s": {}}),
    arguments(
        "several at once",
        "prim",
        PRIMITIVES,
        {"n": "x", "i": "y", "b": "z", "s": [], "q": 1},
    ),
    # Literals, type lists and enums.
    arguments("type list: null stays", "lit", LITERALS, {"limit": None}),
    arguments("type list: numeric string", "lit", LITERALS, {"limit": "5"}),
    arguments("type list: empty string", "lit", LITERALS, {"limit": ""}),
    arguments("type list: word", "lit", LITERALS, {"limit": "many"}),
    arguments("enum: other case", "lit", LITERALS, {"mode": "FAST"}),
    arguments("enum: numeric string", "lit", LITERALS, {"level": "2"}),
    arguments("enum: outside", "lit", LITERALS, {"level": 7}),
    arguments("const: string true", "lit", LITERALS, {"flag": "true"}),
    arguments("const: yes", "lit", LITERALS, {"flag": "yes"}),
    arguments(
        "optional null string is dropped",
        "lit",
        LITERALS,
        {"note": None, "mode": "fast"},
    ),
    # Unions.
    arguments("anyOf: numeric string", "union", UNIONS, {"v": "5"}),
    arguments("anyOf: word wraps", "union", UNIONS, {"v": "a"}),
    arguments("oneOf: numeric string", "union", UNIONS, {"w": "1"}),
    arguments("oneOf: true", "union", UNIONS, {"w": "true"}),
    arguments("oneOf: word", "union", UNIONS, {"w": "x"}),
    arguments("oneOf: both match", "tagged", TAGGED, {"both": 3}),
    arguments("anyOf: overlapping branches", "union", UNIONS, {"u": "-1"}),
    # References.
    arguments("ref: coerced members", "ref", REFS, {"p": {"x": "1", "y": "2"}}),
    arguments("ref: a single item is wrapped", "ref", REFS, {"ps": {"x": 1, "y": 2}}),
    arguments("ref: missing member", "ref", REFS, {"p": {"x": 1}}),
    arguments(
        "ref: wrong item", "ref", REFS, {"ps": [{"x": 1, "y": 2}, {"x": "a", "y": 2}]}
    ),
    arguments("draft 7: a $ref replaces its siblings", "d7", DRAFT7, {"a": "3"}),
    arguments("draft 7: an invalid reference value", "d7", DRAFT7, {"a": "x"}),
    # Arrays of objects (the edit tool's shape).
    arguments(
        "edits: missing newText",
        "edit",
        EDITS,
        {"path": "f", "edits": [{"oldText": "a"}]},
    ),
    arguments(
        "edits: one edit is wrapped",
        "edit",
        EDITS,
        {"path": "f", "edits": {"oldText": "a", "newText": "b"}},
    ),
    arguments(
        "edits: numbers",
        "edit",
        EDITS,
        {"path": "f", "edits": [{"oldText": 1, "newText": 2}]},
    ),
    arguments(
        "edits: unknown field",
        "edit",
        EDITS,
        {"path": "f", "edits": [{"oldText": "a", "newText": "b", "x/y~": 1}]},
    ),
    arguments("edits: no edits", "edit", EDITS, {"path": "f"}),
    # Bounds: every message.
    arguments("bounds: short and not lowercase", "bounds", BOUNDS, {"name": "A"}),
    arguments("bounds: long", "bounds", BOUNDS, {"name": "abcdefg"}),
    arguments("bounds: below minimum", "bounds", BOUNDS, {"n": "0"}),
    arguments(
        "bounds: above maximum and not a multiple", "bounds", BOUNDS, {"n": 10.3}
    ),
    arguments("bounds: exclusive minimum", "bounds", BOUNDS, {"ex": 0}),
    arguments("bounds: exclusive maximum", "bounds", BOUNDS, {"ex": 5}),
    arguments("bounds: too few items", "bounds", BOUNDS, {"list": []}),
    arguments(
        "bounds: too many and repeated items", "bounds", BOUNDS, {"list": [1, 1, 1]}
    ),
    arguments("bounds: contains", "bounds", BOUNDS, {"has": [1]}),
    arguments("bounds: minContains", "bounds", BOUNDS, {"few": ["a", 1]}),
    arguments("bounds: maxContains", "bounds", BOUNDS, {"few": ["a", "b", "c", "d"]}),
    arguments("bounds: a long enum", "bounds", BOUNDS, {"big": 30}),
    arguments("bounds: const object", "bounds", BOUNDS, {"c": {"a": 2}}),
    arguments("bounds: no properties", "bounds", BOUNDS, {}),
    # Object keywords.
    arguments("objects: dependent required", "obj", OBJECTS, {"a": "x"}),
    arguments("objects: pattern property coerced", "obj", OBJECTS, {"x_1": "5"}),
    arguments("objects: additional property coerced", "obj", OBJECTS, {"zz": "true"}),
    arguments("objects: property name", "obj", OBJECTS, {"longname": True}),
    arguments(
        "objects: too many", "obj", OBJECTS, {"a": "x", "b": 1, "c": True, "d": False}
    ),
    arguments("objects: pattern property invalid", "obj", OBJECTS, {"x_2": "five"}),
    # Tagged unions and blame.
    arguments(
        "tagged: missing member", "tagged", TAGGED, {"shape": {"kind": "circle"}}
    ),
    arguments("tagged: unknown tag", "tagged", TAGGED, {"shape": {"kind": "tri"}}),
    arguments(
        "tagged: coerced member",
        "tagged",
        TAGGED,
        {"shape": {"kind": "square", "side": "2"}},
    ),
    arguments(
        "blame: the branch declaring most keys",
        "tagged",
        TAGGED,
        {"either": {"b": "x"}},
    ),
    arguments("blame: no branch fits a string", "tagged", TAGGED, {"either": "s"}),
    # not, if/then/else, allOf, false, tuples.
    arguments("not", "logic", LOGIC, {"n": "s"}),
    arguments("if then", "logic", LOGIC, {"cond": -1}),
    arguments("if else", "logic", LOGIC, {"cond": True}),
    arguments("allOf", "logic", LOGIC, {"all": "ab"}),
    arguments("false schema", "logic", LOGIC, {"never": 1}),
    arguments("tuple: coerced and extra item", "logic", LOGIC, {"tuple": ["1", 2, 3]}),
    # Formats.
    arguments("format: email", "fmt", FORMATS, {"email": "nope"}),
    arguments("format: date", "fmt", FORMATS, {"date": "2020-13-01"}),
    arguments("format: uuid", "fmt", FORMATS, {"uuid": "123"}),
    arguments(
        "format: valid", "fmt", FORMATS, {"email": "a@b.co", "date": "2020-02-29"}
    ),
    # harness-structured-output: the first error of a value that breaks the output schema.
    structured("structured: wrong type", COUNT, {"count": "3"}),
    structured("structured: missing", COUNT, {}),
    structured("structured: not an object", COUNT, "x"),
    structured("structured: unknown field", COUNT, {"count": 1, "more": 2}),
    structured("structured: valid", COUNT, {"count": 1}),
    structured(
        "structured: nested path",
        EDITS,
        {"path": "f", "edits": [{"oldText": "a", "newText": 1}]},
    ),
    structured("structured: not coerced", PRIMITIVES, {"n": "42"}),
    # References: a named anchor, and a dangling `$ref` under `if`.
    arguments("ref: anchor accepted", "refs", ANCHORED, {"x": "hi"}),
    arguments("ref: anchor refused", "refs", ANCHORED, {"x": [1]}),
    arguments("ref: dangling if takes else", "refs", DANGLING_IF, {"x": "a"}),
    arguments("ref: dangling if, else holds", "refs", DANGLING_IF, {"x": 2}),
    arguments(
        "ref: dangling if beside an unchecked format",
        "refs",
        DANGLING_FORMAT,
        {"x": "example.com"},
    ),
    structured("structured: anchor", ANCHORED, {"x": "hi"}),
    structured("structured: dangling if", DANGLING_IF, {"x": "a"}),
    # Decimal text beyond any safe integer: no coercion, one error.
    arguments("bigint text: long", "big", BIG, {"x": "1" * 4400 + "n"}),
    arguments("bigint text: long decimal", "big", BIG, {"x": "1" * 4400}),
    arguments("key: long decimal", "big", BIG, {"1" * 4400: 1, "x": 1}),
    # Array-index property names in Object.keys order.
    arguments("keys: index order", "order", INDEXED, {"10": "a", "2": "b", "b": "c"}),
    structured("structured: index order", INDEXED, {"10": "a", "2": "b"}),
]

json.dump(cases, sys.stdout, indent=1, ensure_ascii=False)
sys.stdout.write("\n")
