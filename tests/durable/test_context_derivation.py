"""DE20: conversation context derivation at a cutoff (Pi ``harness/context.ts``).

The cases port Pi 1.5 ``test/harness-context.test.ts`` (pin ``f9a26365``) to
native canonical messages: heads, resets, compaction summaries, edits,
excluded stop reasons, positional system messages, the baseline that leads,
tool result ordering with missing-result synthesis and historical cutoff
reads. Each case runs over Memory, SQLite and SQLite after reopen; the reopen
leg reads every view again from the reopened store and must agree.
"""

from __future__ import annotations

import importlib.util
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.messages import AgentStopReason, AgentSystemMessage
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.context import (
    MISSING_RESULT_TEXT,
    ContextBounds,
    ContextError,
    ContextView,
    derive_context,
    order_tool_results,
    read_context,
    read_session_context,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import EntryRecord
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, StorageWrite


def user(text: str) -> AgentUserMessage:
    return AgentUserMessage(ProductContent(text))


def assistant(
    text: str, *, calls: tuple[str, ...] = (), stop: AgentStopReason | None = None
) -> AgentAssistantMessage:
    return AgentAssistantMessage(
        ProductContent(text),
        tool_calls=tuple(
            AgentToolCall(id, f"tool-{id}", ProductContent("{}")) for id in calls
        ),
        stop_reason=stop,
    )


def tool_result(id: str, text: str | None = None) -> AgentToolResultMessage:
    return AgentToolResultMessage(
        f"pipy-tool-{id}",
        f"tool-{id}",
        ProductContent(f"result {id}" if text is None else text),
        id,
        False,
    )


def system(**sections: str | None) -> AgentSystemMessage:
    return AgentSystemMessage(sections=tuple(sections.items()))


def describe(message: object) -> str:
    """Pi ``describeMessage`` for native messages."""

    if type(message) is AgentUserMessage:
        return f"user:{message.content.value}"
    if type(message) is AgentAssistantMessage:
        return f"assistant:{message.content.value}"
    if type(message) is AgentToolResultMessage:
        text = "error" if message.is_error else message.content.value
        return f"result:{message.provider_correlation_id}:{text}"
    assert type(message) is AgentSystemMessage
    return "system:" + ",".join(name for name, _ in message.sections)


def described(view: ContextView) -> list[str]:
    return [describe(m) for m in view.messages]


def ids(entries: tuple[EntryRecord, ...]) -> list[int]:
    return [entry.id for entry in entries]


@dataclass
class Chat:
    """One root conversation committed through a Session."""

    session: Session
    storage: Any
    cid: int
    views: list[tuple[int | None, ContextView]]

    def append(self, draft: dict[str, Any]) -> EntryRecord:
        return self.session.commit(lambda tx: tx.append_entry(self.cid, draft))

    def message(self, message: object, kind: str = "message") -> EntryRecord:
        return self.append({"kind": kind, "model": [encode_canonical(message)]})

    def edit(self, target: int, *messages: object, kind: str = "edit") -> EntryRecord:
        edit: dict[str, Any] = (
            {
                "target": target,
                "action": "replace",
                "messages": [encode_canonical(m) for m in messages],
            }
            if messages
            else {"target": target, "action": "omit"}
        )
        return self.append({"kind": kind, "edits": [edit]})

    def context(self, at: int | None = None) -> ContextView:
        view = read_session_context(self.session, self.cid, at)
        if at is None:
            # The reopen leg reads this view again at the tail it had.
            latest = self.storage.scan_entries(
                EntryQuery({"conversationId": self.cid}), 1
            )
            at = latest.items[0].id if latest.items else None
        self.views.append((at, view))
        return view

    def fork(self, at: int) -> int:
        """A child conversation forked at ``at``, written as Storage stores it."""

        id = self.storage.mint_id()
        result = self.storage.commit(
            (
                (
                    StorageWrite(
                        {
                            "type": "conversation",
                            "value": {
                                "id": id,
                                "parent": {"conversationId": self.cid, "at": at},
                            },
                        }
                    ),
                ),
            ),
            lambda _index, _seq: None,
        )
        assert result.refused is None
        return id


def _fingerprint(view: ContextView) -> tuple[object, ...]:
    return (
        None if view.head is None else view.head.to_tree(),
        [entry.to_tree() for entry in view.entries],
        [[describe(m) for m in part] for part in view.contributions],
        [encode_canonical(m) for m in view.messages],
    )


@pytest.fixture(params=["memory", "sqlite", "sqlite-reopen"])
def chat(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Chat]:
    kind = request.param
    path = tmp_path / "context.sqlite"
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
            for at, view in chat.views:
                again = read_context(reopened, cid, at)
                assert _fingerprint(again) == _fingerprint(view)


def test_whole_transcript_without_a_head_excludes_model_less_entries(
    chat: Chat,
) -> None:
    first = chat.message(user("hi"))
    note = chat.append({"kind": "note", "data": {"text": "display only"}})
    answer = chat.message(assistant("hello"))
    view = chat.context()
    assert view.head is None
    assert ids(view.entries) == [first.id, note.id, answer.id]
    assert described(view) == ["user:hi", "assistant:hello"]
    assert view.contributions[1] == ()


def test_stopped_assistant_messages_keep_their_raw_entries(chat: Chat) -> None:
    chat.message(user("q"))
    aborted = chat.message(assistant("partial", stop=AgentStopReason.ABORTED))
    chat.message(assistant("failed", stop=AgentStopReason.ERROR))
    chat.message(assistant("done"))
    view = chat.context()
    assert len(view.entries) == 4
    assert view.entries[1].id == aborted.id
    assert described(view) == ["user:q", "assistant:done"]


def test_self_heads_and_the_newest_head_marker(chat: Chat) -> None:
    chat.message(user("old"))
    reset = chat.append(
        {
            "kind": "reset",
            "head": "self",
            "model": [encode_canonical(user("fresh start"))],
        }
    )
    assert reset.to_tree()["head"] == reset.id
    after = chat.message(assistant("after reset"))
    view = chat.context()
    assert view.head is not None and view.head.id == reset.id
    assert ids(view.entries) == [reset.id, after.id]
    assert described(view) == ["user:fresh start", "assistant:after reset"]

    # A compaction summary heads an earlier kept entry; older markers drop out.
    summary = chat.append(
        {
            "kind": "summary",
            "head": after.id,
            "model": [encode_canonical(user("summary"))],
        }
    )
    tail = chat.message(user("next"))
    view = chat.context()
    assert view.head is not None and view.head.id == summary.id
    assert view.head.to_tree()["head"] == after.id
    assert ids(view.entries) == [summary.id, after.id, tail.id]
    assert described(view) == ["user:summary", "assistant:after reset", "user:next"]


def test_the_newest_edit_per_target_within_the_active_range(chat: Chat) -> None:
    first = chat.message(user("first"))
    second = chat.message(user("second"))
    chat.edit(first.id, user("first v2"))
    chat.edit(first.id, user("first v3"))
    chat.edit(second.id)
    view = chat.context()
    assert len(view.entries) == 5
    assert described(view) == ["user:first v3"]

    # Edits before the active range no longer apply.
    reset = chat.append({"kind": "reset", "head": second.id})
    view = chat.context()
    assert view.head is not None and view.head.id == reset.id
    assert described(view) == []
    chat.edit(second.id, user("second v2"))
    assert described(chat.context()) == ["user:second v2"]


def test_an_older_head_markers_edit_still_counts(chat: Chat) -> None:
    kept = chat.message(user("kept"))
    chat.append(
        {
            "kind": "summary",
            "head": kept.id,
            "edits": [
                {
                    "target": kept.id,
                    "action": "replace",
                    "messages": [encode_canonical(user("kept v2"))],
                }
            ],
        }
    )
    chat.append({"kind": "summary", "head": kept.id})
    assert described(chat.context()) == ["user:kept v2"]


def test_positional_system_messages_and_tool_results_in_call_order(chat: Chat) -> None:
    chat.message(system(preamble="You help."), "pi.system")
    chat.message(user("run tools"))
    chat.message(assistant("calling", calls=("b", "a")))
    chat.message(tool_result("a"))
    chat.message(system(cwd="/repo"), "pi.system")
    chat.message(tool_result("b"))
    chat.message(tool_result("zz"))
    chat.message(assistant("done"))
    assert described(chat.context()) == [
        "system:preamble",
        "user:run tools",
        "assistant:calling",
        "result:b:result b",
        "result:a:result a",
        "system:cwd",
        "assistant:done",
    ]


def test_a_system_message_that_only_user_messages_precede_leads(chat: Chat) -> None:
    chat.message(user("first"))
    chat.message(user("steered"))
    chat.message(system(preamble="You help."), "pi.system")
    chat.message(assistant("answer"))
    chat.message(user("next"))
    chat.message(system(cwd="/repo"), "pi.system")
    view = chat.context()
    assert described(view) == [
        "system:preamble",
        "user:first",
        "user:steered",
        "assistant:answer",
        "user:next",
        "system:cwd",
    ]
    # Stored order and contributions stay as committed.
    flat = [describe(m) for part in view.contributions for m in part]
    assert flat[:3] == ["user:first", "user:steered", "system:preamble"]

    # After a reset, the baseline written after the handoff leads too.
    chat.append(
        {"kind": "reset", "head": "self", "model": [encode_canonical(user("handoff"))]}
    )
    chat.message(system(preamble="Baseline."), "pi.system")
    assert described(chat.context()) == ["system:preamble", "user:handoff"]


def test_the_baseline_leads_after_a_compaction_keeping_assistants(chat: Chat) -> None:
    chat.message(user("old"))
    kept = chat.message(user("kept"))
    chat.message(assistant("calling", calls=("a",)))
    chat.message(tool_result("a"))
    chat.message(assistant("answer"))
    chat.append(
        {
            "kind": "summary",
            "head": kept.id,
            "model": [encode_canonical(user("summary"))],
        }
    )
    chat.message(user("next"))
    chat.message(system(preamble="Baseline."), "pi.system")
    assert described(chat.context()) == [
        "system:preamble",
        "user:summary",
        "user:kept",
        "assistant:calling",
        "result:a:result a",
        "assistant:answer",
        "user:next",
    ]
    chat.message(assistant("done"))
    chat.message(system(cwd="/repo"), "pi.system")
    view = described(chat.context())
    assert view[:2] == ["system:preamble", "user:summary"]
    assert view[-2:] == ["assistant:done", "system:cwd"]


def test_a_late_first_baseline_leads(chat: Chat) -> None:
    chat.message(user("first"), "pi.user")
    chat.message(assistant("answer"), "pi.assistant")
    chat.message(user("next"), "pi.user")
    chat.message(system(plan="Plan."), "pi.system")
    assert described(chat.context()) == [
        "system:plan",
        "user:first",
        "assistant:answer",
        "user:next",
    ]


def test_other_system_messages_stay_once_an_assistant_precedes(chat: Chat) -> None:
    chat.message(user("first"))
    chat.message(assistant("answer"))
    chat.message(system(note="From here on."), "host.note")
    chat.message(system(preamble="Baseline."), "pi.system")
    assert described(chat.context()) == [
        "user:first",
        "assistant:answer",
        "system:note",
        "system:preamble",
    ]
    kept = chat.message(user("kept"))
    chat.message(assistant("kept answer"))
    chat.message(system(mode="plan"), "host.note")
    chat.append(
        {
            "kind": "summary",
            "head": kept.id,
            "model": [encode_canonical(user("summary"))],
        }
    )
    chat.message(user("next"))
    chat.message(system(preamble="Baseline."), "pi.system")
    assert described(chat.context()) == [
        "user:summary",
        "user:kept",
        "assistant:kept answer",
        "system:mode",
        "user:next",
        "system:preamble",
    ]


def test_no_baseline_after_another_system_message_even_once_omitted(chat: Chat) -> None:
    host = chat.message(system(legacy="Use the legacy format."), "host.system")
    chat.message(user("first"))
    chat.message(assistant("answer"))
    chat.message(system(legacy=None), "pi.system")
    chat.edit(host.id)
    assert described(chat.context()) == [
        "user:first",
        "assistant:answer",
        "system:legacy",
    ]


def test_no_baseline_after_a_system_message_an_edit_put_before_it(
    chat: Chat,
) -> None:
    first = chat.message(user("first"))
    chat.edit(first.id, user("first"), system(note="Note."))
    chat.message(assistant("answer"))
    chat.message(system(note=None), "pi.system")
    chat.edit(first.id, user("first"))
    assert described(chat.context()) == [
        "user:first",
        "assistant:answer",
        "system:note",
    ]


def test_no_retained_edited_or_later_system_entry_replaces_the_baseline(
    chat: Chat,
) -> None:
    kept = chat.message(user("kept"))
    chat.message(assistant("answer"))
    retained = chat.message(system(cwd="/repo"), "pi.system")
    chat.append(
        {
            "kind": "summary",
            "head": kept.id,
            "model": [encode_canonical(user("summary"))],
        }
    )
    chat.message(user("next"))
    assert described(chat.context()) == [
        "user:summary",
        "user:kept",
        "assistant:answer",
        "system:cwd",
        "user:next",
    ]
    baseline = chat.append(
        {
            "kind": "pi.system",
            "model": [encode_canonical(system(preamble="Baseline."))],
            "edits": [{"target": retained.id, "action": "omit"}],
        }
    )
    chat.message(assistant("done"))
    chat.message(system(preamble=None), "pi.system")
    assert described(chat.context()) == [
        "system:preamble",
        "user:summary",
        "user:kept",
        "assistant:answer",
        "user:next",
        "assistant:done",
        "system:preamble",
    ]
    # An omitted baseline leaves no message to lead.
    chat.edit(baseline.id)
    assert described(chat.context()) == [
        "user:summary",
        "user:kept",
        "assistant:answer",
        "user:next",
        "assistant:done",
        "system:preamble",
    ]
    # A replacement of the baseline is not one either.
    chat.edit(baseline.id, system(other="Other."))
    assert described(chat.context()) == [
        "user:summary",
        "user:kept",
        "assistant:answer",
        "user:next",
        "system:other",
        "assistant:done",
        "system:preamble",
    ]


def test_missing_results_after_a_fork_and_stray_results_after_a_head(
    chat: Chat,
) -> None:
    chat.message(user("go"))
    call = chat.message(assistant("calling", calls=("x", "y")))
    chat.message(tool_result("x"))
    second = chat.message(tool_result("y"))
    child = chat.fork(call.id)
    child_view = read_context(chat.storage, child)
    assert child_view == chat.context(call.id)
    assert described(child_view) == [
        "user:go",
        "assistant:calling",
        "result:x:error",
        "result:y:error",
    ]
    missing = child_view.messages[2]
    assert type(missing) is AgentToolResultMessage
    assert missing.tool_name == "tool-x"
    assert missing.is_error
    assert missing.content.value == MISSING_RESULT_TEXT
    assert dict(missing.details or {}) == {"reason": "missing_result"}
    assert missing.tool_request_id == "pipy-tool-missing-x"

    # A head between a call and its results leaves stray results unsent.
    chat.append({"kind": "reset", "head": second.id})
    parent = chat.context()
    assert described(parent) == []
    assert [entry.to_tree()["kind"] for entry in parent.entries] == [
        "reset",
        "message",
    ]


def test_cutoff_reads_equal_a_fork_at_that_entry(chat: Chat) -> None:
    first = chat.message(user("first"))
    call = chat.message(assistant("calling", calls=("x", "y")))
    result = chat.message(tool_result("x"))
    chat.message(tool_result("y"))
    edit = chat.edit(first.id, user("first v2"))
    reset = chat.append(
        {
            "kind": "reset",
            "head": "self",
            "model": [encode_canonical(user("fresh start"))],
        }
    )
    tail = chat.message(assistant("after reset"))
    for at in (first, call, result, edit, reset, tail):
        fork = chat.fork(at.id)
        assert chat.context(at.id) == read_context(chat.storage, fork)
    assert described(chat.context(call.id)) == [
        "user:first",
        "assistant:calling",
        "result:x:error",
        "result:y:error",
    ]
    assert described(chat.context(edit.id))[0] == "user:first v2"
    assert chat.context(tail.id) == chat.context()

    other = chat.fork(first.id)
    with pytest.raises(ContextError, match="is not visible"):
        read_context(chat.storage, other, tail.id)


@pytest.mark.parametrize(
    ("conversation", "at"),
    [
        (None, 0),
        (None, 2**53),
        (None, True),
        (0, None),
        (2**53, 1),
        ("1", None),
    ],
)
def test_invalid_ids_refuse_before_storage(
    chat: Chat, conversation: object, at: object
) -> None:
    first = chat.message(user("first"))
    cid = chat.cid if conversation is None else conversation
    with pytest.raises(TypeError):
        read_session_context(chat.session, cid, at)  # type: ignore[arg-type]
    # The guarded Storage never saw the bad ID, so the Session keeps reading.
    assert described(chat.context(first.id)) == ["user:first"]


def test_an_empty_conversation_has_an_empty_view(chat: Chat) -> None:
    view = chat.context()
    assert view == ContextView(None, (), (), ())


# -- interleaved user/tool entries across a reset and edits ------------------


def test_interleaved_tool_rounds_resets_and_edits(chat: Chat) -> None:
    chat.message(system(preamble="P"), "pi.system")
    chat.message(user("one"), "pi.user")
    chat.message(assistant("round 1", calls=("a", "b")), "pi.assistant")
    chat.message(tool_result("b"), "pi.tool-result")
    steer = chat.message(user("steer"), "pi.user")
    chat.message(tool_result("a"), "pi.tool-result")
    chat.message(assistant("round 2", calls=("c",)), "pi.assistant")
    cut = chat.message(user("cut short"), "pi.user")
    assert described(chat.context()) == [
        "system:preamble",
        "user:one",
        "assistant:round 1",
        "result:a:result a",
        "result:b:result b",
        "user:steer",
        "assistant:round 2",
        "result:c:error",
        "user:cut short",
    ]
    chat.message(tool_result("c"), "pi.tool-result")
    chat.edit(steer.id, user("steer v2"))
    chat.edit(cut.id)
    view = chat.context()
    assert described(view)[5:] == [
        "user:steer v2",
        "assistant:round 2",
        "result:c:result c",
    ]
    reset = chat.append(
        {"kind": "reset", "head": "self", "model": [encode_canonical(user("again"))]}
    )
    chat.message(system(preamble="P"), "pi.system")
    assert described(chat.context()) == ["system:preamble", "user:again"]
    before = chat.context(reset.id - 1)
    assert described(before) == described(view)


# -- pure derivation and refusals ------------------------------------------------


def _record(tree: dict[str, Any]) -> EntryRecord:
    return EntryRecord(tree)


def _entry(id: int, *messages: object, **extra: Any) -> EntryRecord:
    tree: dict[str, Any] = {"id": id, "conversationId": 1, "kind": "message", **extra}
    if messages:
        tree["model"] = [encode_canonical(m) for m in messages]
    return _record(tree)


def test_order_tool_results_takes_the_first_result_per_call() -> None:
    first = tool_result("a", "first")
    ordered = order_tool_results(
        [assistant("c", calls=("a",)), first, tool_result("a", "second")]
    )
    assert ordered[1] is first and len(ordered) == 2


@pytest.mark.parametrize(
    "entries",
    [
        pytest.param(lambda: [_entry(1, user("x")), _entry(1, user("y"))], id="dup"),
        pytest.param(lambda: [_entry(2, user("x")), _entry(1, user("y"))], id="order"),
        pytest.param(lambda: [_entry(4, user("x"))], id="past-tail"),
    ],
)
def test_out_of_order_ranges_refuse(entries: Callable[[], list[EntryRecord]]) -> None:
    with pytest.raises(ContextError, match="out of order"):
        derive_context(ContextBounds(None, 3), entries())


@pytest.mark.parametrize(
    "model",
    [
        pytest.param([{"tag": "nonsense"}], id="undecodable"),
        pytest.param([encode_canonical(ProductContent("x"))], id="not-a-message"),
    ],
)
def test_malformed_model_messages_refuse(model: list[object]) -> None:
    entry = _record({"id": 1, "conversationId": 1, "kind": "message", "model": model})
    with pytest.raises(ContextError, match="malformed|not a transcript"):
        derive_context(ContextBounds(None, 1), [entry])


def test_malformed_edit_replacements_refuse() -> None:
    entries = [
        _entry(1, user("x")),
        _record(
            {
                "id": 2,
                "conversationId": 1,
                "kind": "edit",
                "edits": [{"target": 1, "action": "replace", "messages": [{"x": 1}]}],
            }
        ),
    ]
    with pytest.raises(ContextError):
        derive_context(ContextBounds(None, 2), entries)


def test_a_head_after_its_marker_refuses() -> None:
    marker = _entry(2, user("x"), head=3)
    with pytest.raises(ContextError, match="Head marker"):
        derive_context(ContextBounds(marker, 3), [marker, _entry(3, user("y"))])


def test_a_range_without_its_marker_refuses() -> None:
    marker = _entry(2, user("x"), head=1)
    with pytest.raises(ContextError, match="misses its head marker"):
        derive_context(ContextBounds(marker, 3), [_entry(1, user("y"))])


# -- the pinned Pi capture (DE01 context-heads-v1) ------------------------------


def _pi_case() -> dict[str, Any]:
    script = Path(__file__).resolve().parents[2] / "scripts/durable_pi_comparison.py"
    spec = importlib.util.spec_from_file_location("durable_context_oracle", script)
    assert spec is not None and spec.loader is not None
    oracle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oracle)
    trace = oracle.load(oracle.FIXTURES / "context-heads-v1.json")
    return cast(dict[str, Any], oracle.contract.decode(trace["steps"][0]["value"]))


def _pi_native(message: dict[str, Any]) -> object:
    if message["role"] == "user":
        return user(message["content"])
    assert message["role"] == "assistant"
    (text,) = (part["text"] for part in message["content"] if part["type"] == "text")
    return assistant(text)


def _pi_describe(message: dict[str, Any]) -> str:
    return describe(_pi_native(message))


def test_native_derivation_reproduces_the_pinned_pi_views() -> None:
    case = _pi_case()
    records = []
    for pi in case["history"]:
        tree = {k: v for k, v in pi.items() if k != "model"}
        tree["model"] = [encode_canonical(_pi_native(m)) for m in pi["model"]]
        records.append(_record(tree))
    for name in ("first", "final"):
        expected = case[name]
        tail = expected["entries"][-1]["id"]
        if name == "final":
            assert tail == case["requested_cutoff"]
        visible = [r for r in records if r.id <= tail]
        head = next((r for r in reversed(visible) if "head" in r.to_tree()), None)
        assert head is not None
        start = cast(int, head.to_tree()["head"])
        view = derive_context(
            ContextBounds(head, tail), [r for r in visible if r.id >= start]
        )
        assert view.head is not None and view.head.id == expected["head"]["id"]
        assert ids(view.entries) == [e["id"] for e in expected["entries"]]
        assert [[describe(m) for m in part] for part in view.contributions] == [
            [_pi_describe(m) for m in part] for part in expected["contributions"]
        ]
        assert described(view) == [_pi_describe(m) for m in expected["messages"]]


class _HeldMemory(MemoryStorage):
    """Memory whose range scan (after the bounds) lets a commit try to slip in."""

    hold: Callable[[], None] | None = None

    def scan_entries(self, query: Any, limit: int, cursor: Any = None) -> Any:
        if self.hold is not None and limit > 1:
            hold, self.hold = self.hold, None
            hold()
        return super().scan_entries(query, limit, cursor)


def test_a_commit_cannot_fall_between_bounds_and_range() -> None:
    storage = _HeldMemory()
    session = Session(storage)
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        old = session.commit(
            lambda tx: tx.append_entry(
                cid, {"kind": "m", "model": [encode_canonical(user("old"))]}
            )
        )
        committed = threading.Event()
        writer: list[threading.Thread] = []

        def reset() -> None:
            session.commit(
                lambda tx: tx.append_entry(
                    cid,
                    {
                        "kind": "reset",
                        "head": "self",
                        "model": [encode_canonical(user("fresh"))],
                    },
                )
            )
            committed.set()

        def hold() -> None:
            thread = threading.Thread(target=reset)
            writer.append(thread)
            thread.start()
            # Bounds are captured; the line holds the commit until the scan ends.
            assert not committed.wait(0.3)

        storage.hold = hold
        view = read_session_context(session, cid)
        assert storage.hold is None, "the range scan was held"
        assert ids(view.entries) == [old.id] and view.head is None
        writer[0].join(10)
        assert committed.is_set()
        after = read_session_context(session, cid)
        assert described(after) == ["user:fresh"]
    finally:
        session.close()
