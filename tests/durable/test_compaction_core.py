"""DE29a: the pure durable compaction core (Pi ``harness/compaction.ts``).

The range selection and serialization cases port Pi 1.5
``test/harness-compaction.test.ts`` (pin ``f9a26365``) to native canonical
messages, with views built the way the Pi helper builds them. The estimate
cases pin pi-ai 1.5 ``utils/estimate.ts`` values. The stored-context cases
select, serialize and place a summary over contexts read from Memory, SQLite
and the reopened SQLite store, which must derive, select and serialize the
same again.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.content import ImageContent, TextContent, ThinkingContent
from pipy_harness.native.agent.messages import (
    AgentMessageUsage,
    AgentStopReason,
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentTranscriptMessage,
)
from pipy_harness.native.durable.agent_settings import HarnessSettings, resolve_settings
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.compaction import (
    COMPACTION_ENTRY_KIND,
    SUMMARIZATION_PROMPT,
    SUMMARY_PREFIX,
    SUMMARY_SUFFIX,
    CompactionPolicy,
    compaction_policy,
    estimate_context,
    estimate_message_tokens,
    js_json,
    select_cut,
    serialize_conversation,
    summarized_messages,
    summary_entry,
    summary_prompt,
)
from pipy_harness.native.durable.context import (
    ContextView,
    order_tool_results,
    read_context,
    read_session_context,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import EntryRecord
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery


def text(label: str, tokens: int) -> str:
    """Pi ``text``: about ``tokens`` estimated tokens, starting with ``label``."""

    return f"{label} {'x' * max(0, tokens * 4 - len(label) - 1)}"


def user(content: str) -> AgentUserMessage:
    return AgentUserMessage(ProductContent(content))


def assistant(
    content: str, calls: tuple[str, ...] = (), stop: AgentStopReason | None = None
) -> AgentAssistantMessage:
    return AgentAssistantMessage.from_blocks(
        [
            TextContent(content),
            *(AgentToolCall(id, "read", ProductContent("{}")) for id in calls),
        ],
        stop_reason=stop,
    )


def tool_result(call_id: str, content: str) -> AgentToolResultMessage:
    return AgentToolResultMessage(
        f"pipy-tool-{call_id}", "read", ProductContent(content), call_id, False
    )


_ids = itertools.count(1)


def entry(
    kind: str, model: list[AgentTranscriptMessage]
) -> tuple[EntryRecord, list[AgentTranscriptMessage]]:
    record = EntryRecord({"id": next(_ids), "conversationId": 1, "kind": kind})
    return record, model


def view(
    entries: list[tuple[EntryRecord, list[AgentTranscriptMessage]]],
    head: tuple[EntryRecord, list[AgentTranscriptMessage]] | None = None,
) -> ContextView:
    """Pi ``view``: contributions are the models without excluded answers."""

    every = entries if head is None else [head, *entries]
    contributions = tuple(
        tuple(
            m
            for m in model
            if not (type(m) is AgentAssistantMessage and m.stop_reason is not None)
        )
        for _, model in every
    )
    return ContextView(
        None if head is None else head[0],
        tuple(record for record, _ in every),
        contributions,
        tuple(order_tool_results([m for part in contributions for m in part])),
    )


def kind_at(entries: list[tuple[EntryRecord, Any]], index: int) -> str:
    return str(entries[index][0].to_tree()["kind"])


# ─── Range selection ──────────────────────────────────────────────────────


def test_keeps_about_keep_recent_tokens_and_cuts_at_the_first_candidate() -> None:
    """Pi: "... cuts at the first candidate at or after the budget (spec §8.7 example)"."""

    entries = [
        entry("pi.user", [user(text("1", 10))]),
        entry("pi.assistant", [assistant("2", ("c1",))]),
        entry("pi.tool-result", [tool_result("c1", text("3", 3000))]),
        entry("pi.assistant", [assistant(text("4", 10))]),
        entry("pi.user", [user(text("5", 10))]),
        entry("pi.assistant", [assistant(text("6", 10))]),
    ]
    assert select_cut(view(entries), 2000) == 3


def test_cuts_at_a_user_entry() -> None:
    entries = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant(text("a1", 100))]),
        entry("pi.user", [user(text("u2", 100))]),
        entry("pi.assistant", [assistant(text("a2", 100))]),
    ]
    assert select_cut(view(entries), 150) == 2


def test_cuts_at_an_assistant_in_one_long_run_and_never_at_a_tool_result() -> None:
    entries = [entry("pi.user", [user("do it")])]
    for index in range(5):
        entries.append(
            entry("pi.assistant", [assistant(f"step {index}", (f"c{index}",))])
        )
        entries.append(
            entry("pi.tool-result", [tool_result(f"c{index}", text(f"r{index}", 100))])
        )
    cut = select_cut(view(entries), 150)
    # The budget is reached at the fourth result; the cut is the last call,
    # whose result it keeps.
    assert cut == 9
    assert kind_at(entries, cut) == "pi.assistant"


def test_never_cuts_at_a_display_only_entry_where_the_budget_is_reached() -> None:
    """Pi #10407."""

    entries = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant(text("a1", 100))]),
        entry("chat.message", []),
        entry("pi.assistant", [assistant(text("a2", 100))]),
    ]
    assert select_cut(view(entries), 150) == 1
    assert select_cut(view(entries), 50) == 3


def test_keeps_a_huge_last_tool_result_together_with_its_assistant() -> None:
    entries = [
        entry("pi.user", [user("u")]),
        entry("pi.assistant", [assistant("a", ("c",))]),
        entry("pi.tool-result", [tool_result("c", text("big", 5000))]),
    ]
    assert select_cut(view(entries), 100) == 1


def test_never_cuts_at_a_system_entry_or_an_excluded_answer() -> None:
    entries = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant(text("a1", 100))]),
        entry("pi.system", [AgentSystemMessage(sections=(("s", text("s", 100)),))]),
        entry(
            "pi.assistant", [assistant(text("err", 100), stop=AgentStopReason.ERROR)]
        ),
        entry(
            "pi.assistant",
            [assistant(text("stopped", 100), stop=AgentStopReason.ABORTED)],
        ),
        entry("pi.assistant", [assistant(text("a2", 100))]),
    ]
    # The walk reaches 150 at the system entry; the excluded answers after it
    # contribute nothing.
    assert select_cut(view(entries), 150) == 5


def test_follows_edited_contributions() -> None:
    """Pi: an omitted entry adds nothing and is no candidate."""

    entries = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant(text("a1", 100))]),
        entry("pi.user", [user(text("u2", 100))]),
        entry("pi.assistant", [assistant(text("a2", 100))]),
    ]
    plain = view(entries)
    assert select_cut(plain, 150) == 2
    contributions = tuple(
        () if index == 2 else part for index, part in enumerate(plain.contributions)
    )
    omitted = ContextView(
        plain.head,
        plain.entries,
        contributions,
        tuple(order_tool_results([m for part in contributions for m in part])),
    )
    assert select_cut(omitted, 150) == 1


def test_does_not_cut_at_a_user_entry_a_result_of_the_preceding_call_follows() -> None:
    entries = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant("a", ("c",))]),
        entry("pi.user", [user(text("steer", 100))]),
        entry("pi.tool-result", [tool_result("c", text("r", 100))]),
        entry("pi.assistant", [assistant(text("a2", 100))]),
    ]
    # The budget is reached at the steer; its result follows it, so the cut
    # moves to the next assistant.
    assert select_cut(view(entries), 250) == 4


def test_finds_nothing_below_the_budget_or_with_only_the_marker_before_the_cut() -> (
    None
):
    small = [
        entry("pi.user", [user("hi")]),
        entry("pi.assistant", [assistant("hello")]),
    ]
    assert select_cut(view(small), 150) is None
    marker = entry(COMPACTION_ENTRY_KIND, [user("summary")])
    # The budget is reached at the only entry after the marker, so the marker
    # alone would be summarized.
    assert (
        select_cut(view([entry("pi.user", [user(text("u", 200))])], marker), 150)
        is None
    )


def test_summarizes_an_earlier_summary_marker_first() -> None:
    marker = entry(COMPACTION_ENTRY_KIND, [user("EARLIER")])
    kept = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant(text("a1", 100))]),
        entry("pi.user", [user(text("u2", 100))]),
        entry("pi.assistant", [assistant(text("a2", 100))]),
    ]
    selected = view(kept, marker)
    assert select_cut(selected, 150) == 3
    serialized = serialize_conversation(summarized_messages(selected, 3))
    assert serialized.startswith("[User]: EARLIER")


def test_summarized_messages_order_results_after_their_call() -> None:
    entries = [
        entry("pi.user", [user("u")]),
        entry("pi.assistant", [assistant("a", ("c1", "c2"))]),
        entry("pi.tool-result", [tool_result("c2", "second")]),
        entry("pi.tool-result", [tool_result("c1", "first")]),
        entry("pi.assistant", [assistant("done")]),
    ]
    messages = summarized_messages(view(entries), 4)
    assert [type(m).__name__ for m in messages] == [
        "AgentUserMessage",
        "AgentAssistantMessage",
        "AgentToolResultMessage",
        "AgentToolResultMessage",
    ]
    assert [m.content.value for m in messages[2:]] == ["first", "second"]


# ─── Serialization ────────────────────────────────────────────────────────


def test_writes_a_transcript_truncates_results_and_omits_system_and_thinking() -> None:
    call = AgentToolCall("c", "read", ProductContent('{"path": "a.ts"}'))
    messages: list[AgentTranscriptMessage] = [
        AgentSystemMessage(sections=(("s", "hidden"),)),
        user("hello"),
        AgentAssistantMessage.from_blocks(
            [ThinkingContent("hmm"), TextContent("sure"), call]
        ),
        tool_result("c", "y" * 2500),
    ]
    serialized = serialize_conversation(messages)
    assert "hidden" not in serialized
    assert "[User]: hello" in serialized
    assert "hmm" not in serialized
    assert "[Assistant thinking]" not in serialized
    assert "[Assistant]: sure" in serialized
    assert '[Assistant tool calls]: read(path="a.ts")' in serialized
    assert (
        f"[Tool result]: {'y' * 2000}\n\n[... 500 more characters truncated]"
        in serialized
    )


def test_serializes_native_arguments_text_blocks_and_surrogate_cuts() -> None:
    calls = AgentAssistantMessage.from_blocks(
        [
            TextContent("one"),
            TextContent("two"),
            AgentToolCall(
                "c1",
                "edit",
                ProductContent('{"n": 1.0, "f": 1e-7, "s": "ä", "l": [true, null]}'),
            ),
            AgentToolCall("c2", "raw", ProductContent("not json")),
        ]
    )
    # A pair straddling unit 2000 is kept whole: the cut moves before it.
    straddling = "y" * 1999 + "😀" + "z"
    serialized = serialize_conversation(
        [calls, user(""), tool_result("c1", straddling), tool_result("c2", "")]
    )
    assert serialized == (
        "[Assistant]: one\ntwo\n\n"
        '[Assistant tool calls]: edit(n=1, f=1e-7, s="ä", l=[true,null]); raw(not json)\n\n'
        f"[Tool result]: {'y' * 1999}\n\n[... 3 more characters truncated]"
    )
    # An assistant with only tool calls writes no text line.
    only_calls = AgentAssistantMessage(
        ProductContent(""), tool_calls=(AgentToolCall("c", "ls", ProductContent("{}")),)
    )
    assert serialize_conversation([only_calls]) == "[Assistant tool calls]: ls()"


def test_js_json_prints_numbers_and_strings_as_javascript() -> None:
    assert js_json(
        {"a": [1, 2.5, 1e21, 1e-7, 0.000001, -0.0, 123456789012345680000]}
    ) == ('{"a":[1,2.5,1e+21,1e-7,0.000001,0,123456789012345680000]}')
    assert js_json({"s": "\ud800x", "q": 'a"b'}) == '{"s":"\\ud800x","q":"a\\"b"}'


def test_summary_prompt_with_and_without_instructions() -> None:
    messages = [user("hi")]
    plain = summary_prompt(messages, None)
    assert (
        plain
        == f"<conversation>\n[User]: hi\n</conversation>\n\n{SUMMARIZATION_PROMPT}"
    )
    focused = summary_prompt(messages, "focus on files")
    assert focused == plain + "\n\nAdditional focus: focus on files"
    assert "## Goal" in plain


# ─── Estimate ─────────────────────────────────────────────────────────────


def test_estimates_messages_as_pi_ai_1_5() -> None:
    assert estimate_message_tokens(user("x" * 7)) == 2
    assert estimate_message_tokens(user("x" * 8)) == 3
    # UTF-16 units: one astral character counts two.
    assert estimate_message_tokens(user("😀" * 7)) == 4
    thinking = AgentAssistantMessage.from_blocks(
        [
            ThinkingContent("t" * 10),
            TextContent("a" * 10),
            AgentToolCall("c", "read", ProductContent('{"path": "a.ts"}')),
        ]
    )
    # 10 + 10 + len("read") + len('{"path":"a.ts"}') = 39 characters.
    assert estimate_message_tokens(thinking) == math.ceil(39 / 3.5)
    image = AgentToolResultMessage(
        "pipy-tool-c",
        "read",
        ProductContent("ab\ncd"),
        "c",
        False,
        blocks=(
            TextContent("ab"),
            ImageContent("data", "image/png"),
            TextContent("cd"),
        ),
    )
    assert estimate_message_tokens(image) == math.ceil(4804 / 3.5)
    tools = AgentSystemMessage(
        ProductContent("base"),
        sections=(("a", "one"), ("b", None), ("c", "")),
        tools_added=(AgentToolDeclaration("ls", "List", '{"type": "object"}'),),
        tools_removed=("rm",),
    )
    added = '[{"name":"ls","description":"List","parameters":{"type":"object"}}]'
    assert estimate_message_tokens(tools) == (
        math.ceil(len("base\n\none") / 3.5)
        + math.ceil(len(added) / 3.5)
        + math.ceil(len('["rm"]') / 3.5)
    )


def measured(content: str, total: int) -> AgentAssistantMessage:
    return AgentAssistantMessage(
        ProductContent(content),
        usage=AgentMessageUsage(input=total, total_tokens=total),
    )


def test_estimate_context_counts_from_the_newest_measured_answer() -> None:
    entries = [
        entry("pi.user", [user("x" * 35)]),
        entry("pi.assistant", [measured("y" * 35, 1000)]),
        entry("pi.user", [user("z" * 70)]),
    ]
    selected = view(entries)
    assert estimate_context(selected) == 1000 + 20
    assert estimate_context(selected, [user("w" * 7)]) == 1000 + 20 + 2
    unmeasured = view(
        [
            entry("pi.user", [user("x" * 35)]),
            entry("pi.assistant", [assistant("y" * 35)]),
        ]
    )
    assert estimate_context(unmeasured) == 20


def test_estimate_context_ignores_usage_measured_before_the_head_marker() -> None:
    before = entry("pi.assistant", [measured("old", 50_000)])
    marker = entry(COMPACTION_ENTRY_KIND, [user("s" * 35)])
    # The kept assistant's usage measured the context before the summary.
    kept = (before[0], before[1])
    selected = view([kept, entry("pi.user", [user("u" * 35)])], marker)
    assert estimate_context(selected) == 10 + math.ceil(3 / 3.5) + 10
    after = entry("pi.assistant", [measured("new", 700)])
    later = view(
        [
            kept,
            entry("pi.user", [user("u" * 35)]),
            after,
            entry("pi.user", [user("q" * 7)]),
        ],
        marker,
    )
    assert estimate_context(later) == 700 + 2


# ─── Policy ───────────────────────────────────────────────────────────────


def test_policy_defaults_settings_and_per_model_overrides() -> None:
    default = compaction_policy(resolve_settings(None), "faux", "faux-1", None)
    assert default == CompactionPolicy(True, 16384, 20000, 32768)
    settings = resolve_settings(
        HarnessSettings(
            compaction={
                "enabled": False,
                "keepRecentTokens": 150,
                "modelOverrides": {
                    "faux/faux-1": {"reserveTokens": 1000, "enabled": None},
                    "other/model": {"keepRecentTokens": 1},
                },
            }
        )
    )
    assert compaction_policy(settings, "faux", "faux-1", None) == CompactionPolicy(
        False, 1000, 150, 32768
    )
    assert compaction_policy(settings, "faux", "faux-2", None) == CompactionPolicy(
        False, 16384, 150, 32768
    )


@pytest.mark.parametrize(
    ("harness", "conversation", "kept"),
    [
        ({}, {"keepRecentTokens": 350}, 350),
        ({"modelOverrides": {"faux/faux-1": {"keepRecentTokens": 250}}}, None, 250),
        (
            {"modelOverrides": {"faux/faux-1": {"keepRecentTokens": 250}}},
            {"keepRecentTokens": 350},
            250,
        ),
        (
            {"modelOverrides": {"faux/faux-1": {"keepRecentTokens": 250}}},
            {
                "keepRecentTokens": 350,
                "modelOverrides": {"faux/faux-1": {"keepRecentTokens": 0}},
            },
            0,
        ),
        (
            {},
            {
                "keepRecentTokens": 350,
                "modelOverrides": {"faux/other": {"keepRecentTokens": 150}},
            },
            350,
        ),
    ],
)
def test_a_model_s_value_beats_a_general_one_and_the_conversation_the_harness(
    harness: Any, conversation: Any, kept: int
) -> None:
    """Pi 1.12 (#11771), at the same level."""
    settings = resolve_settings(HarnessSettings(compaction=harness))
    found = compaction_policy(settings, "faux", "faux-1", conversation)
    assert found == CompactionPolicy(True, 16384, kept, 32768)


@pytest.mark.parametrize(
    ("conversation", "enabled"),
    [
        (None, True),
        ({"enabled": True}, True),
        ({"enabled": False}, False),
        (
            {"enabled": False, "modelOverrides": {"faux/faux-1": {"enabled": True}}},
            True,
        ),
        (
            {"enabled": False, "modelOverrides": {"faux/faux-1": {"reserveTokens": 1}}},
            False,
        ),
    ],
)
def test_a_conversation_that_turns_compaction_off_beats_the_harness_s_model(
    conversation: Any, enabled: bool
) -> None:
    settings = resolve_settings(
        HarnessSettings(
            compaction={
                "enabled": False,
                "modelOverrides": {"faux/faux-1": {"enabled": True}},
            }
        )
    )
    assert compaction_policy(settings, "faux", "faux-1", conversation).enabled is (
        enabled
    )


def test_summary_entry_draft() -> None:
    draft = summary_entry(7, "SUMMARY", "manual")
    assert draft["kind"] == "pi.compaction"
    assert draft["head"] == 7
    assert draft["data"] == {"reason": "manual"}
    (message,) = draft["model"]
    assert decode_canonical(message) == user(f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}")
    assert SUMMARY_PREFIX + "SUMMARY" + SUMMARY_SUFFIX == (
        "The conversation history before this point was compacted into the"
        " following summary:\n\n<summary>\nSUMMARY\n</summary>"
    )
    with pytest.raises(ValueError):
        summary_entry(7, "x", "later")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        summary_entry(0, "x", "manual")
    with pytest.raises(ValueError):
        summary_entry(7, "x" * (256 * 1024), "manual")


# ─── Stored contexts ──────────────────────────────────────────────────────


@dataclass
class Chat:
    session: Session
    storage: Any
    cid: int
    reads: list[tuple[int, ContextView]]

    def append(self, draft: dict[str, Any]) -> EntryRecord:
        return self.session.commit(lambda tx: tx.append_entry(self.cid, draft))

    def message(
        self, message: AgentTranscriptMessage, kind: str = "app.note"
    ) -> EntryRecord:
        return self.append({"kind": kind, "model": [encode_canonical(message)]})

    def raw(self) -> tuple[EntryRecord, ...]:
        return tuple(
            sorted(
                self.storage.scan_entries(
                    EntryQuery({"conversationId": self.cid}), 1000
                ).items,
                key=lambda e: e.id,
            )
        )

    def context(self) -> ContextView:
        selected = read_session_context(self.session, self.cid)
        # The tail is the newest entry: the head marker when it is newest.
        self.reads.append((max(e.id for e in selected.entries), selected))
        return selected


def _fingerprint(selected: ContextView, keep: int) -> tuple[object, ...]:
    cut = select_cut(selected, keep)
    return (
        [e.to_tree() for e in selected.entries],
        [encode_canonical(m) for m in selected.messages],
        cut,
        None
        if cut is None
        else serialize_conversation(summarized_messages(selected, cut)),
        estimate_context(selected),
    )


@pytest.fixture(params=["memory", "sqlite", "sqlite-reopen"])
def chat(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Chat]:
    kind = request.param
    path = tmp_path / "compaction.sqlite"
    storage = (
        MemoryStorage()
        if kind == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    session = Session(storage)
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    chat = Chat(session, storage, cid, [])
    try:
        yield chat
    finally:
        session.close()
        if kind != "memory":
            storage.close()
    if kind == "sqlite-reopen":
        with closing(open_sqlite_storage(str(path), mode="open")) as reopened:
            for at, selected in chat.reads:
                again = read_context(reopened, cid, at)
                for keep in (1, 150):
                    assert _fingerprint(again, keep) == _fingerprint(selected, keep)


def test_selection_follows_edits_an_older_head_marker_carries(chat: Chat) -> None:
    """Pi "context contributions": the summarizer sees the same contributions."""

    a = chat.message(user("a"))
    b = chat.message(user("b"))
    # An older marker that omits b, then a newer one whose range still
    # contains the older marker.
    chat.append(
        {
            "kind": "app.head",
            "head": a.id,
            "edits": [{"target": b.id, "action": "omit"}],
        }
    )
    c = chat.message(user("c"))
    chat.append(
        {"kind": "app.head", "head": a.id, "model": [encode_canonical(user("H"))]}
    )
    selected = chat.context()
    assert [e.id for e in selected.entries][1:] == [a.id, b.id, c.id]
    cut = select_cut(selected, 1)
    assert cut == 3
    prompt = summary_prompt(summarized_messages(selected, cut), None)
    assert "<conversation>\n[User]: H\n\n[User]: a\n</conversation>" in prompt


def first_message(record: EntryRecord) -> object:
    tree: dict[str, Any] = record.to_tree()  # type: ignore[assignment]
    return decode_canonical(tree["model"][0])


def history(chat: Chat, *turns: str) -> None:
    for label in turns:
        chat.message(user(text(f"u{label}", 100)), "pi.user")
        chat.message(assistant(text(f"a{label}", 100)), "pi.assistant")


def test_a_placed_summary_heads_the_first_kept_entry_and_keeps_raw_history(
    chat: Chat,
) -> None:
    chat.message(
        AgentSystemMessage(sections=(("preamble", "You are helpful."),)), "pi.system"
    )
    history(chat, "1", "2", "3")
    selected = chat.context()
    cut = select_cut(selected, 150)
    assert cut is not None
    first_kept = selected.entries[cut]
    assert first_message(first_kept) == user(text("u3", 100))
    prompt = summary_prompt(summarized_messages(selected, cut), "focus on files")
    assert prompt.startswith("<conversation>\n[User]: u1 ")
    assert "[Assistant]: a2 " in prompt
    assert "u3 " not in prompt
    assert "You are helpful." not in prompt
    assert prompt.endswith("\n\nAdditional focus: focus on files")

    raw = chat.raw()
    marker = chat.append(summary_entry(first_kept.id, "SUMMARY", "manual"))
    tree = marker.to_tree()
    assert tree["kind"] == "pi.compaction"
    assert tree["head"] == first_kept.id
    assert tree["data"] == {"reason": "manual"}

    after = chat.context()
    assert after.head is not None and after.head.id == marker.id
    wrapped = f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"
    assert after.messages == (
        user(wrapped),
        user(text("u3", 100)),
        assistant(text("a3", 100)),
    )
    # Raw history keeps every entry, the summary appended after them.
    entries = chat.raw()
    assert [e.to_tree() for e in entries[: len(raw)]] == [e.to_tree() for e in raw]
    assert entries[-1].id == marker.id


def test_a_second_compaction_summarizes_the_previous_summary(chat: Chat) -> None:
    history(chat, "1", "2", "3")
    first = chat.context()
    cut = select_cut(first, 150)
    assert cut is not None
    chat.append(summary_entry(first.entries[cut].id, "FIRST", "manual"))
    history(chat, "4", "5")
    second = chat.context()
    cut = select_cut(second, 150)
    assert cut is not None
    prompt = summary_prompt(summarized_messages(second, cut), None)
    assert prompt.startswith(
        "<conversation>\n[User]: The conversation history before this point was compacted"
    )
    assert "FIRST" in prompt
    chat.append(summary_entry(second.entries[cut].id, "SECOND", "threshold"))
    final = chat.context()
    first_user = next(m for m in final.messages if type(m) is AgentUserMessage)
    assert "SECOND" in first_user.content.value
    assert first_message(final.entries[1]) == user(text("u5", 100))


def test_hostile_arguments_never_raise() -> None:
    """A model can store arguments Python cannot convert or recurse into."""

    huge = "1" + "0" * 400
    deep = "[" * 5000 + "]" * 5000
    big = AgentAssistantMessage.from_blocks(
        [
            AgentToolCall("c1", "t", ProductContent(f'{{"n": {huge}}}')),
            AgentToolCall("c2", "u", ProductContent(f'{{"d": {deep}}}')),
        ]
    )
    assert js_json({"n": int(huge)}) == '{"n":null}'
    # Deep arguments count and print their stored text.
    deep_call = f'{{"d": {deep}}}'
    assert estimate_message_tokens(big) == math.ceil(
        (1 + len('{"n":null}') + 1 + len(deep_call)) / 3.5
    )
    assert serialize_conversation([big]) == (
        f"[Assistant tool calls]: t(n=null); u({deep_call})"
    )
    schema = AgentSystemMessage(
        tools_added=(AgentToolDeclaration("deep", "d", deep),),
    )
    assert estimate_message_tokens(schema) == math.ceil((4 + 1 + len(deep)) / 3.5)


def test_object_keys_follow_javascript_property_order() -> None:
    call = AgentAssistantMessage.from_blocks(
        [AgentToolCall("c", "t", ProductContent('{"b": 1, "10": 2, "2": 3, "01": 4}'))]
    )
    assert serialize_conversation([call]) == (
        "[Assistant tool calls]: t(2=3, 10=2, b=1, 01=4)"
    )
    assert js_json({"b": {"1": True, "a": 0, "0": False}}) == (
        '{"b":{"0":false,"1":true,"a":0}}'
    )
    assert js_json({"4294967295": 1, "4294967294": 2}) == (
        '{"4294967294":2,"4294967295":1}'
    )


def test_digit_keys_and_literals_beyond_the_conversion_limit() -> None:
    """Python refuses ``int`` of more than 4300 digits; JavaScript does not."""

    long_key = "1" + "0" * 5000
    long_number = "-" + "9" * 5000
    call = AgentAssistantMessage.from_blocks(
        [
            AgentToolCall(
                "c",
                "t",
                ProductContent(f'{{"{long_key}": 1, "0": {long_number}, "a": 2}}'),
            )
        ]
    )
    assert serialize_conversation([call]) == (
        f"[Assistant tool calls]: t(0=null, {long_key}=1, a=2)"
    )
    stringified = f'{{"0":null,"{long_key}":1,"a":2}}'
    assert estimate_message_tokens(call) == math.ceil((1 + len(stringified)) / 3.5)
