"""B35: ``api()`` and the short ``codemode`` section (Pi 1.9).

Pi 1.12.0 (145f6b3a) ``packages/codemode/test/discovery.test.ts`` in Python
spelling. Not ported: pending namespaces, which pipy's MCP tools never have
(the bridge's B37).
"""

import time

import pytest

from pipy_harness.native.durable.codemode_api import (
    DEFAULT_INLINE_BUDGET,
    USAGE,
    answer_api,
    codemode_section,
    offered_line,
    script_catalog,
)
from pipy_harness.native.durable.codemode_discovery import (
    CODEMODE_INTERNAL_PREFIX,
    CodemodeNamespace,
    sample_of,
)
from pipy_harness.native.durable.generation_agent import DurableTool
from pipy_harness.native.tools.base import ToolDefinition


def obj(required=(), **properties):
    return {"type": "object", "properties": properties, "required": list(required)}


STR = {"type": "string"}


def tool(name, description=None, schema=None, output=None):
    return DurableTool(
        ToolDefinition(
            name,
            f"{name}." if description is None else description,
            obj() if schema is None else schema,
            output_schema=output,
            schema_mode="foreign",
        )
    )


def space(name, description=None, instructions=None):
    return CodemodeNamespace(name, f"{name}__", description, instructions)


CONTENT = {
    "title": "McpContent",
    **obj(["type"], type={"enum": ["text", "image"]}, text=STR),
}


def mcp_result(structured):
    content = {"type": "array", "items": CONTENT}
    return obj(["content"], content=content, structuredContent=structured)


GITHUB = space("mcp__github", "GitHub", "Repositories are owner/name.")
BILLING = space("billing", "Invoices")
RELEASE = tool(
    "mcp__github__get_release",
    "Get the latest release of a repository. Drafts are left out.",
    obj(["repo"], repo={**STR, "description": "Repository, e.g. octo/cat."}),
    mcp_result(obj(tag=STR, author=obj(login=STR))),
)
ISSUES = tool(
    "mcp__github__list_issues",
    "List issues of a repository.",
    obj(repo=STR, state={"enum": ["open", "closed"]}),
    mcp_result({}),
)
INVOICES = tool(
    "billing__list_invoices",
    "List invoices of an account.\nPages hold 10; pass next_cursor for the next page.",
    obj(["account"], account={**STR, "description": "Account slug"}),
    obj(amount={"type": "integer", "description": "Cents"}),
)
READ = tool("read", "Read a file.", obj(path=STR))
CATALOG = script_catalog([RELEASE, ISSUES, INVOICES, READ], [GITHUB, BILLING])


def api(*args, catalog=CATALOG):
    return answer_api(catalog, args)


def test_a_small_namespace_is_shown_whole_in_any_spelling():
    text = api("GitHub")
    assert text == api("mcp__github") == api("github")
    assert "# mcp__github\n# Repositories are owner/name.\n" in text
    assert "# Get the latest release of a repository. Drafts are left out.\n" in text
    assert (
        'tools.mcp__github__get_release(args: {"repo": str '
        '/* Repository, e.g. octo/cat */}) -> {"content": list[McpContent], '
        '"structuredContent"?: {"tag"?: str, "author"?: {"login"?: str}}}'
    ) in text
    # A titled type is declared once per answer.
    assert text.count("type McpContent = ") == 1
    assert text.startswith(
        'type McpContent = {"type": "text" | "image", "text"?: str}\n\n'
    )


def test_a_large_namespace_is_an_index_of_its_tool_names():
    many = script_catalog(
        [
            tool(f"big__tool_{i}", f"Tool number {i} does a thing. " * 4, obj(id=STR))
            for i in range(300)
        ],
        [space("big")],
    )
    text = api("big", catalog=many)
    assert text.startswith(
        "# big\n# 300 tools, called as tools.big__<name>(args). Signatures, several "
        'names at once: api("tool_0", "tool_1"); search: api({"query": "what you '
        'want to do", "namespace": "big"}).\ntool_0, tool_1, '
    )
    assert "tools.big__tool_7(" in api("tool_7", catalog=many)


@pytest.mark.parametrize("args", [(), ({"tool": "read"},), ([],)])
def test_an_argument_api_cannot_use_says_what_it_takes(args):
    assert api(*args) == USAGE


def test_a_tool_by_name_has_its_whole_text_and_field_notes():
    text = api("billing.list_invoices")
    assert text == api("list_invoices") == api(["list_invoices"])
    assert (
        "# List invoices of an account.\n"
        "# Pages hold 10; pass next_cursor for the next page.\n"
    ) in text
    assert text.endswith('-> {"amount"?: int /* Cents */}')


def test_a_titled_type_never_shows_less_than_a_use_asks_for():
    note = f"The item's name, {'long ' * 40}end."
    item = {"title": "Item", **obj(name={**STR, "description": note})}
    shop = script_catalog([tool("shop_create", "Create an item.", obj(item=item))], [])
    # The search hit shows short notes, the tool by name whole ones.
    text = api({"query": "create item"}, "shop_create", catalog=shop)
    assert f"{note[:-1]} */" in text


def test_a_name_finds_every_tool_it_fits():
    notes = [tool("notes__list"), tool("notes__read")]
    catalog = script_catalog(notes, [space("notes")])
    for name in ("notes.list", "Notes/list", "notes__list", "list"):
        assert api(name, catalog=catalog) == (
            "# notes\n# notes__list.\ntools.notes__list(args: {}) -> str"
        )
    # The full name wins: ``tools.notes.list()`` calls ``notes__list``.
    more = script_catalog([*notes, tool("list")], [space("notes")])
    text = api("notes.list", catalog=more)
    assert "tools.notes__list(" in text and "tools.list(" not in text
    # A bare name that fits tools of several namespaces shows them all.
    both = script_catalog(
        [*notes, tool("books__list")], [space("notes"), space("books")]
    )
    text = api("list", catalog=both)
    assert "tools.notes__list(" in text and "tools.books__list(" in text
    # ``_`` is no separator.
    single = script_catalog([tool("notes_list")], [space("notes")])
    assert '# no namespace or tool named "notes.list"' in api(
        "notes.list", catalog=single
    )


def test_a_search_shows_the_first_hits_as_signatures():
    query = "repository issues release invoices file"
    text = api({"query": query})
    assert text.count("tools.") == 2
    assert f'# best matches for "{query}"' in text
    assert "\nread(path?) - Read a file." in text
    assert '# full signatures: api("<name>")' in text
    assert '"structuredContent"?: {"tag"?: str, "author"?: {…}}' in text
    missing = api("latest release")
    assert '# no namespace or tool named "latest release"; searching instead' in missing
    hit = api({"query": "invoices account", "limit": 1})
    assert "# Pages hold 10; pass next_cursor for the next page." in hit
    assert api({"query": "zebra"}) == '# nothing matches "zebra"'


def test_a_search_within_a_small_namespace_shows_it_whole():
    assert api({"namespace": "billing"}) == api("billing")
    assert api({"query": "invoices", "namespace": "billing"}) == api("billing")
    for asked in ({"query": "x", "namespace": "nope"}, {"namespace": "nope"}):
        assert api(asked) == '# no namespace named "nope"'


@pytest.mark.parametrize(
    ("schema", "shown"),
    [
        ({"type": ["string", "null"]}, "str | None"),
        (
            {"type": "array", "items": {"enum": [1, True, None]}},
            "list[1 | True | None]",
        ),
        ({"allOf": [obj(a=STR), obj(b=STR)]}, '{"a"?: str} & {"b"?: str}'),
        ({"type": "object", "additionalProperties": STR}, "dict[str, str]"),
        ({"type": "object"}, "dict[str, Any]"),
        ({"items": STR}, "list[str]"),
        ({"const": "a */ b"}, '"a */ b"'),
        ({}, "Any"),
        (
            obj(a={**STR, "description": "ends */ here"}),
            '{"a"?: str /* ends *\\/ here */}',
        ),
    ],
)
def test_types_on_one_line(schema, shown):
    catalog = script_catalog([tool("t", "T.", obj(["v"], v=schema))], [])
    assert api("t", catalog=catalog) == f'# T.\ntools.t(args: {{"v": {shown}}}) -> str'


def test_references_are_followed_and_recursion_ends():
    node = obj(["n"], n=STR, next={"$ref": "#/$defs/Node"})
    schema = {**obj(node={"$ref": "#/$defs/Node"}), "$defs": {"Node": node}}
    catalog = script_catalog([tool("t", "T.", schema)], [])
    shown = '{"node"?: {"n": str, "next"?: Any}}'
    assert api("t", catalog=catalog) == f"# T.\ntools.t(args: {shown}) -> str"


def test_internal_tools_are_never_shown():
    hidden = tool(f"{CODEMODE_INTERNAL_PREFIX}models_classify", "Classify a thing.")
    catalog = script_catalog([READ, hidden], [])
    assert api({"query": "thing"}, catalog=catalog) == '# nothing matches "thing"'
    assert codemode_section([hidden], []) is None


# -- the section --------------------------------------------------------------

SECTION_TOOLS = [
    tool("read_notes", "Read notes."),
    *(tool(f"mcp__github__{s}", f"GitHub {s}.") for s in "abc"),
    tool("mcp__docs__search", "Search docs."),
    tool("mcp__docs__long", "Long " * 200),
]
SPACES = [
    space("mcp__github", "GitHub server", "Long usage guide."),
    space("mcp__docs"),
]


def test_the_section_names_tools_and_namespaces():
    assert DEFAULT_INLINE_BUDGET == 0
    assert codemode_section(SECTION_TOOLS, SPACES) == (
        "Tools scripts can call: read_notes\n"
        "Namespaces of tools scripts can call; a namespace is not a tool, "
        'api("<namespace>") shows its tools:\n'
        "- mcp__docs\n- mcp__github: GitHub server"
    )
    assert codemode_section([], []) is None


def test_a_budget_shows_declarations_every_group_first():
    section = codemode_section(SECTION_TOOLS, SPACES, 170) or ""
    assert "### `read_notes`" in section
    assert "Tools scripts can call:" not in section
    assert "- mcp__docs\n\n### `mcp__docs__search`" in section
    assert "### `mcp__docs__long`" not in section
    assert "- mcp__github: GitHub server\n\n### `mcp__github" in section


def test_inline_tools_are_shown_whatever_the_budget():
    section = codemode_section(SECTION_TOOLS, SPACES, inline={"mcp__docs__long"}) or ""
    assert "- mcp__docs\n\n### `mcp__docs__long`" in section
    assert "### `mcp__docs__search`" not in section


def test_long_namespace_descriptions_shrink_and_every_name_stays():
    many = [space(f"ns{i}", "x" * 400) for i in range(100)]
    lines = (codemode_section([], many) or "").split("\n")[1:]
    assert len(lines) == 100 and len("\n".join(lines)) <= 4096
    assert all(line.endswith("x…") for line in lines)


def test_namespaces_sort_as_javascript_locale_compare():
    # ICU root order: case-insensitive first, punctuation before digits
    # before letters (code point order would put ``Zeta`` and ``a1`` first).
    names = ["Zeta", "alpha", "a1", "a_b", "Alpha"]
    lines = (codemode_section([], [space(n) for n in names]) or "").split("\n")[1:]
    assert lines == ["- a_b", "- a1", "- alpha", "- Alpha", "- Zeta"]


def test_a_declaration_costs_utf16_code_units_four_to_a_token():
    # An astral character is two UTF-16 units, as Pi's ``text.length``.
    for description, width in (("a" * 40, 1), ("\U0001f600" * 40, 2)):
        one = tool("one", description)
        text = f"### `one`\n{sample_of(one).strip()}"
        cost = -(-(len(text) + 40 * (width - 1)) // 4)
        assert "### `one`" in (codemode_section([one], [], cost) or "")
        assert codemode_section([one], [], cost - 1) == "Tools scripts can call: one"


def test_the_offered_tools_line_says_what_does_not_return_text():
    result = obj(
        ["content"],
        content={"type": "array"},
        structuredContent={},
        isError={"type": "boolean"},
    )
    shell = obj(["output"], output=STR, exitCode={"type": "number"})
    action = {"oneOf": [obj(["a"], a={"const": "on"}, id=STR), obj(b=STR)]}
    offered = [
        READ,
        tool("bash", output=shell),
        tool("mcp__billing__list", output=result),
        tool("mcp__dev__search", output=result),
        tool("switch", output=action),
        tool("rows", output={"type": "array", "items": STR}),
    ]
    assert offered_line(offered) == (
        "In scripts, the tools you are offered return text, except: "
        '`tools.bash()` return `{"output", "exitCode"?}`; '
        "`tools.mcp__billing__list()`, `tools.mcp__dev__search()` return "
        '`{"content", "structuredContent"?, "isError"?}`; '
        '`tools.switch()` return `{"a": "on", "id"?} | {"b"?}`; '
        "`tools.rows()` return `list[str]`."
    )
    assert offered_line([READ]) is None and offered_line([]) is None
    section = codemode_section([tool("extra")], [], offered=offered[:2]) or ""
    assert section.startswith("In scripts, ")
    assert section.endswith("\nTools scripts can call: extra")


def test_names_that_are_no_identifiers_are_found_bare():
    names = ("1password", "global")
    catalog = script_catalog(
        [tool("mcp__1password__get_item"), tool("mcp__global__import"), tool("class")],
        [space(f"mcp__{name}") for name in names],
    )
    for name in names:
        assert answer_api(catalog, [name]).startswith(f"# mcp__{name}")
    for name in ("1password.get_item", "import", "class", "class_"):
        assert "no namespace or tool" not in answer_api(catalog, [name])


def test_a_namespace_without_callable_tools_says_so():
    catalog = script_catalog([tool("read")], [space("mcp__github")])
    assert answer_api(catalog, ["github"]) == (
        "# mcp__github\n# scripts can call none of its tools"
    )


def test_a_search_after_a_namespace_with_the_same_type_name_still_answers():
    """``Item`` names another type in each namespace, so the second one is
    written out at every use and may no longer fit whole."""

    def item(length):
        field = {"type": "string", "description": "x" * length}
        return {"title": "Item", **obj(["v"], v=field)}

    many = [
        tool(f"b__t{i}", schema=obj(one=item(900), two=item(900))) for i in range(4)
    ]
    shared = item(900)
    for each in many:
        each.definition.input_schema["properties"].update(one=shared, two=shared)
    catalog = script_catalog(
        [tool("a__t", schema=obj(one=item(5))), *many], [space("a"), space("b")]
    )
    shown = answer_api(catalog, ["a", {"query": "t1", "namespace": "b"}])
    assert "tools.b__t1(" in shown


def test_a_repeated_type_is_rendered_once():
    schema = {"type": "string"}
    for _ in range(40):
        schema = {"type": ["object", "object"], "properties": {"a": schema}}
    schema = obj(a=schema)
    started = time.monotonic()
    answer_api(script_catalog([tool("deep", schema=schema)], []), ["deep"])
    sample_of(tool("deep", schema=schema))
    assert time.monotonic() - started < 10
