"""DE20b: named system sections and tool deltas (Pi ``harness/prompt.ts``).

Ports Pi 1.5 ``test/harness-prompt.test.ts`` (pin ``f9a26365``): every plan is
appended through a Session and read back through the derived context, whose
replay must then yield the desired sections and tools in order. Plans run
over Memory, SQLite and SQLite after reopen.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest

from pipy_harness.native.agent import AgentUserMessage, ProductContent
from pipy_harness.native.agent.messages import (
    AgentSystemMessage,
    AgentToolDeclaration,
)
from pipy_harness.native.agent.system_messages import current_tools
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.context import read_context, read_session_context
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.prompt import (
    PromptInput,
    PromptSection,
    plan_system_entry,
    render_sections,
    replay_sections,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage


class Conversation:
    def __init__(
        self,
        session: Session,
        storage: Any,
        reads: list[tuple[int, int]] | None = None,
    ) -> None:
        self.session = session
        self.storage = storage
        self.cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        # (conversation, tail) of every planned view, for the reopen leg.
        self.reads: list[tuple[int, int]] = [] if reads is None else reads

    def append(self, draft: dict[str, Any]) -> int:
        return self.session.commit(lambda tx: tx.append_entry(self.cid, draft)).id

    def context(self) -> Any:
        return read_session_context(self.session, self.cid)

    def shown(self) -> dict[str, str]:
        return replay_sections(self.context().messages)

    def offered(self) -> list[str]:
        return [tool.name for tool in current_tools(self.context().messages)]

    def plan(
        self, desired: dict[str, str], tools: tuple[AgentToolDeclaration, ...] = ()
    ) -> list[dict[str, Any]]:
        draft = plan_system_entry(self.context(), desired, tools)
        drafts = [] if draft is None else [draft]
        for each in drafts:
            self.append(each)
        view = self.context()
        assert replay_sections(view.messages) == desired
        assert {tool.name: tool for tool in current_tools(view.messages)} == {
            tool.name: tool for tool in tools
        }
        if view.entries:
            self.reads.append((self.cid, view.entries[-1].id))
        return drafts

    def last_system_id(self) -> int:
        view = self.context()
        return [e.id for e in view.entries if e.to_tree()["kind"] == "pi.system"][-1]

    def marker(self, head: int | str) -> int:
        return self.append(
            {
                "kind": "summary",
                "head": head,
                "model": [encode_canonical(AgentUserMessage(ProductContent("s")))],
            }
        )


def message(draft: dict[str, Any]) -> AgentSystemMessage:
    assert draft["kind"] == "pi.system"
    (tree,) = draft["model"]
    result = decode_canonical(tree)
    assert type(result) is AgentSystemMessage
    return result


def summarize(drafts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pi ``apply``: each draft's sections and omitted targets."""

    result = []
    for draft in drafts:
        system = message(draft)
        assert system.content.value == ""
        item: dict[str, Any] = {"sections": dict(system.sections)}
        if "edits" in draft:
            assert all(edit["action"] == "omit" for edit in draft["edits"])
            item["omit"] = [edit["target"] for edit in draft["edits"]]
        result.append(item)
    return result


def tool_changes(drafts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pi ``applyTools``: each draft's removed, added and section changes."""

    result = []
    for draft in drafts:
        system = message(draft)
        item: dict[str, Any] = {}
        if system.tools_removed:
            item["removed"] = list(system.tools_removed)
        if system.tools_added:
            item["added"] = [tool.name for tool in system.tools_added]
        if system.sections:
            item["sections"] = dict(system.sections)
        result.append(item)
    return result


@pytest.fixture(params=["memory", "sqlite", "sqlite-reopen"])
def conversation(
    request: pytest.FixtureRequest, tmp_path: Path
) -> Iterator[Conversation]:
    kind = request.param
    path = tmp_path / "prompt.sqlite"
    storage = (
        MemoryStorage()
        if kind == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    session = Session(storage)
    chat = Conversation(session, storage)
    expected = []
    try:
        yield chat
        expected = [read_context(storage, cid, at) for cid, at in chat.reads]
    finally:
        session.close()
        if kind != "memory":
            storage.close()
    if kind == "sqlite-reopen":
        with closing(open_sqlite_storage(str(path), mode="open")) as reopened:
            again = [read_context(reopened, cid, at) for cid, at in chat.reads]
        assert [[encode_canonical(m) for m in view.messages] for view in again] == [
            [encode_canonical(m) for m in view.messages] for view in expected
        ]


def system(**sections: str | None) -> AgentSystemMessage:
    return AgentSystemMessage(sections=tuple(sections.items()))


def test_replay_sets_in_place_deletes_on_none_and_appends_readditions() -> None:
    shown = replay_sections(
        [
            system(a="1", b="2", c="3"),
            AgentUserMessage(ProductContent("x")),
            system(b="20", a=None),
            system(a="10"),
        ]
    )
    assert list(shown.items()) == [("b", "20"), ("c", "3"), ("a", "10")]


def test_minimal_value_patches_removals_and_additions(
    conversation: Conversation,
) -> None:
    c = conversation
    assert summarize(c.plan({"a": "1", "b": "2", "c": "3"})) == [
        {"sections": {"a": "1", "b": "2", "c": "3"}}
    ]
    assert summarize(c.plan({"a": "1", "b": "20", "c": "3", "d": "4"})) == [
        {"sections": {"b": "20", "d": "4"}}
    ]
    assert summarize(c.plan({"a": "1", "c": "3", "d": "4"})) == [
        {"sections": {"b": None}}
    ]
    assert summarize(c.plan({"a": "1", "c": "3", "d": "4"})) == []
    assert summarize(c.plan({})) == [{"sections": {"a": None, "c": None, "d": None}}]


def test_an_order_alone_sends_nothing_and_a_section_that_returns_comes_last(
    conversation: Conversation,
) -> None:
    """Pi 1.9: a shown section keeps its place until the next baseline."""
    c = conversation
    c.plan({"a": "1", "b": "2"})
    assert c.plan({"b": "2", "a": "1"}) == []
    assert summarize(c.plan({"b": "2", "n": "9", "a": "10"})) == [
        {"sections": {"a": "10", "n": "9"}}
    ]
    assert list(c.shown()) == ["a", "b", "n"]
    assert summarize(c.plan({"b": "2", "a": "10"})) == [{"sections": {"n": None}}]
    assert summarize(c.plan({"a": "10"})) == [{"sections": {"b": None}}]
    assert summarize(c.plan({"b": "2", "a": "10"})) == [{"sections": {"b": "2"}}]
    assert list(c.shown()) == ["a", "b"]
    # The baseline after a head marker has the desired order.
    c.marker("self")
    assert summarize(c.plan({"b": "2", "a": "10"})) == [
        {"sections": {"b": "2", "a": "10"}}
    ]
    assert list(c.shown()) == ["b", "a"]


def test_rebaseline_after_a_head_omits_retained_deltas_on_both_sides(
    conversation: Conversation,
) -> None:
    c = conversation
    c.plan({"a": "1", "b": "2"})
    c.append(
        {
            "kind": "pi.user",
            "model": [encode_canonical(AgentUserMessage(ProductContent("hi")))],
        }
    )
    c.plan({"a": "1", "b": "20"})
    delta = c.last_system_id()
    # The head keeps the delta but cuts its baseline: replay shows only `b`.
    c.marker(delta)
    assert summarize(c.plan({"a": "1", "b": "20"})) == [
        {"sections": {"a": "1", "b": "20"}, "omit": [delta]}
    ]
    baseline = c.last_system_id()
    assert summarize(c.plan({"a": "1", "b": "21"})) == [{"sections": {"b": "21"}}]
    after = c.last_system_id()
    # A second marker keeps deltas from both sides of the first one.
    c.marker(delta)
    assert summarize(c.plan({"a": "1", "b": "21"})) == [
        {"sections": {"a": "1", "b": "21"}, "omit": [delta, baseline, after]}
    ]


def test_a_complete_post_head_baseline_even_when_replay_matches(
    conversation: Conversation,
) -> None:
    c = conversation
    c.plan({"a": "1"})
    baseline = c.last_system_id()
    c.marker(baseline)
    assert summarize(c.plan({"a": "1"})) == [
        {"sections": {"a": "1"}, "omit": [baseline]}
    ]
    c.marker("self")
    assert summarize(c.plan({})) == [{"sections": {}}]
    assert summarize(c.plan({})) == []


def declaration(name: str, description: str | None = None) -> AgentToolDeclaration:
    return AgentToolDeclaration(
        name,
        name if description is None else description,
        json.dumps({"type": "object", "properties": {}}, separators=(",", ":")),
    )


def test_tool_adds_removals_and_replacements(
    conversation: Conversation,
) -> None:
    c = conversation
    a, b, cc = declaration("a"), declaration("b"), declaration("c")
    assert tool_changes(c.plan({}, (a, b))) == [{"added": ["a", "b"]}]
    assert tool_changes(c.plan({}, (a, b))) == []
    assert tool_changes(c.plan({}, (a, b, cc))) == [{"added": ["c"]}]
    assert tool_changes(c.plan({}, (a, cc))) == [{"removed": ["b"]}]
    # A changed declaration at the end is removed and re-added in place.
    c2 = declaration("c", "changed")
    assert tool_changes(c.plan({}, (a, c2))) == [{"removed": ["c"], "added": ["c"]}]
    # A changed declaration in the middle moves to the end; the others stay.
    a2 = declaration("a", "changed")
    assert tool_changes(c.plan({}, (a2, c2))) == [{"removed": ["a"], "added": ["a"]}]
    assert c.offered() == ["c", "a"]
    # Another order alone sends nothing (Pi 1.9).
    assert c.plan({}, (a2, c2)) == c.plan({}, (c2, a2)) == []
    # A new tool before the shown ones is added after them.
    assert tool_changes(c.plan({}, (b, a2, c2))) == [{"added": ["b"]}]
    assert c.offered() == ["c", "a", "b"]
    assert tool_changes(c.plan({}, ())) == [{"removed": ["c", "a", "b"]}]


def test_tool_changes_ride_on_the_section_entry_and_redeclare_after_a_head(
    conversation: Conversation,
) -> None:
    c = conversation
    a, b = declaration("a"), declaration("b")
    assert tool_changes(c.plan({"x": "1", "y": "2"}, (a,))) == [
        {"added": ["a"], "sections": {"x": "1", "y": "2"}}
    ]
    assert tool_changes(c.plan({"y": "20", "x": "1"}, (b, a))) == [
        {"added": ["b"], "sections": {"y": "20"}}
    ]
    c.marker("self")
    assert tool_changes(c.plan({"y": "2", "x": "1"}, (a, b))) == [
        {"added": ["a", "b"], "sections": {"y": "2", "x": "1"}}
    ]


def test_duplicate_tool_names_refuse() -> None:
    from pipy_harness.native.durable.context import EMPTY_VIEW

    with pytest.raises(ValueError, match="unique"):
        plan_system_entry(EMPTY_VIEW, {}, (declaration("a"), declaration("a")))


def test_render_sections_in_order_with_tags_omissions_and_failures() -> None:
    reported: list[str] = []
    prompt = PromptInput(1, None, None, {"kept": "old kept"}, cast(Any, None))
    seen: list[PromptInput] = []

    def text(value: str | None) -> Any:
        async def render(given: PromptInput) -> str | None:
            seen.append(given)
            return value

        return render

    async def fail(_prompt: PromptInput) -> str | None:
        raise RuntimeError("boom")

    sections = [
        PromptSection("tagged", text("body")),
        PromptSection("plain", text("raw"), tag=False),
        PromptSection("omitted", text(None)),
        PromptSection("kept", fail),
        PromptSection("lost", fail),
    ]
    desired = asyncio.run(
        render_sections(
            sections,
            prompt,
            {"kept": "old kept", "plain": "old"},
            lambda error, section: reported.append(f"{section.key}:{error}"),
            lambda: False,
        )
    )
    assert list(desired.items()) == [
        ("tagged", "<tagged>\nbody\n</tagged>"),
        ("plain", "raw"),
        ("kept", "old kept"),
    ]
    assert reported == ["kept:boom", "lost:boom"]
    # Every section renders with the preparation's one prompt input.
    assert seen == [prompt] * 3 and all(given is prompt for given in seen)


def test_render_sections_propagate_errors_after_cancellation() -> None:
    async def fail(_prompt: PromptInput) -> str | None:
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        asyncio.run(
            render_sections(
                [PromptSection("a", fail)],
                PromptInput(1, None, None, {"a": "x"}, cast(Any, None)),
                {"a": "x"},
                lambda error, section: None,
                lambda: True,
            )
        )


def test_a_post_head_baseline_omits_only_pi_system_entries_as_in_pi(
    conversation: Conversation,
) -> None:
    """Pi parity boundary: other kinds' system state survives the baseline.

    Pi ``planSystemEntry`` omits only ``pi.system`` entries. A host entry's
    section and tool, removed by a retained ``pi.system`` delta, come back
    once the baseline omits that delta; replay then differs from the desired
    state. Native keeps Pi's plan (DE20 owner question).
    """

    c = conversation
    host = c.append(
        {
            "kind": "host.system",
            "model": [
                encode_canonical(
                    AgentSystemMessage(
                        sections=(("x", "host"),), tools_added=(declaration("t"),)
                    )
                )
            ],
        }
    )
    c.append(
        {
            "kind": "pi.system",
            "model": [
                encode_canonical(
                    AgentSystemMessage(sections=(("x", None),), tools_removed=("t",))
                )
            ],
        }
    )
    c.marker(host)
    view = c.context()
    assert replay_sections(view.messages) == {}
    draft = plan_system_entry(view, {}, ())
    assert draft is not None
    assert summarize([draft])[0]["omit"] == [view.entries[-1].id]
    c.session.commit(lambda tx: tx.append_entry(c.cid, draft))
    after = c.context()
    c.reads.append((c.cid, after.entries[-1].id))
    assert replay_sections(after.messages) == {"x": "host"}
    assert [tool.name for tool in current_tools(after.messages)] == ["t"]
