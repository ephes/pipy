"""Pi 1.5 registry changes resolved for stored agents across store reopen.

The Pi capture in ``tests/fixtures/durable/registry-agent-reopen.expected.json``
comes from ``scripts/durable_reference/cases/registry-agent-reopen.mts`` on
Node SQLite. One registry is installed, replaced in place, uninstalled and
reinstalled. Two conversations configure their ``pi.agent`` documents, and
each stage reads them from a freshly opened Session: SQLite reopens its file,
Memory keeps its last committed image.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

import pytest

from pipy_harness.native.durable.agent import (
    AGENT_DOC,
    AgentChange,
    ListEdit,
    ModelRef,
    add_tool_names,
    agent_hooks,
    configure,
    resolve_agent,
    section_extension,
    tool_extension,
)
from pipy_harness.native.durable.agent_settings import resolve_settings
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import (
    Extension,
    Hook,
    Registry,
    WrapSection,
    WrapTool,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/registry-agent-reopen.expected.json"
)


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    callers: tuple[Literal["model", "tools"], ...] | None = None
    deferred: bool = False


def tool(name: str, **extra: Any) -> Tool:
    return Tool(name, extra.pop("description", f"{name} tool"), **extra)


def section(key: str, text: str, tag: bool = True) -> PromptSection:
    async def render(_prompt) -> str:
        return text

    return PromptSection(key, render, tag)


def hooks(label: str) -> tuple[Hook, ...]:
    return (Hook("pi.tool", {"beforeTool": lambda *_: None, "name": label}),)


def exclaim(inner: PromptSection) -> PromptSection:
    async def render(prompt) -> str | None:
        return f"{await inner.render(prompt)}!"

    return replace(inner, render=render)


CODING = Extension(
    "coding",
    tools=(
        tool("read"),
        tool("bash"),
        tool("edit"),
        tool("index", callers=("tools",)),
    ),
    sections=(section("preamble", "You code.", tag=False), section("cwd", "/repo")),
    hooks=hooks("coding"),
)
# The replacement keeps coding's position, drops edit and index, and adds a
# deferred write.
CODING2 = Extension(
    "coding",
    tools=(
        tool("bash", description="bash v2"),
        tool("read"),
        tool("write", deferred=True),
    ),
    sections=(section("preamble", "You code, v2.", tag=False),),
    hooks=hooks("coding2"),
)
SKILLS = Extension(
    "skills",
    tools=(
        tool("search", deferred=True),
        tool("bash", description="skills bash"),
    ),
    sections=(section("skills", "S"),),
    hooks=hooks("skills"),
)
TIMING: Extension[Tool] = Extension(
    "timing",
    wraps=(
        WrapTool("bash", lambda t: replace(t, description=f"{t.description} (timed)")),
        WrapTool("write", lambda t: replace(t, name="written")),
        WrapSection("cwd", exclaim),
    ),
)


def resolved(state: Any, registry: Registry[Tool]) -> dict[str, Any]:
    reports: list[str] = []
    agent = resolve_agent(
        state,
        registry.snapshot(),
        resolve_settings(None),
        lambda error, extension: reports.append(f"{extension}: {error}"),
    )

    async def render() -> list[list[Any]]:
        return [[s.key, await s.render(cast(Any, None)), s.tag] for s in agent.sections]

    bash_from = tool_extension(agent, "bash")
    cwd_from = section_extension(agent, "cwd")
    return {
        "stored": state,
        "extensions": [e.name for e in agent.extensions],
        "tools": [[t.name, t.description] for t in agent.tools],
        "callable": [t.name for t in agent.callable],
        "deferred": [t.name for t in agent.deferred],
        "sections": asyncio.run(render()),
        "bashFrom": bash_from,
        "cwdFrom": cwd_from,
        "toolHooks": [
            [extension, handlers["name"]]  # type: ignore[index]
            for extension, handlers in agent_hooks(agent, "pi.tool")
        ],
        "reports": reports,
    }


class Host:
    """One store reopened by successive Session owners."""

    def __init__(self, backend: str, tmp_path: Path, monkeypatch: Any) -> None:
        self.backend, self.path = backend, str(tmp_path / "agent.sqlite")
        self.memory = MemoryStorage()
        # Replacement owners over the retained last committed Memory image.
        monkeypatch.setattr(self.memory, "close", lambda: None)
        self.opened = 0

    def open(self) -> Session:
        if self.backend == "memory":
            store: Any = self.memory
        else:
            mode = "open" if self.opened else "create"
            store = open_sqlite_storage(self.path, mode=mode)
        self.opened += 1
        return Session(store)

    def commit(self, write: Any) -> Any:
        session = self.open()
        try:
            return session.commit(write)
        finally:
            session.close(timeout=10)


def observe(host: Host) -> list[dict[str, Any]]:
    registry: Registry[Tool] = Registry()

    def setup(tx: Any) -> tuple[int, int]:
        first = tx.create_conversation({"kind": "ownerless"}).id
        second = tx.create_conversation({"kind": "ownerless"}).id
        configure(
            tx,
            first,
            AgentChange(
                extensions=ListEdit(remove=["skills"]),
                tools=ListEdit(remove=["edit"]),
                instructions="Be terse.",
            ),
        )
        configure(
            tx,
            second,
            AgentChange(
                extensions=["skills", "coding", "timing"],
                model_tools=ListEdit(add=["search"]),
            ),
        )
        return first, second

    a, b = host.commit(setup)

    def install_all() -> None:
        for extension in (CODING, SKILLS, TIMING):
            registry.install(extension)

    stages: list[tuple[str, Any, Any]] = [
        ("installed", install_all, None),
        (
            "replaced",
            lambda: registry.install(CODING2),
            lambda tx: configure(
                tx, a, AgentChange(model_tools=ListEdit(add=["write"]))
            ),
        ),
        (
            "uninstalled",
            lambda: registry.uninstall(SKILLS),
            lambda tx: add_tool_names(
                tx.doc(AGENT_DOC, conversation_id=b), ["edit", "write"]
            ),
        ),
        (
            "reinstalled",
            lambda: registry.install(SKILLS),
            lambda tx: configure(
                tx,
                a,
                AgentChange(extensions=None, tools=["write", "read", "bash", "search"]),
            ),
        ),
    ]
    observed = []
    for stage, change, write in stages:
        change()
        if write is not None:
            host.commit(write)
        reader = host.open()
        try:

            def stored(cid: int, reader: Session = reader) -> Any:
                found = reader.snapshot(AGENT_DOC, conversation_id=cid)
                return None if found is None else found.value.thaw()

            observed.append(
                {
                    "stage": stage,
                    "installed": [e.name for e in registry.snapshot().installed()],
                    "a": resolved(stored(a), registry),
                    "b": resolved(stored(b), registry),
                }
            )
        finally:
            reader.close(timeout=10)
    return observed


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_registry_changes_resolve_stored_agents_like_pi(
    backend: str, tmp_path: Path, monkeypatch: Any
) -> None:
    host = Host(backend, tmp_path, monkeypatch)
    assert observe(host) == json.loads(FIXTURE.read_text())
    assert host.opened == 8


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_model_selection_follows_the_stored_agent_through_registry_changes(
    backend: str, tmp_path: Path, monkeypatch: Any
) -> None:
    """P24, DE45h: Pi 1.5.0 ``resolveAgent`` takes the model only from the
    stored ``pi.agent`` (``harness/agent.ts``); a registration installs,
    replaces or removes tools and sections and never selects a model. Each
    stage reads the agents from a freshly opened Session."""
    host = Host(backend, tmp_path, monkeypatch)
    registry: Registry[Tool] = Registry()
    first, second = ModelRef("anthropic", "first"), ModelRef("openai", "second")

    def setup(tx: Any) -> tuple[int, int]:
        a = tx.create_conversation({"kind": "ownerless"}).id
        b = tx.create_conversation({"kind": "ownerless"}).id
        configure(tx, a, AgentChange(model=first))
        return a, b

    a, b = host.commit(setup)

    def install_all() -> None:
        for extension in (CODING, SKILLS, TIMING):
            registry.install(extension)

    # (registry change, model written for ``a`` or UNSET-like ``False``)
    stages: list[tuple[Any, ModelRef | None | bool]] = [
        (install_all, False),
        (lambda: registry.install(CODING2), False),
        (lambda: registry.uninstall(SKILLS), second),
        (lambda: registry.install(SKILLS), None),
    ]
    expected: ModelRef | None = first
    observed = []
    for change, write in stages:
        change()
        if write is not False:
            assert not isinstance(write, bool)
            expected = write
            host.commit(lambda tx, m=write: configure(tx, a, AgentChange(model=m)))
        reader = host.open()
        try:
            agents = {}
            for cid in (a, b):
                found = reader.snapshot(AGENT_DOC, conversation_id=cid)
                state = None if found is None else cast(Any, found.value.thaw())
                agents[cid] = resolve_agent(
                    state, registry.snapshot(), resolve_settings(None), lambda *_: None
                )
        finally:
            reader.close(timeout=10)
        assert agents[a].model == expected
        assert agents[b].model is None
        observed.append([t.name for t in agents[a].tools])
    # The registrations changed what both agents resolve; the model did not
    # follow them.
    assert observed == [
        ["read", "bash", "edit"],
        ["bash", "read"],
        ["bash", "read"],
        ["bash", "read"],
    ]
