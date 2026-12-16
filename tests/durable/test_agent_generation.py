"""DE21c: generation reads the conversation's agent.

Real generations over Memory and SQLite: the agent's sections and offered
tools become ``pi.system`` entries before the request, the request offers
exactly those tools, a call to a tool the request did not offer settles
``tool_unavailable``, and a configuration change after prepare never widens
the prepared request (Pi 1.5.0 ``harness-callers``, ``generation.ts``).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from generation_support import admit, definition, seed
from report_routes import (
    listen,
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_tool_boundaries import MultiRound, isolated, run_idle
from test_tool_execution import KeyedTool

from pipy_harness.native.agent.messages import AgentSystemMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)


@pytest.fixture(name="session", params=["memory", "sqlite"])
def session_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create"),
        on_report=route,
    )
    yield session
    session.close(timeout=10)


def text(key: str, value: str, tag: bool = True) -> PromptSection:
    async def render(_prompt) -> str:
        return value

    return PromptSection(key, render, tag)


class Rig:
    """Ports ``read`` and ``bash``, a registry offering both, a seed
    authorizing ``authorized`` and a generation reading the agent."""

    def __init__(
        self, tmp_path, rounds, authorized=("read", "bash"), sections=(), settings=None
    ):
        self.calls: list[Any] = []
        self.ports = {name: KeyedTool(name, self.calls) for name in ("read", "bash")}
        self.registry: Registry[DurableTool] = Registry()
        self.registry.install(
            Extension(
                "coding",
                tools=tuple(DurableTool(p.definition) for p in self.ports.values()),
                sections=sections,
            )
        )
        self.reports: list[Any] = []
        listen(lambda error, extension: self.reports.append((str(error), extension)))
        self.wire = MultiRound(rounds)
        self.generation = definition(
            tmp_path, self.wire, agent=AgentSource(self.registry, settings)
        )
        self.tool = define_tool_task(
            {
                name: ToolRegistration(port, "fixture", "1")
                for name, port in self.ports.items()
            },
            workspace_root=tmp_path,
        )
        self.seed = snapshot_provider_request(
            replace(
                seed(tmp_path).request,
                system_prompt="",
                available_tools=tuple(self.ports[n].definition for n in authorized),
            )
        )

    def run(self, session, change=None):
        conversation, _, task = admit(session, self.generation, self.seed)
        if change is not None:
            session.commit(lambda tx: configure(tx, conversation, change))
        self.scheduler = run_idle(session, [self.generation, self.tool])
        record = next(r.to_tree() for r in self.scheduler.inspect() if r.id == task)
        return conversation, record


def entries(session, conversation) -> list[dict]:
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return [e.to_tree() for e in sorted(found, key=lambda e: e.id)]


def requests(rows) -> list[Any]:
    return [
        cast(Any, decode_canonical(row["data"]["request"])).request
        for row in rows
        if row["kind"] == "pi.assistant"
    ]


def wire_tools(wire, index=0) -> list[str]:
    body = wire.calls[index][1].get("json") or wire.calls[index][1].get("body")
    return [tool["function"]["name"] for tool in body.get("tools", [])]


def test_agent_sections_and_tools_become_system_entries_before_the_request(
    session, tmp_path
):
    rig = Rig(tmp_path, ((),), sections=(text("preamble", "You code.", tag=False),))
    change = AgentChange(instructions="Be terse.", model_tools=["bash", "read"])
    conversation, record = rig.run(session, change)
    assert record["state"]["outcome"]["status"] == "completed", record
    rows = entries(session, conversation)
    assert [row["kind"] for row in rows] == ["pi.user", "pi.system", "pi.assistant"]
    system = decode_canonical(rows[1]["model"][0])
    assert system == AgentSystemMessage(
        sections=(
            ("preamble", "You code."),
            ("instructions", "<instructions>\nBe terse.\n</instructions>"),
        ),
        tools_added=tuple(
            tool_declaration(rig.ports[n].definition) for n in ("bash", "read")
        ),
    )
    (request,) = requests(rows)
    assert [t.name for t in request.available_tools] == ["bash", "read"]
    assert (
        request.system_prompt
        == "You code.\n\n<instructions>\nBe terse.\n</instructions>"
    )
    assert wire_tools(rig.wire) == ["bash", "read"]


def test_an_unchanged_agent_appends_no_further_system_entry(session, tmp_path):
    rig = Rig(tmp_path, (("read",), ()), sections=(text("cwd", "/repo"),))
    conversation, record = rig.run(session, AgentChange(model_tools=["read"]))
    assert record["state"]["outcome"]["status"] == "completed", record
    kinds = [row["kind"] for row in entries(session, conversation)]
    assert kinds == [
        "pi.user",
        "pi.system",
        "pi.assistant",
        "pi.tool-result",
        "pi.assistant",
    ]
    assert len(rig.calls) == 1


def test_a_call_to_a_tool_the_request_did_not_offer_is_unavailable(session, tmp_path):
    rig = Rig(tmp_path, (("bash",), ()))
    conversation, record = rig.run(session, AgentChange(model_tools=["read"]))
    assert record["state"]["outcome"]["status"] == "completed", record
    assert rig.calls == []
    result = next(
        decode_canonical(row["model"][0])
        for row in entries(session, conversation)
        if row["kind"] == "pi.tool-result"
    )
    # DE25a: its own flagged task settles it (Pi 1.5 U46).
    assert result.is_error
    assert result.content.value == (
        "<harness>\n[error (tool_unavailable)] Tool bash is not available\n</harness>"
    )
    (task,) = [
        r.to_tree() for r in rig.scheduler.inspect() if r.to_tree()["kind"] == "pi.tool"
    ]
    assert task["input"]["unoffered"] is True
    assert wire_tools(rig.wire, 0) == wire_tools(rig.wire, 1) == ["read"]


def test_a_disabled_tool_is_neither_offered_nor_brought_back(session, tmp_path):
    rig = Rig(tmp_path, ((),))
    change = AgentChange(tools=["read"], model_tools=["bash", "read"])
    conversation, record = rig.run(session, change)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert wire_tools(rig.wire) == ["read"]


def test_the_agent_cannot_offer_a_tool_the_seed_does_not_authorize(session, tmp_path):
    rig = Rig(tmp_path, (("bash",), ()), authorized=("read",))
    conversation, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert rig.calls == []
    assert wire_tools(rig.wire, 0) == ["read"]
    (system,) = [
        decode_canonical(row["model"][0])
        for row in entries(session, conversation)
        if row["kind"] == "pi.system"
    ]
    assert [tool.name for tool in system.tools_added] == ["read"]


@pytest.mark.parametrize(
    ("model", "status", "calls"),
    [
        (ModelRef("other", "model"), "faulted", 0),
        (ModelRef("openai", "gpt-test"), "completed", 1),
    ],
)
def test_a_configured_model_other_than_the_generations_faults_first(
    session, tmp_path, model, status, calls
):
    rig = Rig(tmp_path, ((),))
    _, record = rig.run(session, AgentChange(model=model))
    assert record["state"]["outcome"]["status"] == status, record
    assert len(rig.wire.calls) == calls


class Reconfiguring(MultiRound):
    """Widens the offer while the first request is in flight."""

    def __init__(self, rounds, session_ref):
        super().__init__(rounds)
        self.session_ref = session_ref

    def post_json(self, url, **kwargs):
        if not self.calls:
            session, conversation = self.session_ref
            session.commit(
                lambda tx: configure(tx, conversation, AgentChange(model_tools=None))
            )
        return super().post_json(url, **kwargs)


def test_a_change_during_a_request_does_not_widen_it(session, tmp_path):
    rig = Rig(tmp_path, ((),))
    reference: list[Any] = []
    rig.wire = Reconfiguring((("bash",), ()), reference)
    rig.generation = definition(tmp_path, rig.wire, agent=AgentSource(rig.registry))
    conversation, _, task = admit(session, rig.generation, rig.seed)
    session.commit(
        lambda tx: configure(tx, conversation, AgentChange(model_tools=["read"]))
    )
    reference.extend((session, conversation))
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert record["state"]["outcome"]["status"] == "completed", record
    # The prepared request offered only read: the bash call is unavailable.
    assert rig.calls == []
    assert wire_tools(rig.wire, 0) == ["read"]
    # The next prepare reads the widened agent.
    assert wire_tools(rig.wire, 1) == ["read", "bash"]


def test_a_failing_section_is_reported_with_its_extension(session, tmp_path):
    async def broken(_prompt) -> str:
        raise RuntimeError("section failed")

    rig = Rig(tmp_path, ((),), sections=(PromptSection("broken", broken),))
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert rig.reports == [("section failed", "coding")]


# ── review round 1 ──────────────────────────────────────────────────────


def _admission(seed_tools, request_tools, calls):
    """A parent, its round's assistant entry and the children for ``calls``."""

    from pipy_harness.native.agent import (
        AgentAssistantMessage,
        AgentToolCall,
        ProductContent,
    )
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.records import EntryRecord

    def snapshot(tools):
        return snapshot_provider_request(replace(base.request, available_tools=tools))

    base = seed(Path("/tmp/w"))
    assistant = AgentAssistantMessage(
        ProductContent("x"),
        tool_calls=tuple(
            AgentToolCall(f"c{i}", name, ProductContent("{}"))
            for i, name in enumerate(calls)
        ),
    )
    entry = EntryRecord(
        {
            "id": 5,
            "conversationId": 1,
            "kind": "pi.assistant",
            "model": [encode_canonical(assistant)],
            "data": {"request": encode_canonical(snapshot(request_tools))},
        }
    )
    parent = {"input": encode_canonical(snapshot(seed_tools))}
    children = [
        {"input": {"kind": "model", "assistant": 5, "callId": f"c{i}"}}
        for i, _ in enumerate(calls)
    ]
    return parent, children, (entry,)


def test_tool_admission_refuses_a_saved_request_beyond_the_seed():
    from pipy_harness.native.durable.scheduler import UnsupportedTaskExecution
    from pipy_harness.native.durable.scheduler_tool_admission import tool_inputs

    read, bash = (KeyedTool(n, []).definition for n in ("read", "bash"))
    tool_inputs(*_admission((read, bash), (read,), ("read",)))
    with pytest.raises(UnsupportedTaskExecution, match="grant"):
        tool_inputs(*_admission((read,), (read, bash), ("bash",)))
    # A round's presented description stays within the grant (DE44zj): the
    # ordinary loadout presents each round's descriptions; what is callable
    # (name, schema, schema mode) is the grant.
    presented = replace(bash, description="other")
    tool_inputs(*_admission((read, bash), (read, presented), ("bash",)))
    changed = replace(
        bash, input_schema={"type": "object", "properties": {"y": {"type": "string"}}}
    )
    with pytest.raises(UnsupportedTaskExecution, match="grant"):
        tool_inputs(*_admission((read, bash), (read, changed), ("bash",)))


def test_registry_metadata_beyond_the_model_declaration_is_offered(session, tmp_path):
    rig = Rig(tmp_path, ((),))
    rig.registry.install(
        Extension(
            "coding",
            tools=tuple(
                DurableTool(replace(p.definition, prompt_snippet=f"Use {n}"))
                for n, p in rig.ports.items()
            ),
        )
    )
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert wire_tools(rig.wire) == ["read", "bash"]


def test_a_reset_while_sections_render_ends_with_nothing_to_answer(session, tmp_path):
    holder: list[int] = []

    async def resetting(_prompt) -> str:
        await asyncio.to_thread(
            session.commit,
            lambda tx: tx.append_entry(holder[0], {"kind": "reset", "head": "self"}),
        )
        return "rendered"

    rig = Rig(tmp_path, ((),), sections=(PromptSection("late", resetting),))
    conversation, _, task = admit(session, rig.generation, rig.seed)
    holder.append(conversation)
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert rig.wire.calls == []
    assert record["state"]["outcome"]["status"] != "faulted", record
    kinds = [row["kind"] for row in entries(session, conversation)]
    assert "pi.system" not in kinds


def test_an_agent_without_system_messages_sends_no_seed_prompt(session, tmp_path):
    rig = Rig(tmp_path, ((),))
    rig.seed = snapshot_provider_request(
        replace(rig.seed.request, system_prompt="seed prompt")
    )
    conversation, record = rig.run(session, AgentChange(model_tools=[]))
    assert record["state"]["outcome"]["status"] == "completed", record
    (request,) = requests(entries(session, conversation))
    assert request.system_prompt == "" and request.available_tools == ()


def test_an_earlier_wider_offer_does_not_fault_a_narrower_seed(session, tmp_path):
    from generation_support import completion

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import message_entry

    rig = Rig(tmp_path, ((), ()))
    conversation, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    narrow = snapshot_provider_request(
        replace(rig.seed.request, available_tools=(rig.ports["read"].definition,))
    )

    def second(tx: Any) -> int:
        tx.append_entry(
            conversation, message_entry(AgentUserMessage(ProductContent("again")))
        )
        return tx.create_task(
            rig.generation,
            encode_canonical(narrow),
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )

    task = session.commit(second)
    done, _ = completion(session, task)
    rig.scheduler.resume()
    assert done.wait(10)
    final = session.commit(lambda tx: tx.task(task)).to_tree()
    assert final["state"]["outcome"]["status"] == "completed", final
    assert wire_tools(rig.wire, 1) == ["read"]
    systems = [
        decode_canonical(row["model"][0])
        for row in entries(session, conversation)
        if row["kind"] == "pi.system"
    ]
    assert systems[-1].tools_removed == ("bash",)


def test_settings_are_read_once_per_agent_phase(session, tmp_path):
    reads: list[int] = []

    def settings() -> HarnessSettings:
        reads.append(1)
        return HarnessSettings()

    rig = Rig(tmp_path, (("read",), ()))
    rig.generation = definition(
        tmp_path, rig.wire, agent=AgentSource(rig.registry, settings)
    )
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    # Two rounds: prepare and request each resolve the agent once, the
    # tool task's call phase once for its hooks (DE22), and the final
    # answer's settle once to ask whether afterRun is selected (DE22d2);
    # the tool-calling answer's settle once for its round mode (DE25a), and
    # the tools phase once for maxTurns and afterRun (DE25b1).
    assert len(reads) == 8, len(reads)


# ── review round 2 ──────────────────────────────────────────────────────


def _second_task(session, rig, conversation, task_seed):
    from generation_support import completion

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import message_entry

    def second(tx: Any) -> int:
        tx.append_entry(
            conversation, message_entry(AgentUserMessage(ProductContent("again")))
        )
        return tx.create_task(
            rig.generation,
            encode_canonical(task_seed),
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )

    task = session.commit(second)
    done, _ = completion(session, task)
    rig.scheduler.resume()
    assert done.wait(10)
    return session.commit(lambda tx: tx.task(task)).to_tree()


def test_an_updated_declaration_under_the_same_name_replaces_the_old(session, tmp_path):
    rig = Rig(tmp_path, ((), ()))
    conversation, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    newer = replace(rig.ports["read"].definition, description="read v2")
    rig.registry.install(
        Extension(
            "coding",
            tools=(DurableTool(newer), DurableTool(rig.ports["bash"].definition)),
        )
    )
    updated = snapshot_provider_request(
        replace(rig.seed.request, available_tools=(newer, rig.ports["bash"].definition))
    )
    final = _second_task(session, rig, conversation, updated)
    assert final["state"]["outcome"]["status"] == "completed", final
    body = rig.wire.calls[1][1].get("json") or rig.wire.calls[1][1].get("body")
    described = {
        t["function"]["name"]: t["function"]["description"] for t in body["tools"]
    }
    assert described == {"read": "read v2", "bash": "bash"}


def test_a_reset_and_new_input_while_rendering_renders_again(session, tmp_path):
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.durable.generation import message_entry

    holder: list[int] = []
    renders: list[int] = []

    async def resetting(_prompt) -> str:
        renders.append(1)
        if len(renders) == 1:

            def reset(tx: Any) -> None:
                tx.append_entry(holder[0], {"kind": "reset", "head": "self"})
                tx.append_entry(
                    holder[0],
                    message_entry(AgentUserMessage(ProductContent("after reset"))),
                )

            await asyncio.to_thread(session.commit, reset)
        return "rendered"

    rig = Rig(tmp_path, ((),), sections=(PromptSection("late", resetting),))
    conversation, _, task = admit(session, rig.generation, rig.seed)
    holder.append(conversation)
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert len(renders) == 2
    kinds = [row["kind"] for row in entries(session, conversation)]
    # One complete baseline, written after the reset that rendering saw.
    assert kinds == ["pi.user", "reset", "pi.user", "pi.system", "pi.assistant"]


def test_a_failing_section_keeps_text_committed_while_it_rendered(session, tmp_path):
    from pipy_harness.native.durable.canonical_codec import encode_canonical

    holder: list[int] = []
    attempts: list[int] = []

    def shown(value: str) -> dict:
        message = AgentSystemMessage(sections=(("flaky", value),))
        return {"kind": "pi.system", "model": [encode_canonical(message)]}

    async def flaky(_prompt) -> str:
        attempts.append(1)
        if len(attempts) == 1:
            await asyncio.to_thread(
                session.commit, lambda tx: tx.append_entry(holder[0], shown("new"))
            )
        raise RuntimeError("render failed")

    rig = Rig(tmp_path, ((),), sections=(PromptSection("flaky", flaky),))
    conversation, _, task = admit(session, rig.generation, rig.seed)
    holder.append(conversation)
    session.commit(lambda tx: tx.append_entry(conversation, shown("old")))
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert record["state"]["outcome"]["status"] == "completed", record
    (request,) = requests(entries(session, conversation))
    assert request.system_prompt == "new"


def test_a_registry_copy_with_another_schema_mode_is_still_offered(session, tmp_path):
    rig = Rig(tmp_path, ((),))
    rig.registry.install(
        Extension(
            "coding",
            tools=tuple(
                DurableTool(replace(p.definition, schema_mode="foreign"))
                for p in rig.ports.values()
            ),
        )
    )
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert wire_tools(rig.wire) == ["read", "bash"]


# ── review round 3 (fixed after the last review round) ──────────────────


def test_the_last_render_keeps_the_newest_committed_text(session, tmp_path):
    from pipy_harness.native.durable.canonical_codec import encode_canonical

    holder: list[int] = []
    attempts: list[int] = []

    def shown(value: str) -> dict:
        message = AgentSystemMessage(sections=(("flaky", value),))
        return {"kind": "pi.system", "model": [encode_canonical(message)]}

    async def flaky(_prompt) -> str:
        attempts.append(1)
        value = f"v{len(attempts)}"
        if len(attempts) < 3:
            await asyncio.to_thread(
                session.commit, lambda tx: tx.append_entry(holder[0], shown(value))
            )
        raise RuntimeError("render failed")

    rig = Rig(tmp_path, ((),), sections=(PromptSection("flaky", flaky),))
    conversation, _, task = admit(session, rig.generation, rig.seed)
    holder.append(conversation)
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert len(attempts) == 3
    (request,) = requests(entries(session, conversation))
    assert request.system_prompt == "v2"


def test_an_in_place_redeclaration_keeps_the_tool_order(session, tmp_path):
    from pipy_harness.native.durable.canonical_codec import encode_canonical

    rig = Rig(tmp_path, ((),))
    read, bash = rig.ports["read"].definition, rig.ports["bash"].definition
    newer = replace(read, description="read v2")
    rig.registry.install(
        Extension("coding", tools=(DurableTool(newer), DurableTool(bash)))
    )
    rig.seed = snapshot_provider_request(
        replace(rig.seed.request, available_tools=(newer, bash))
    )

    def system(*tools: Any) -> dict:
        message = AgentSystemMessage(
            tools_added=tuple(tool_declaration(t) for t in tools)
        )
        return {"kind": "pi.system", "model": [encode_canonical(message)]}

    conversation, _, task = admit(session, rig.generation, rig.seed)
    session.commit(lambda tx: tx.append_entry(conversation, system(read, bash)))
    session.commit(lambda tx: tx.append_entry(conversation, system(newer)))
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert wire_tools(rig.wire) == ["read", "bash"]


# ── DE21 follow-ups (coordinator decisions 2026-12-02) ──────────────────


def _shown(key: str, value: str) -> dict:
    from pipy_harness.native.durable.canonical_codec import encode_canonical

    message = AgentSystemMessage(sections=((key, value),))
    return {"kind": "pi.system", "model": [encode_canonical(message)]}


def test_a_context_moving_during_the_last_render_ends_retryable(session, tmp_path):
    """Decision 1: when the context still moved after the last render, the
    generation ends with a retryable failure and writes no stale section."""

    holder: list[int] = []
    renders: list[int] = []

    async def updating(_prompt) -> str:
        renders.append(1)
        value = f"external v{len(renders)}"
        await asyncio.to_thread(
            session.commit,
            lambda tx: tx.append_entry(holder[0], _shown("late", value)),
        )
        return "rendered before the update"

    rig = Rig(tmp_path, ((),), sections=(PromptSection("late", updating),))
    conversation, _, task = admit(session, rig.generation, rig.seed)
    holder.append(conversation)
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert len(renders) == 3
    assert rig.wire.calls == []
    outcome = record["state"]["outcome"]
    assert outcome["status"] == "failed", record
    assert outcome["error"]["detail"] == {"reason": "context_changed"}
    rows = entries(session, conversation)
    assert "pi.assistant" not in [row["kind"] for row in rows]
    # Only the three external updates: nothing rendered before them landed.
    systems = [row for row in rows if row["kind"] == "pi.system"]
    assert len(systems) == 3
    texts = [cast(Any, decode_canonical(row["model"][0])).sections for row in systems]
    assert texts == [(("late", f"external v{n}"),) for n in (1, 2, 3)]


@pytest.mark.parametrize("reordered", [True, False])
def test_a_baseline_keeps_an_application_system_message_and_stops(
    session, tmp_path, reordered
):
    """Decision 2 (Pi parity): after a head marker with no ``pi.system``
    entry, the baseline omits only ``pi.system`` entries. An application
    entry in range that declares the tools in another order keeps its
    declarations, so the replayed order differs from the agent's offer and
    the generation stops before the provider, as Pi's planner would. The
    same agent offering the application entry's order answers."""

    from pipy_harness.native.durable.canonical_codec import encode_canonical

    rig = Rig(tmp_path, ((),))
    read, bash = rig.ports["read"].definition, rig.ports["bash"].definition
    # The agent offers bash before read; the application entry declared
    # read before bash.
    offer = (bash, read) if reordered else (read, bash)
    rig.registry.install(
        Extension("coding", tools=tuple(DurableTool(t) for t in offer))
    )
    conversation, entry, task = admit(session, rig.generation, rig.seed)
    declared = AgentSystemMessage(
        tools_added=(tool_declaration(read), tool_declaration(bash))
    )
    session.commit(
        lambda tx: tx.append_entry(
            conversation, {"kind": "app.note", "model": [encode_canonical(declared)]}
        )
    )
    session.commit(
        lambda tx: tx.append_entry(conversation, {"kind": "summary", "head": entry})
    )
    scheduler = run_idle(session, [rig.generation, rig.tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    kinds = [row["kind"] for row in entries(session, conversation)]
    if not reordered:
        assert record["state"]["outcome"]["status"] == "completed", record
        assert wire_tools(rig.wire) == ["read", "bash"]
        return
    assert rig.wire.calls == []
    assert record["state"]["outcome"] == {
        "status": "faulted",
        "error": {"message": "Durable generation is incompatible"},
    }
    # The baseline was committed (one commit before the request checkpoint).
    assert kinds == ["pi.user", "app.note", "summary", "pi.system"]


class Reloading(MultiRound):
    """Reloads the registry while the first request is in flight (P26)."""

    def __init__(self, rounds, reload):
        super().__init__(rounds)
        self.reload = reload

    def post_json(self, url, **kwargs):
        if not self.calls:
            self.reload()
        return super().post_json(url, **kwargs)


def test_a_reload_during_a_request_hands_over_at_the_next_request(session, tmp_path):
    """Pi 1.5.0 ``examples/09-registry-reload.ts``: a phase that already
    started keeps the snapshot it took, the next phase uses the new code.
    The request in flight keeps the old tools and sections; the request
    after the tool round offers the replacement's."""
    old = text("preamble", "You code.", tag=False)
    rig = Rig(tmp_path, (("read",), ()), sections=(old,))
    read = rig.ports["read"]
    replacement = Extension(
        "coding",
        tools=(DurableTool(read.definition),),
        sections=(text("preamble", "You code, v2.", tag=False),),
    )
    rig.wire = Reloading(rig.wire.rounds, lambda: rig.registry.install(replacement))
    rig.generation = definition(tmp_path, rig.wire, agent=AgentSource(rig.registry))
    conversation, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    # The call the in-flight response made ran once.
    assert len(rig.calls) == 1
    assert wire_tools(rig.wire, 0) == ["read", "bash"]
    assert wire_tools(rig.wire, 1) == ["read"]
    first, second = requests(entries(session, conversation))
    assert [t.name for t in first.available_tools] == ["read", "bash"]
    assert [t.name for t in second.available_tools] == ["read"]
    assert "v2" not in first.system_prompt
    assert "You code, v2." in second.system_prompt
