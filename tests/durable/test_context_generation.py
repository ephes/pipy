"""DE20c: generation prepares its request from the derived context.

The committed transcript decides what the provider sees: the newest head
marker, edits, excluded stop reasons, call-order tool results with
synthesized missing results and ``pi.system`` entries as anchored request
system messages. A transcript whose correlations a provider would reject
fails before any provider call. Runs over Memory and SQLite.
"""

from __future__ import annotations

import json
from dataclasses import replace
from functools import partial
from typing import Any, cast

import pytest
from generation_support import Wire, completion, definition, seed

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.messages import AgentStopReason, AgentSystemMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.context import MISSING_RESULT_TEXT
from pipy_harness.native.durable.generation import GenerationError, _with_system
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_history import ORDER_DOC
from pipy_harness.native.models import ProviderSystemMessage
from pipy_harness.native.providers.transcript import resolve_request_transcript
from pipy_harness.native.tools.base import ToolDefinition


@pytest.fixture(name="rig", params=["memory", "sqlite"])
def rig(tmp_path, request, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    store = (
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    session = Session(store)
    yield session
    session.close(timeout=10)


def user(text: str) -> AgentUserMessage:
    return AgentUserMessage(ProductContent(text))


def assistant(
    text: str, calls: tuple[tuple[str, str], ...] = (), stop: Any = None
) -> AgentAssistantMessage:
    return AgentAssistantMessage(
        ProductContent(text),
        tool_calls=tuple(
            AgentToolCall(id, name, ProductContent("{}")) for id, name in calls
        ),
        stop_reason=stop,
    )


def result(id: str, name: str, text: str) -> AgentToolResultMessage:
    return AgentToolResultMessage(
        f"pipy-tool-{id}", name, ProductContent(text), id, False
    )


KINDS = {
    AgentUserMessage: "pi.user",
    AgentAssistantMessage: "pi.assistant",
    AgentToolResultMessage: "pi.tool-result",
    AgentSystemMessage: "pi.system",
}


def _append(conversation: int, draft: dict[str, Any], tx: Any) -> Any:
    return tx.append_entry(conversation, draft)


def run(
    session: Session,
    tmp_path: Any,
    drafts: list[Any],
    *,
    rounds: dict[str, list[str]] | None = None,
    tools: tuple[str, ...] = (),
) -> tuple[Wire, dict]:
    """Commit ``drafts`` (messages or raw entry drafts), then one generation.

    ``rounds`` writes the DE08 round index by entry names: an assistant and
    its results in slot order.
    """

    wire = Wire()
    task = definition(tmp_path, wire)
    conversation = session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    ids: dict[str, int] = {}
    for item in drafts:
        name = None
        if type(item) is tuple:
            name, item = item
        draft: dict[str, Any]
        if type(item) is dict:
            draft = {
                key: (ids[value] if key == "head" and value in ids else value)
                for key, value in item.items()
            }
            if "edits" in draft:
                draft["edits"] = [
                    {**edit, "target": ids.get(edit["target"], edit["target"])}
                    for edit in cast(list[dict[str, Any]], draft["edits"])
                ]
        else:
            draft = {"kind": KINDS[type(item)], "model": [encode_canonical(item)]}
        entry = session.commit(partial(_append, conversation, draft))
        if name is not None:
            ids[name] = entry.id
    if rounds:

        def index(tx: Any) -> None:
            document = tx.doc(ORDER_DOC, conversation_id=conversation)
            for parent, results in rounds.items():
                document["rounds"][str(ids[parent])] = [ids[r] for r in results]

        session.commit(index)
    task_id = session.commit(
        lambda tx: tx.create_task(
            task,
            encode_canonical(seed(tmp_path, tools)),
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )
    )
    done, _ = completion(session, task_id)
    scheduler = TaskScheduler(session, [task])
    scheduler.open()
    scheduler.resume()
    current = cast(Any, session.commit(lambda tx: tx.task(task_id))).to_tree()
    assert current["state"]["status"] == "terminal" or done.wait(10)
    record = cast(Any, session.commit(lambda tx: tx.task(task_id))).to_tree()
    entries = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return wire, {"task": record, "entries": [e.to_tree() for e in entries]}


def saved_request(observed: dict) -> Any:
    return cast(Any, decode_canonical(answer(observed)["data"]["request"])).request


def answer(observed: dict) -> dict:
    """The generated answer: the assistant entry carrying its receipt."""

    found_all = [e for e in observed["entries"] if "receipt" in e.get("data", {})]
    assert len(found_all) == 1, observed["task"]["state"]
    (found,) = found_all
    return found


def wire_messages(wire: Wire) -> list[dict]:
    ((_, kwargs),) = wire.calls
    body = kwargs.get("json") or kwargs.get("body")
    if isinstance(body, (bytes, str)):
        body = json.loads(body)
    return body["messages"]


def describe(message: object) -> str:
    if type(message) is AgentUserMessage:
        return f"user:{message.content.value}"
    if type(message) is AgentAssistantMessage:
        return f"assistant:{message.content.value}"
    assert type(message) is AgentToolResultMessage
    return f"result:{message.provider_correlation_id}:{message.content.value}"


def test_the_request_follows_the_newest_head_and_edits(rig, tmp_path):
    wire, observed = run(
        rig,
        tmp_path,
        [
            user("old"),
            ("kept", user("kept")),
            assistant("answer"),
            ("steer", user("steer")),
            {"kind": "summary", "head": "kept", "model": [encode_canonical(user("s"))]},
            {
                "kind": "edit",
                "edits": [
                    {
                        "target": "steer",
                        "action": "replace",
                        "messages": [encode_canonical(user("steer v2"))],
                    }
                ],
            },
            assistant("stopped", stop=AgentStopReason.ABORTED),
            user("next"),
        ],
    )
    assert len(wire.calls) == 1
    request = saved_request(observed)
    assert [describe(m) for m in request.messages] == [
        "user:s",
        "user:kept",
        "assistant:answer",
        "user:steer v2",
        "user:next",
    ]
    generated = answer(observed)
    newest = max(e["id"] for e in observed["entries"] if e is not generated)
    assert generated["data"]["receipt"]["identity"]["cutoff"] == newest
    assert [m["content"] for m in wire_messages(wire) if m["role"] == "user"] == [
        "s",
        "kept",
        "steer v2",
        "next",
    ]


def test_a_cut_off_call_gets_a_synthesized_error_result(rig, tmp_path):
    wire, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            assistant("calling", (("x", "read"), ("y", "read"))),
            result("y", "read", "late y"),
            user("next"),
        ],
    )
    request = saved_request(observed)
    assert [describe(m) for m in request.messages] == [
        "user:go",
        "assistant:calling",
        f"result:x:{MISSING_RESULT_TEXT}",
        "result:y:late y",
        "user:next",
    ]
    missing = request.messages[2]
    assert missing.is_error and dict(missing.details) == {"reason": "missing_result"}
    tools = [m for m in wire_messages(wire) if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tools] == ["x", "y"]


def test_system_entries_become_anchored_request_system_messages(rig, tmp_path):
    baseline = AgentSystemMessage(sections=(("preamble", "You help."),))
    later = AgentSystemMessage(sections=(("cwd", "/repo"),))
    wire, observed = run(
        rig,
        tmp_path,
        [user("first"), baseline, assistant("answer"), user("next"), later],
    )
    request = saved_request(observed)
    assert [describe(m) for m in request.messages] == [
        "user:first",
        "assistant:answer",
        "user:next",
    ]
    assert [(a.position, a.message) for a in request.system_messages] == [
        (0, baseline),
        (3, later),
    ]
    # The replay is the prompt; the ordinary cross-provider projection keeps
    # the later message in place where a model accepts it, else collapses.
    assert request.system_prompt == "You help.\n\n/repo"
    kept = resolve_request_transcript(request, supports_mid_convo=True)
    assert kept.mid_convo is True
    assert kept.leading_text == "You help."
    assert kept.items == (*request.messages, later)
    collapsed = resolve_request_transcript(request, supports_mid_convo=False)
    assert collapsed.mid_convo is False
    assert collapsed.items == request.messages
    (first, *_) = wire_messages(wire)
    assert first == {"role": "system", "content": "You help.\n\n/repo"}


@pytest.mark.parametrize(
    "transcript",
    [
        pytest.param(
            [
                user("go"),
                assistant("c", (("x", "read"),)),
                result("x", "write", "wrong tool"),
                user("next"),
            ],
            id="tool-name-mismatch",
        ),
        pytest.param(
            [user("go"), {"kind": "pi.user", "model": [{"codec_version": 1}]}],
            id="undecodable-model",
        ),
        pytest.param(
            [{"kind": "reset", "head": 10**9}, user("go")],
            id="head-after-marker",
        ),
    ],
)
def test_malformed_transcripts_fail_before_the_provider(rig, tmp_path, transcript):
    wire, observed = run(rig, tmp_path, transcript)
    assert wire.calls == []
    state = observed["task"]["state"]
    assert state["status"] == "terminal"
    assert state["outcome"]["status"] in ("faulted", "failed")
    assert not any("data" in e for e in observed["entries"])


def test_calls_that_share_an_id_take_their_results_in_turn(rig, tmp_path):
    """A provider repeated a call ID and an older pipy stored it. That made
    the session unreadable; answers now get unique IDs when they arrive."""
    wire, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            assistant("c", (("x", "read"), ("x", "read"), ("x", "read"))),
            result("x", "read", "first"),
            result("x", "read", "second"),
            user("next"),
        ],
    )
    assert len(wire.calls) == 1
    assert [describe(m) for m in saved_request(observed).messages] == [
        "user:go",
        "assistant:c",
        "result:x:first",
        "result:x:second",
        f"result:x:{MISSING_RESULT_TEXT}",
        "user:next",
    ]


def test_the_round_index_keeps_a_result_with_its_call(rig, tmp_path):
    """DE08 places a round's results after its assistant, as committed.

    A trailing input keeps the context answerable (DE18d nothing_to_answer).
    """

    wire, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            ("call", assistant("calling", (("x", "read"),))),
            assistant("passive"),
            ("result", result("x", "read", "real x")),
            user("next"),
        ],
        rounds={"call": ["result"]},
    )
    assert [describe(m) for m in saved_request(observed).messages] == [
        "user:go",
        "assistant:calling",
        "result:x:real x",
        "assistant:passive",
        "user:next",
    ]
    assert len(wire.calls) == 1


def test_the_round_index_orders_results_of_calls_that_share_an_id(rig, tmp_path):
    """The second call of an old store's round may have finished first."""
    _, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            ("call", assistant("calling", (("x", "read"), ("x", "bash")))),
            ("late", result("x", "bash", "of bash")),
            ("early", result("x", "read", "of read")),
            user("next"),
        ],
        rounds={"call": ["early", "late"]},
    )
    assert [describe(m) for m in saved_request(observed).messages] == [
        "user:go",
        "assistant:calling",
        "result:x:of read",
        "result:x:of bash",
        "user:next",
    ]


def _declared(*names: str) -> AgentSystemMessage:
    return AgentSystemMessage(
        sections=(("preamble", "P"),),
        tools_added=tuple(
            tool_declaration(ToolDefinition(name, name, {"type": "object"}))
            for name in names
        ),
    )


def test_transcript_tools_must_equal_the_authorized_tools(rig, tmp_path):
    wire, observed = run(
        rig, tmp_path, [user("go"), _declared("read")], tools=("read",)
    )
    assert len(wire.calls) == 1
    assert saved_request(observed).system_messages[0].message == _declared("read")


@pytest.mark.parametrize(
    ("declared", "authorized"),
    [
        (("historical",), ("read",)),
        ((), ("read",)),
        (("read",), ()),
        # Replay collapses a duplicate, but a leading anchor's additions are
        # sent as written (Anthropic), so the tool would be offered twice.
        (("read", "read"), ("read",)),
    ],
)
def test_unauthorized_or_missing_transcript_tools_fail_before_the_provider(
    rig, tmp_path, declared, authorized
):
    wire, observed = run(
        rig, tmp_path, [user("go"), _declared(*declared)], tools=authorized
    )
    assert wire.calls == []
    assert observed["task"]["state"]["outcome"]["status"] == "faulted"


def test_later_rounds_fall_back_to_the_original_seed_prompt(tmp_path):
    initial = seed(tmp_path).request
    stale = replace(
        initial,
        system_prompt="stale replay",
        messages=(user("old"),),
        system_messages=(ProviderSystemMessage(1, _declared()),),
    )
    history = (user("after reset"),)
    fresh = _with_system(stale, history, (), initial)
    assert fresh.system_prompt == initial.system_prompt == "system"
    assert fresh.system_messages == initial.system_messages == ()


def test_an_omitted_rounds_result_goes_to_no_earlier_call(rig, tmp_path):
    """An indexed result belongs to its round, even once an edit drops it."""

    wire, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            assistant("first", (("x", "read"),)),
            user("mid"),
            ("second", assistant("second", (("x", "read"),))),
            ("result", result("x", "read", "second x")),
            {"kind": "edit", "edits": [{"target": "second", "action": "omit"}]},
            user("next"),
        ],
        rounds={"second": ["result"]},
    )
    assert [describe(m) for m in saved_request(observed).messages] == [
        "user:go",
        "assistant:first",
        f"result:x:{MISSING_RESULT_TEXT}",
        "user:mid",
        "user:next",
    ]
    assert len(wire.calls) == 1


def test_a_result_replaced_by_a_system_message_keeps_its_position(rig, tmp_path):
    note = AgentSystemMessage(sections=(("note", "N"),))
    wire, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            ("call", assistant("calling", (("x", "read"),))),
            assistant("passive"),
            ("result", result("x", "read", "real x")),
            {
                "kind": "edit",
                "edits": [
                    {
                        "target": "result",
                        "action": "replace",
                        "messages": [encode_canonical(note)],
                    }
                ],
            },
            # Keeps the context answerable (DE18d nothing_to_answer).
            user("next"),
        ],
        rounds={"call": ["result"]},
    )
    request = saved_request(observed)
    assert [describe(m) for m in request.messages] == [
        "user:go",
        "assistant:calling",
        f"result:x:{MISSING_RESULT_TEXT}",
        "assistant:passive",
        "user:next",
    ]
    assert [(a.position, a.message) for a in request.system_messages] == [(4, note)]
    assert len(wire.calls) == 1


def _anchored(*messages: AgentSystemMessage) -> tuple[ProviderSystemMessage, ...]:
    return tuple(ProviderSystemMessage(0, message) for message in messages)


def _tools_request(tmp_path: Any, authorized: tuple[str, ...], hidden=()) -> Any:
    return replace(seed(tmp_path, authorized).request, hidden_tool_names=hidden)


def test_hidden_tools_pass_and_removed_unauthorized_tools_fail(tmp_path):
    history = (user("go"),)
    hidden = _tools_request(tmp_path, ("read",), ("gone",))
    passed = _with_system(hidden, history, _anchored(_declared("read", "gone")), hidden)
    assert passed.system_messages[0].message == _declared("read", "gone")
    request = _tools_request(tmp_path, ("read",))
    removed = AgentSystemMessage(tools_removed=("historical",))
    with pytest.raises(GenerationError):
        _with_system(
            request,
            history,
            _anchored(_declared("historical", "read"), removed),
            request,
        )


def test_a_removed_declaration_passes_only_as_an_earlier_binding_offered_it(
    tmp_path,
):
    """DE44p: after a catalog change an anchor may still declare a tool a
    later anchor removes, but only as an earlier binding offered it."""
    history = (user("go"),)
    request = _tools_request(tmp_path, ("read",))
    removed = AgentSystemMessage(tools_removed=("historical",))
    anchors = _anchored(_declared("historical", "read"), removed)
    (offered, _read) = _declared("historical", "read").tools_added
    passed = _with_system(request, history, anchors, request, historical=(offered,))
    assert passed.system_messages == anchors
    other = tool_declaration(ToolDefinition("historical", "other", {"type": "object"}))
    with pytest.raises(GenerationError):
        _with_system(request, history, anchors, request, historical=(other,))
    # Not removed later: the current authorization alone decides.
    kept = _anchored(_declared("historical", "read"))
    with pytest.raises(GenerationError):
        _with_system(request, history, kept, request, historical=(offered,))


def test_seed_anchors_must_fit_the_history(tmp_path):
    initial = replace(
        seed(tmp_path).request,
        messages=(user("a"), user("b")),
        system_messages=(ProviderSystemMessage(2, _declared()),),
    )
    with pytest.raises(GenerationError):
        _with_system(initial, (user("after reset"),), (), initial)
    kept = _with_system(initial, (user("a"), user("b")), (), initial)
    assert kept.system_messages == initial.system_messages


@pytest.mark.parametrize(
    ("declared", "authorized", "passes"),
    [
        (("t",), ("t",), True),
        (("t",), (), False),
        ((), ("t",), False),
        (("t", "t"), ("t",), False),
    ],
)
def test_seed_anchors_are_checked_like_transcript_anchors(
    tmp_path, declared, authorized, passes
):
    """DE21: a seed's anchors offer only the authorized tools, in order."""

    request = seed(tmp_path, authorized).request
    seeded = replace(
        request, system_messages=(ProviderSystemMessage(0, _declared(*declared)),)
    )
    if passes:
        fresh = _with_system(request, (user("x"),), (), seeded)
        assert fresh.system_messages == seeded.system_messages
    else:
        with pytest.raises(GenerationError):
            _with_system(request, (user("x"),), (), seeded)
    # A seed without anchors offers its request's tools directly.
    assert _with_system(request, (user("x"),), (), request).system_messages == ()


def test_an_unauthorized_seed_anchor_fails_before_the_provider(rig, tmp_path):
    task_seed = replace(
        seed(tmp_path).request,
        system_messages=(ProviderSystemMessage(0, _declared("t")),),
    )
    wire = Wire()
    task = definition(tmp_path, wire)
    conversation = rig.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    rig.commit(
        partial(
            _append,
            conversation,
            {"kind": "pi.user", "model": [encode_canonical(user("go"))]},
        )
    )
    task_id = rig.commit(
        lambda tx: tx.create_task(
            task,
            encode_canonical(snapshot_provider_request(task_seed)),
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )
    )
    done, _ = completion(rig, task_id)
    scheduler = TaskScheduler(rig, [task])
    scheduler.open()
    scheduler.resume()
    assert done.wait(10)
    record = cast(Any, rig.commit(lambda tx: tx.task(task_id))).to_tree()
    assert wire.calls == []
    assert record["state"]["outcome"]["status"] == "faulted"


def test_an_indexed_call_falls_back_to_a_corrected_window_result(rig, tmp_path):
    wire, observed = run(
        rig,
        tmp_path,
        [
            user("go"),
            ("call", assistant("calling", (("x", "read"),))),
            ("stale", result("x", "read", "stale x")),
            {"kind": "edit", "edits": [{"target": "stale", "action": "omit"}]},
            result("x", "read", "corrected x"),
        ],
        rounds={"call": ["stale"]},
    )
    assert [describe(m) for m in saved_request(observed).messages] == [
        "user:go",
        "assistant:calling",
        "result:x:corrected x",
    ]
    assert len(wire.calls) == 1


def test_undeclared_tools_are_skipped_like_hidden_ones(tmp_path):
    request = replace(
        seed(tmp_path, ("read",)).request, undeclared_tool_names=("script",)
    )
    anchors = _anchored(_declared("read", "script"))
    assert _with_system(request, (user("go"),), anchors, request).system_messages
