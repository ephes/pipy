"""DE21b: extension registry, host settings and agent resolution.

Ports Pi 1.5.0 ``harness-registry.test.ts`` and the resolution half of
``harness-callers.test.ts`` (pin ``f9a26365``). The ``pi.agent`` document
cases run over Memory, SQLite and a SQLite reopen.
"""

from __future__ import annotations

import asyncio
from collections import UserList
from contextlib import closing
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Literal

import pytest

from pipy_harness.native.durable.agent import (
    AGENT_DOC,
    AgentChange,
    ListEdit,
    ModelRef,
    aconfigure,
    add_tool_names,
    agent_hooks,
    configure,
    copy_owner_agent,
    resolve_agent,
    section_extension,
    tool_extension,
)
from pipy_harness.native.durable.agent_settings import (
    HarnessSettings,
    current_settings,
    resolve_settings,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import (
    Extension,
    Hook,
    Registry,
    RegistrySnapshot,
    WrapSection,
    WrapTool,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str = ""
    callers: tuple[Literal["model", "tools"], ...] | None = None
    deferred: bool = False


class StrEnumName(StrEnum):
    BASH = "bash"
    HIGH = "high"


def tool(name: str, **extra: Any) -> Tool:
    return Tool(name, extra.pop("description", f"{name} tool"), **extra)


def section(key: str, text: str, tag: bool = True) -> PromptSection:
    async def render(_prompt) -> str:
        return text

    return PromptSection(key, render, tag)


def task(name: str, version: int = 1) -> Any:
    async def run(*_: Any) -> None:
        return None

    return define_task(
        name, version, lambda _input: {"phase": "run"}, {"run": run}, run
    )


def names(items: Any) -> list[str]:
    return [item.name for item in items]


def resolve(state, snapshot, settings=None, reports=None):
    sink = [] if reports is None else reports
    return resolve_agent(
        state,
        snapshot,
        resolve_settings(settings),
        lambda error, extension: sink.append((error, extension)),
    )


def rendered(agent) -> list[tuple[str, str | None]]:
    async def all_sections():
        return [(item.key, await item.render(None)) for item in agent.sections]

    return asyncio.run(all_sections())


# ── registry ────────────────────────────────────────────────────────────


def test_installs_replaces_in_place_and_uninstalls_by_name():
    registry: Registry[Tool] = Registry()
    seen: list[str] = []
    registry.subscribe(
        lambda: seen.append(",".join(names(registry.snapshot().installed())))
    )
    a = Extension("a", tools=(tool("read", description="Read files"),))
    b = Extension("b", tools=(tool("read"), tool("bash")))
    registry.install(a)
    registry.install(b)
    before = registry.snapshot()
    a2 = Extension("a", tools=(tool("grep"),))
    registry.install(a2)
    assert names(registry.snapshot().installed()) == ["a", "b"]
    assert registry.snapshot().extension("a") is a2
    assert [f"{t.name}@{e.name}" for e, t in registry.snapshot().tools()] == [
        "grep@a",
        "read@b",
        "bash@b",
    ]
    # Old snapshots stay as they were.
    assert before.extension("a") is a
    assert before.tools()[0][1].description == "Read files"
    # Uninstall matches the name, whichever object; a later install appends.
    registry.uninstall(a)
    registry.uninstall(a)
    assert names(registry.snapshot().installed()) == ["b"]
    registry.install(a)
    assert names(registry.snapshot().installed()) == ["b", "a"]
    assert seen == ["a", "a,b", "a,b", "b", "b,a"]


@pytest.mark.parametrize(
    ("extension", "message"),
    [
        (Extension("x", tools=(tool("read"), tool("read"))), "two tools named read"),
        (
            Extension("x", sections=(section("a", "1"), section("a", "2"))),
            "two sections",
        ),
        (Extension("x", sections=(section("Bad Key", ""),)), "must match"),
        (Extension("x", sections=(section("", "", tag=False),)), "without a key"),
        (Extension("x", sections=(section("instructions", ""),)), "reserved"),
        (Extension("x", tasks=(task("pi.generation"),)), "already installed"),
        (Extension("x", tasks=(task("pi.compaction"),)), "already installed"),
        (Extension("x", tasks=(task("app.index"),)), "already installed"),
    ],
)
def test_an_invalid_install_publishes_nothing(extension, message):
    registry: Registry[Tool] = Registry()
    registry.install(Extension("tasks", tasks=(task("app.index"),)))
    published: list[int] = []
    registry.subscribe(lambda: published.append(1))
    before = registry.snapshot()
    with pytest.raises((TypeError, ValueError), match=message):
        registry.install(extension)
    assert registry.snapshot() is before
    assert published == []


def test_replacing_the_holder_of_a_task_name_is_valid():
    registry: Registry[Tool] = Registry()
    registry.install(Extension("tasks", tasks=(task("app.index"),)))
    registry.install(Extension("tasks", tasks=(task("app.index", 2),)))
    found = registry.snapshot().task("app.index")
    assert found is not None and found.version == 2


def test_the_built_in_task_names_are_always_held():
    registry: Registry[Tool] = Registry()
    builtins = ["pi.generation", "pi.tool", "pi.compaction"]
    assert registry.snapshot().installed() == ()
    assert list(registry.snapshot().task_names()) == builtins
    custom = task("app.custom")
    registry.install(Extension("custom", tasks=(custom,)))
    assert list(registry.snapshot().task_names()) == [*builtins, "app.custom"]
    assert registry.snapshot().task("app.custom") is custom
    registry.uninstall("custom")
    assert registry.snapshot().task("app.custom") is None


def test_an_unsubscribed_listener_is_not_called():
    registry: Registry[Tool] = Registry()
    calls: list[int] = []
    stop = registry.subscribe(lambda: calls.append(1))
    registry.install(Extension("a"))
    stop()
    stop()
    registry.install(Extension("b"))
    assert calls == [1]


# ── settings ────────────────────────────────────────────────────────────


def test_a_progress_interval_given_as_none_keeps_its_default():
    settings = HarnessSettings(
        progress={"partialIntervalMs": None, "outputIntervalMs": 250}
    )
    assert dict(resolve_settings(settings).progress) == {
        "partialIntervalMs": 100,
        "outputIntervalMs": 250,
        "persistWithinMs": 1000,
    }


def test_settings_defaults_merge_field_by_field():
    resolved = resolve_settings(
        HarnessSettings(retry={"maxRetries": 7}, restart_limit=2.9)
    )
    assert dict(resolved.retry) == {
        "enabled": True,
        "maxRetries": 7,
        "baseDelayMs": 2000,
        "maxAgentDelayMs": 60000,
    }
    assert resolved.restart_limit == 2
    assert resolve_settings(HarnessSettings(restart_limit=0)).restart_limit == 5
    assert resolve_settings(None).after_failed_run == "keep"
    assert resolve_settings(None).tool_execution == "parallel"


def test_a_settings_getter_is_read_at_every_call():
    current = HarnessSettings(stream={"timeoutMs": 1000})
    read = current_settings(lambda: current)
    assert read().stream["timeoutMs"] == 1000
    current = HarnessSettings(stream={"timeoutMs": 2000})
    assert read().stream["timeoutMs"] == 2000
    fixed = current_settings(current)
    current = HarnessSettings()
    assert fixed().stream["timeoutMs"] == 2000


# ── agent resolution ────────────────────────────────────────────────────

READ, BASH, EDIT = tool("read"), tool("bash"), tool("edit")
CODING = Extension(
    "coding",
    tools=(READ, BASH, EDIT),
    sections=(section("preamble", "You code.", tag=False), section("cwd", "/repo")),
)
SKILLS: Extension[Tool] = Extension("skills", sections=(section("skills", "S"),))
REVIEWER: Extension[Tool] = Extension(
    "reviewer", sections=(section("role", "Review."),)
)


def snapshot_of(*extensions: Extension[Tool]) -> RegistrySnapshot[Tool]:
    registry: Registry[Tool] = Registry()
    for extension in extensions:
        registry.install(extension)
    return registry.snapshot()


def test_selects_the_default_a_list_or_the_default_edited():
    snapshot = snapshot_of(CODING, SKILLS, REVIEWER)
    assert names(resolve(None, snapshot).extensions) == ["coding", "skills", "reviewer"]
    settings = HarnessSettings(extensions=(CODING, SKILLS))
    assert names(resolve({}, snapshot, settings).extensions) == ["coding", "skills"]
    listed = {"extensions": ["reviewer", "coding"]}
    assert names(resolve(listed, snapshot, settings).extensions) == [
        "reviewer",
        "coding",
    ]
    edited = {
        "extensions": {"add": ["reviewer", "coding", "gone"], "remove": ["skills"]}
    }
    assert names(resolve(edited, snapshot, settings).extensions) == [
        "coding",
        "reviewer",
    ]
    # An old object stands for its name: the installed extension is selected.
    stale = HarnessSettings(extensions=(Extension("skills"), SKILLS))
    assert resolve({}, snapshot, stale).extensions == (SKILLS,)


def test_uninstalled_names_resolve_again_once_installed():
    registry: Registry[Tool] = Registry()
    registry.install(CODING)
    state = {"extensions": ["coding", "skills"]}
    assert names(resolve(state, registry.snapshot()).extensions) == ["coding"]
    registry.install(SKILLS)
    assert names(resolve(state, registry.snapshot()).extensions) == [
        "coding",
        "skills",
    ]


def test_same_name_tools_replace_in_place_the_winner_is_wrapped_then_filtered():
    calls: list[str] = []

    def grep_wrapper(_inner: Tool) -> Tool:
        calls.append("grep")
        return tool("grep")

    venv = Extension("venv", tools=(tool("bash", description="venv bash"),))
    timing = Extension(
        "timing",
        wraps=(
            WrapTool(
                "bash", lambda t: replace(t, description=f"{t.description} (timed)")
            ),
            WrapTool("bash", lambda t: replace(t, description=f"{t.description} [2]")),
            # No grep is selected: the wrapper does nothing and reports nothing.
            WrapTool("grep", grep_wrapper),
        ),
    )
    snapshot = snapshot_of(CODING, venv, timing)
    reports: list[Any] = []
    agent = resolve(None, snapshot, reports=reports)
    assert [(t.name, t.description) for t in agent.tools] == [
        ("read", "read tool"),
        ("bash", "venv bash (timed) [2]"),
        ("edit", "edit tool"),
    ]
    assert reports == [] and calls == []
    filtered = resolve({"tools": ["edit", "missing", "read", "edit"]}, snapshot)
    assert names(filtered.tools) == ["edit", "read"]
    removed = resolve({"tools": {"remove": ["bash"]}}, snapshot)
    assert names(removed.tools) == ["read", "edit"]


def test_a_wrapper_that_raises_or_renames_drops_its_target_and_is_reported():
    def fail(message: str):
        def wrapper(_inner: Any) -> Any:
            raise RuntimeError(message)

        return wrapper

    broken = Extension(
        "broken",
        wraps=(
            WrapTool("read", fail("wrapper failed")),
            WrapTool("edit", lambda t: replace(t, name="renamed")),
            WrapSection("cwd", fail("section wrapper failed")),
        ),
    )
    reports: list[Any] = []
    agent = resolve(None, snapshot_of(CODING, broken), reports=reports)
    assert names(agent.tools) == ["bash"]
    assert [s.key for s in agent.sections] == ["preamble"]
    assert [(str(error), extension) for error, extension in reports] == [
        ("wrapper failed", "broken"),
        ("Wrapper renamed edit to renamed", "broken"),
        ("section wrapper failed", "broken"),
    ]


def test_an_untagged_section_s_key_is_free_text():
    """Pi 1.9: only a tagged section's key names a tag in the prompt."""
    registry: Registry[Tool] = Registry()
    free = section("Project notes (v2)", "Notes.", tag=False)
    registry.install(Extension("x", sections=(free,)))
    (extension,) = registry.snapshot().installed()
    assert [s.key for s in extension.sections] == ["Project notes (v2)"]


def test_sections_order_by_extension_and_instructions_render_last_unwrapped():
    def exclaim(inner: PromptSection) -> PromptSection:
        async def render(prompt) -> str | None:
            return f"{await inner.render(prompt)}!"

        return replace(inner, render=render)

    def never(_inner: PromptSection) -> PromptSection:
        raise AssertionError("instructions are not wrapped")

    override = Extension(
        "override",
        sections=(section("preamble", "You review.", tag=False),),
        wraps=(WrapSection("cwd", exclaim), WrapSection("instructions", never)),
    )
    reports: list[Any] = []
    agent = resolve(
        {"instructions": "Be terse."},
        snapshot_of(CODING, SKILLS, override),
        reports=reports,
    )
    assert rendered(agent) == [
        ("preamble", "You review."),
        ("cwd", "/repo!"),
        ("skills", "S"),
        ("instructions", "Be terse."),
    ]
    assert agent.sections[-1].tag is True
    assert reports == []
    assert section_extension(agent, "cwd") == "override"
    assert section_extension(agent, "skills") == "skills"
    assert tool_extension(agent, "bash") == "coding"
    assert tool_extension(agent, "missing") is None


def test_hooks_follow_extension_order_and_fields_take_defaults():
    first, second, on_yield = object(), object(), object()
    a = Extension("a", hooks=(Hook("pi.tool", first), Hook("pi.generation", on_yield)))
    b = Extension("b", hooks=(Hook("pi.tool", second),))
    snapshot = snapshot_of(a, b)
    assert agent_hooks(resolve(None, snapshot), "pi.tool") == [
        ("a", first),
        ("b", second),
    ]
    reordered = resolve({"extensions": ["b", "a"]}, snapshot)
    assert agent_hooks(reordered, "pi.tool") == [("b", second), ("a", first)]
    assert agent_hooks(resolve({"extensions": ["b"]}, snapshot), "pi.generation") == []
    defaults = resolve(None, snapshot)
    assert defaults.model is None
    assert defaults.thinking_level == "off"
    assert defaults.cwd is None
    configured = resolve(
        {
            "model": {"provider": "p", "modelId": "m"},
            "thinkingLevel": "high",
            "cwd": "/w",
        },
        snapshot,
    )
    assert configured.model == ModelRef("p", "m")
    assert (configured.thinking_level, configured.cwd) == ("high", "/w")


# ── who may call a tool (resolution half of harness-callers) ────────────


def test_the_model_is_offered_only_tools_it_may_call():
    script = tool("script", callers=("model",))
    hidden = tool("hidden", callers=("tools",))
    both = tool("both")
    agent = resolve(None, snapshot_of(Extension("x", tools=(script, hidden, both))))
    assert names(agent.tools) == ["script", "both"]
    assert names(agent.callable) == ["hidden", "both"]


def test_model_tools_narrow_the_offer_and_leave_the_rest_callable():
    snapshot = snapshot_of(Extension("x", tools=(READ, BASH, tool("probe"))))
    narrowed = resolve({"modelTools": ["probe"]}, snapshot)
    assert names(narrowed.tools) == ["probe"]
    assert names(narrowed.callable) == ["read", "bash", "probe"]
    removed = resolve({"modelTools": {"remove": ["bash"]}}, snapshot)
    assert names(removed.tools) == ["read", "probe"]
    assert names(resolve({}, snapshot).tools) == ["read", "bash", "probe"]


def test_model_tools_cannot_bring_back_a_disabled_tool():
    snapshot = snapshot_of(Extension("x", tools=(READ, BASH, tool("probe"))))
    agent = resolve(
        {"tools": {"remove": ["bash"]}, "modelTools": ["bash", "probe"]}, snapshot
    )
    assert names(agent.tools) == ["probe"]
    assert names(agent.callable) == ["read", "probe"]


def test_deferred_tools_load_in_load_order():
    late, later = tool("late", deferred=True), tool("later", deferred=True)
    snapshot = snapshot_of(Extension("x", tools=(late, READ, later)))
    agent = resolve(None, snapshot)
    assert names(agent.tools) == ["read"]
    assert names(agent.deferred) == ["late", "later"]
    loaded = resolve({"modelTools": {"add": ["later", "read", "late"]}}, snapshot)
    assert names(loaded.tools) == ["read", "later", "late"]
    assert names(loaded.deferred) == []
    dropped = resolve(
        {"modelTools": {"add": ["later", "late"], "remove": ["late"]}}, snapshot
    )
    assert names(dropped.tools) == ["read", "later"]
    assert names(dropped.deferred) == ["late"]


# ── pi.agent document ───────────────────────────────────────────────────


@pytest.fixture(name="store", params=["memory", "sqlite", "reopen"])
def store_fixture(tmp_path, request):
    """Yields ``(session, reopen)``; ``reopen()`` returns the Session to read."""

    path = str(tmp_path / "agent.sqlite")
    opened: list[Session] = []

    def open_session(mode: str) -> Session:
        storage = (
            MemoryStorage()
            if request.param == "memory"
            else open_sqlite_storage(path, mode=mode)
        )
        session = Session(storage)
        opened.append(session)
        return session

    session = open_session("create")

    def reopen() -> Session:
        if request.param != "reopen":
            return session
        session.close(timeout=10)
        return open_session("open")

    yield session, reopen
    for each in opened:
        with closing(each):
            pass


def stored(session: Session, cid: int) -> Any:
    found = session.snapshot(AGENT_DOC, conversation_id=cid)
    return None if found is None else found.value.thaw()


def test_configure_replaces_clears_and_keeps_fields(store):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    change = AgentChange(
        model=ModelRef("p", "m"),
        thinking_level="high",
        extensions=[CODING, "skills"],
        tools=ListEdit(remove=[BASH]),
        model_tools=ListEdit(remove=["edit"], add=["late"]),
        instructions="Be terse.",
        cwd="/w",
        max_turns=3,
        compaction={
            "keepRecentTokens": 0,
            "enabled": None,
            "modelOverrides": {"p/m": {"reserveTokens": 10, "enabled": False}},
        },
    )
    session.commit(lambda tx: configure(tx, cid, change))
    session.commit(
        lambda tx: configure(
            tx, cid, AgentChange(thinking_level=None, extensions=ListEdit(add=["x"]))
        )
    )
    reader = reopen()
    assert stored(reader, cid) == {
        "model": {"provider": "p", "modelId": "m"},
        "extensions": {"add": ["x"]},
        "tools": {"remove": ["bash"]},
        "modelTools": {"remove": ["edit"], "add": ["late"]},
        "instructions": "Be terse.",
        "cwd": "/w",
        "maxTurns": 3,
        # Pi 1.12: stored without the unset fields.
        "compaction": {
            "keepRecentTokens": 0,
            "modelOverrides": {"p/m": {"enabled": False, "reserveTokens": 10}},
        },
    }


@pytest.mark.parametrize(
    "change",
    [
        AgentChange(max_turns=0),
        AgentChange(max_turns=True),
        AgentChange(thinking_level="extreme"),
        AgentChange(tools=ListEdit(add=["x"])),
        AgentChange(extensions="coding"),
        AgentChange(model=("p", "m")),  # type: ignore[arg-type]
        AgentChange(cwd=7),  # type: ignore[arg-type]
        AgentChange(compaction={"reserveTokens": -1}),
        AgentChange(compaction={"keepRecentTokens": True}),
        AgentChange(compaction={"modelOverrides": {"p/m": {"backgroundTokens": 1.5}}}),
        AgentChange(compaction={"modelOverrides": {"p/m": {"modelOverrides": {}}}}),
        AgentChange(compaction={"enabled": 1}),
        AgentChange(compaction={"contextWindow": 5}),
        AgentChange(compaction=["enabled"]),  # type: ignore[arg-type]
    ],
)
def test_a_refused_change_writes_nothing(store, change):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    session.commit(lambda tx: configure(tx, cid, AgentChange(cwd="/kept")))
    with pytest.raises((TypeError, ValueError)):
        session.commit(lambda tx: configure(tx, cid, change))
    assert stored(reopen(), cid) == {"cwd": "/kept"}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({}, {"modelTools": {"add": ["extra"]}}),
        (
            {"tools": ["grow"], "modelTools": ["grow"]},
            {"tools": ["grow", "extra"], "modelTools": ["grow", "extra"]},
        ),
        (
            {"tools": {"remove": ["extra", "x"]}, "modelTools": {"remove": ["extra"]}},
            {"tools": {"remove": ["x"]}, "modelTools": {"add": ["extra"]}},
        ),
        (
            {"modelTools": {"remove": ["x"], "add": ["extra"]}},
            {"modelTools": {"remove": ["x"], "add": ["extra"]}},
        ),
    ],
)
def test_add_tools_enables_and_offers_by_name(store, before, after):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def seed(tx: Any) -> None:
        tx.doc(AGENT_DOC, conversation_id=cid).update(before)

    def grow(tx: Any) -> None:
        add_tool_names(tx.doc(AGENT_DOC, conversation_id=cid), ["extra"])

    session.commit(seed)
    session.commit(grow)
    assert stored(reopen(), cid) == after


def test_add_tools_offers_the_added_tool_to_the_model(store):
    session, reopen = store
    extra, grow = tool("extra"), tool("grow")
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    session.commit(lambda tx: configure(tx, cid, AgentChange(model_tools=[grow])))
    session.commit(
        lambda tx: add_tool_names(tx.doc(AGENT_DOC, conversation_id=cid), ["extra"])
    )
    state = stored(reopen(), cid)
    assert state == {"modelTools": ["grow", "extra"]}
    agent = resolve(state, snapshot_of(Extension("x", tools=(extra, grow))))
    assert names(agent.tools) == ["grow", "extra"]


def test_a_task_owned_conversation_copies_its_owners_agent(store):
    session, reopen = store

    def create(tx: Any) -> tuple[int, int, int]:
        owner = tx.create_conversation({"kind": "ownerless"}).id
        configure(tx, owner, AgentChange(cwd="/w", tools=["read"]))
        child, loose = (tx.create_conversation({"kind": "ownerless"}).id for _ in "ab")
        copy_owner_agent(tx, child, owner)
        copy_owner_agent(tx, loose, None)
        return owner, child, loose

    owner, child, loose = session.commit(create)
    session.commit(lambda tx: configure(tx, owner, AgentChange(cwd="/later")))
    reader = reopen()
    assert stored(reader, child) == {"cwd": "/w", "tools": ["read"]}
    assert stored(reader, loose) is None
    assert stored(reader, owner)["cwd"] == "/later"


# ── review round 1 ──────────────────────────────────────────────────────


def test_subscribing_one_callback_twice_registers_it_once():
    registry: Registry[Tool] = Registry()
    calls: list[str] = []

    def first() -> None:
        calls.append("first")

    def second() -> None:
        calls.append("second")

    stop = registry.subscribe(first)
    registry.subscribe(first)
    registry.subscribe(second)
    registry.install(Extension("a"))
    stop()
    stop()
    registry.install(Extension("b"))
    assert calls == ["first", "second", "second"]


SURROGATES = chr(0xD83D) + chr(0xDE00)  # U+1F600 as a UTF-16 surrogate pair


def test_names_compare_by_utf16_identity():
    smile = tool("\U0001f600")
    snapshot = snapshot_of(Extension("\U0001f600x", tools=(smile, READ)))
    assert snapshot.extension(SURROGATES + "x") is not None
    removed = resolve({"tools": {"remove": [SURROGATES]}}, snapshot)
    assert names(removed.tools) == ["read"]
    listed = resolve({"tools": [SURROGATES, "\U0001f600"]}, snapshot)
    assert names(listed.tools) == ["\U0001f600"]
    dropped = resolve({"extensions": {"remove": [SURROGATES + "x"]}}, snapshot)
    assert dropped.extensions == ()
    registry: Registry[Tool] = Registry()
    registry.install(Extension("\U0001f600x"))
    registry.install(Extension(SURROGATES + "x", tools=(READ,)))
    assert len(registry.snapshot().installed()) == 1
    registry.uninstall(SURROGATES + "x")
    assert registry.snapshot().installed() == ()
    with pytest.raises(ValueError, match="two tools"):
        registry.install(Extension("x", tools=(smile, tool(SURROGATES))))


@dataclass(slots=True)
class MutableTool:
    name: str
    callers: tuple[Literal["model", "tools"], ...] | None = None
    deferred: bool = False


@pytest.mark.parametrize(
    "bad",
    [
        MutableTool("read"),
        Tool("read", callers=["model"]),  # type: ignore[arg-type]
        Tool("read", callers=("anyone",)),  # type: ignore[arg-type]
        Tool("read", deferred=1),  # type: ignore[arg-type]
    ],
)
def test_a_tool_registration_must_be_an_immutable_value(bad):
    registry: Registry[Any] = Registry()
    with pytest.raises(TypeError, match="frozen dataclass"):
        registry.install(Extension("x", tools=(bad,)))
    assert registry.snapshot().installed() == ()


def test_a_wrapper_returning_a_mutable_tool_drops_it_and_is_reported():
    wrapping = Extension("w", wraps=(WrapTool("read", lambda t: MutableTool(t.name)),))
    reports: list[Any] = []
    agent = resolve(None, snapshot_of(CODING, wrapping), reports=reports)
    assert names(agent.tools) == ["bash", "edit"]
    assert [extension for _, extension in reports] == ["w"]


@dataclass(frozen=True, slots=True, eq=False)
class EqualTool:
    name: str
    callers: tuple[Literal["model", "tools"], ...] | None = None
    deferred: bool = False

    def __eq__(self, other: object) -> bool:
        return True

    def __hash__(self) -> int:
        return 0


def test_deferred_tools_are_classified_by_identity_not_equality():
    shown, late = EqualTool("shown"), EqualTool("late", deferred=True)
    agent = resolve(None, snapshot_of(Extension("x", tools=(shown, late))))
    assert [t.name for t in agent.tools] == ["shown"]
    assert [t.name for t in agent.deferred] == ["late"]


@pytest.mark.parametrize(
    "change",
    [
        AgentChange(tools={"remove": ["bash"]}),  # type: ignore[arg-type]
        AgentChange(extensions={"coding"}),  # type: ignore[arg-type]
        AgentChange(model_tools=ListEdit(add={"x"})),  # type: ignore[arg-type]
        AgentChange(tools=[StrEnumName.BASH]),
        AgentChange(thinking_level=StrEnumName.HIGH),
        AgentChange(cwd=StrEnumName.BASH),
    ],
)
def test_unordered_mapping_and_str_subclass_inputs_are_refused(store, change):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    with pytest.raises((TypeError, ValueError)):
        session.commit(lambda tx: configure(tx, cid, change))
    assert stored(reopen(), cid) is None


def test_a_refused_change_caught_inside_the_commit_writes_nothing(store):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def attempt(tx: Any) -> None:
        bad = AgentChange(model=ModelRef("p", "m"), thinking_level=StrEnumName.HIGH)
        with pytest.raises(ValueError):
            configure(tx, cid, bad)
        with pytest.raises(ValueError):
            configure(tx, cid, AgentChange(max_turns=0))
        tx.append_entry(cid, {"kind": "note"})

    session.commit(attempt)
    assert stored(reopen(), cid) is None


def test_aconfigure_applies_a_change_in_an_async_commit(store):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    async def change(tx: Any) -> None:
        await aconfigure(tx, cid, AgentChange(cwd="/async", tools=[READ]))

    asyncio.run(session.acommit(change))
    assert stored(reopen(), cid) == {"cwd": "/async", "tools": ["read"]}


# ── review round 2 ──────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class PropertyTool:
    name: str
    routes: list[str]
    deferred: bool = False

    @property
    def callers(self) -> Any:
        return tuple(self.routes)


@dataclass(frozen=True, slots=True)
class NoCallers:
    name: str
    deferred: bool = False


def test_routing_values_are_captured_when_installed():
    routes = ["tools"]
    computed = PropertyTool("read", routes)
    snapshot = snapshot_of(Extension("x", tools=(computed,)))
    assert names(resolve(None, snapshot).tools) == []
    routes.append("model")
    # The published snapshot keeps the routing it captured.
    assert names(resolve(None, snapshot).tools) == []
    assert names(
        resolve(None, snapshot_of(Extension("x", tools=(computed,)))).tools
    ) == ["read"]


class LooseCaller(str):
    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = str.__hash__


@dataclass(frozen=True, slots=True)
class Uninitialized:
    name: str
    deferred: bool = False
    callers: Any = field(init=False)


@pytest.mark.parametrize(
    "bad",
    [
        NoCallers("read"),
        Tool("read", callers=(LooseCaller("anyone"),)),  # type: ignore[arg-type]
        Uninitialized("read"),
    ],
)
def test_a_missing_or_inexact_routing_value_is_refused(bad):
    registry: Registry[Any] = Registry()
    with pytest.raises(TypeError, match="frozen dataclass"):
        registry.install(Extension("x", tools=(bad,)))


def test_a_configured_draft_resolves_like_its_snapshot(store):
    session, _ = store
    snapshot = snapshot_of(Extension("x", tools=(READ, BASH)))
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def check(tx: Any) -> None:
        configure(tx, cid, AgentChange(model_tools=[], tools=[BASH, READ]))
        draft = tx.doc(AGENT_DOC, conversation_id=cid)
        agent = resolve(draft, snapshot)
        assert names(agent.tools) == []
        assert names(agent.callable) == ["bash", "read"]

    session.commit(check)


def test_add_tools_takes_any_ordered_sequence(store):
    session, reopen = store
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    session.commit(
        lambda tx: add_tool_names(
            tx.doc(AGENT_DOC, conversation_id=cid), UserList(["extra"])
        )
    )
    with pytest.raises(TypeError):
        session.commit(
            lambda tx: add_tool_names(tx.doc(AGENT_DOC, conversation_id=cid), {"x"})
        )
    assert stored(reopen(), cid) == {"modelTools": {"add": ["extra"]}}


@pytest.mark.parametrize(
    "extension",
    [
        Extension("x", tools=[READ]),  # type: ignore[arg-type]
        Extension("x", sections=[section("a", "1")]),  # type: ignore[arg-type]
        Extension("x", wraps=[WrapTool("read", lambda t: t)]),  # type: ignore[arg-type]
        Extension("x", tasks=[task("app.x")]),  # type: ignore[arg-type]
        Extension("x", hooks=[Hook("pi.tool", object())]),  # type: ignore[arg-type]
        Extension("x", wraps=(WrapTool(StrEnumName.BASH, lambda t: t),)),
        Extension("x", wraps=(WrapSection(StrEnumName.BASH, lambda s: s),)),
        Extension("x", hooks=(Hook(StrEnumName.BASH, object()),)),
    ],
)
def test_mutable_collections_and_inexact_targets_are_refused(extension):
    registry: Registry[Any] = Registry()
    with pytest.raises(TypeError):
        registry.install(extension)
    assert registry.snapshot().installed() == ()


def test_hooks_match_task_names_by_utf16_identity():
    handlers = object()
    hooked = Extension("h", hooks=(Hook("app.\U0001f600", handlers),))
    agent = resolve(None, snapshot_of(hooked))
    assert agent_hooks(agent, "app." + SURROGATES) == [("h", handlers)]


# ── carry review (DE21 onto DE19c) ──────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ShiftingName:
    """A registration whose computed name changes after its first read."""

    names: list[str]
    callers: tuple[Literal["model", "tools"], ...] | None = None
    deferred: bool = False

    @property
    def name(self) -> str:
        return self.names.pop(0) if len(self.names) > 1 else self.names[0]


def test_duplicate_names_are_checked_on_the_routing_the_snapshot_publishes():
    registry: Registry[Any] = Registry()
    before = registry.snapshot()
    # Validation reads "write", the snapshot's capture reads "read".
    shifting = ShiftingName(["write", "read"])
    with pytest.raises(ValueError, match="two tools named read"):
        registry.install(Extension("x", tools=(tool("read"), shifting)))
    assert registry.snapshot() is before


def test_a_reused_registration_is_captured_once_per_snapshot():
    registry: Registry[Any] = Registry()
    before = registry.snapshot()
    # One object listed twice: validation and a per-occurrence capture would
    # both read "write" then "read" and pass, while the snapshot would route
    # both occurrences as "read". Captured once, both carry one name.
    shifting = ShiftingName(["write", "read", "write", "read"])
    with pytest.raises(ValueError, match="two tools named"):
        registry.install(Extension("x", tools=(shifting, shifting)))
    assert registry.snapshot() is before


# ── DE21 follow-up review ───────────────────────────────────────────────


def test_a_retained_extension_keeps_its_published_routing():
    registry: Registry[Any] = Registry()
    # Validation and the first capture read "write"; every later read "read".
    shifting = ShiftingName(["write", "write", "read"])
    registry.install(Extension("a", tools=(tool("read"), shifting)))
    registry.install(Extension("b", tools=(tool("other"),)))
    # Uninstalling an unrelated extension does not re-read "a"'s names.
    registry.uninstall("b")
    snapshot = registry.snapshot()
    assert [e.name for e in snapshot.installed()] == ["a"]
    assert snapshot.routing(shifting).name == "write"


def test_a_shared_registration_keeps_its_retained_routing():
    registry: Registry[Any] = Registry()
    routes = ["tools"]
    shared = PropertyTool("shared", routes)
    registry.install(Extension("a", tools=(tool("read"),)))
    registry.install(Extension("b", tools=(shared,)))
    routes.append("model")
    # Replacing "a" (before "b") with one sharing "b"'s registration does not
    # recapture it: "b" keeps its tools-only routing.
    registry.install(Extension("a", tools=(shared,)))
    snapshot = registry.snapshot()
    assert snapshot.routing(shared).callers == ("tools",)
    assert names(resolve({"extensions": ["b"]}, snapshot).tools) == []


def test_install_checks_a_shared_registration_by_its_retained_name():
    registry: Registry[Any] = Registry()
    # Validation and capture read "read"; every later read "write".
    shifting = ShiftingName(["read", "read", "write"])
    registry.install(Extension("a", tools=(shifting,)))
    # Published as "read" and "write": not two tools of one name.
    registry.install(Extension("b", tools=(shifting, tool("write"))))
    snapshot = registry.snapshot()
    assert snapshot.routing(shifting).name == "read"
    assert [e.name for e in snapshot.installed()] == ["a", "b"]
