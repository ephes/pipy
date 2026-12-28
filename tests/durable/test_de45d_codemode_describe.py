"""DE45d: the two ``codemode-describe.test.ts`` cases DE34c left unported.

Pi durable 1.5.0 (pin ``f9a26365``) ``test/codemode-describe.test.ts``:
"keeps the tool description the same for every conversation" and "renders
the section from the conversation's callable tools into the system prompt".
The other three cases of the file are DE34c's
(``test_durable_codemode_discovery``). Python spelling of the description
and the section is DE35 decision 6; Pi's ``constrainedSampling`` grammar
(a JavaScript source grammar) has no Python counterpart, so the native
declaration carries none.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_durable_codemode_tool import Echo, codemode_registry, tool_of
from test_durable_tool_search import DONE, Host, entries, system_messages
from test_tool_boundaries import isolated

from pipy_harness.native.durable.codemode_discovery import CodemodeNamespace
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_EXTENSION,
    CODEMODE_MODELS_TOOL,
    CODEMODE_TOOL,
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    codemode_extension,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage


def test_the_tool_description_is_the_same_for_every_conversation(tmp_path):
    """Pi ``codemodeDescription(models)``: one text per ``models`` choice,
    built from no registered tool; it names the call form and ``api``, and the ``models`` functions only when scripts have them."""
    text = CODEMODE_TOOL.description
    assert "`tools.<name>(args)`" in text
    assert "text(api(...))" in text
    assert "`models`" not in text
    assert "`models`" in CODEMODE_MODELS_TOOL.description
    # Two extensions over different tool sets declare the same text.
    first = codemode_extension(CodemodeToolOptions())
    second = codemode_extension(CodemodeToolOptions(namespaces=()))
    (one,) = first.tools
    (two,) = second.tools
    assert one.definition.description == two.definition.description == text
    assert first.name == CODEMODE_EXTENSION


@pytest.fixture(name="store", params=["memory", "sqlite"])
def store_fixture(request, tmp_path):
    if request.param == "memory":
        return MemoryStorage()
    return open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")


def test_the_section_lists_the_callable_tools_in_the_system_prompt(
    tmp_path, monkeypatch, store
):
    """The first system message of a conversation carries the ``codemode``
    section of its callable tools (Pi 1.9): nothing on tools the model is
    offered anyway and that return their text, one line for a namespace,
    whose tools ``api()`` shows; the tool is declared beside them."""
    isolated(monkeypatch, tmp_path)
    registry = codemode_registry(tmp_path)
    later = replace(tool_of(Echo(tmp_path, "mcp__github__later")), deferred=True)
    registry.install(Extension("tool:later", tools=(later,)))
    session = Session(store)
    try:
        host = Host(session, tmp_path, [DONE], registry)
        cid = host.create()
        host.submit(cid)
        (system, *_) = system_messages(entries(session, cid))
    finally:
        session.close(timeout=10)
    section = dict(system.sections)["codemode"]
    assert section is not None
    assert section == (
        "<codemode>\nNamespaces of tools scripts can call; a namespace is not a "
        'tool, api("<namespace>") shows its tools:\n- github: GitHub tools\n'
        "</codemode>"
    )
    assert CODEMODE_TOOL_NAME in [tool.name for tool in system.tools_added]


def test_a_namespace_without_a_callable_tool_is_not_in_the_section(tmp_path):
    """An agent may enable only some tools; the section then names only what
    its scripts can call. A deferred tool counts: ``api()`` finds it."""
    spaces = tuple(CodemodeNamespace(f"mcp__{n}", f"mcp__{n}__") for n in "abc")
    options = CodemodeToolOptions(namespaces=spaces)
    ((section,), names) = codemode_extension(options).sections, ("a", "b")
    first, second = (tool_of(Echo(tmp_path, f"mcp__{n}__echo")) for n in names)
    agent = SimpleNamespace(
        callable=(first, replace(second, deferred=True)), tools=(), extensions=()
    )
    text = asyncio.run(section.render(SimpleNamespace(agent=agent)))
    assert [each in text for each in ("mcp__a", "mcp__b", "mcp__c")] == [
        True,
        True,
        False,
    ]
