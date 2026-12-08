"""DE32b5: a host watches its conversation's environment before it loads.

Pi's ``FileSystem.watch`` contract: once the watcher exists, coverage is
established, so a host that watches before it loads its resources cannot
miss a change made during the load. The host here builds the environment
of a conversation through ``Conversations(env=...)`` (DE32b2: from the
conversation's committed agent ``cwd``), watches its ``skills`` tree,
loads a skill into an extension section and reinstalls the extension
(DE23 reload) when the watch reports a change. Over Memory and SQLite, and
across a Session reopen: watches are host state, nothing about them is
stored, and the reopened host watches again before it loads, so an edit
made while no host ran is loaded and a later one is reported.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from env_conformance import covers
from test_env_call import Store
from test_env_watch import FAST, Changes
from test_tool_boundaries import isolated

from pipy_harness.native.durable.agent import AgentChange
from pipy_harness.native.durable.conversations import Conversations, EnvTarget
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.env.types import ExecutionEnv, WatchTarget
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import Extension, Registry


def build(target: EnvTarget) -> LocalExecutionEnv:
    assert target.cwd is not None
    return LocalExecutionEnv(cwd=target.cwd, watch=FAST)


class SkillHost:
    """Watches ``skills`` in its conversation's environment, then loads
    ``skills/SKILL.md`` into the ``skills`` extension's section."""

    def __init__(
        self, conversations: Conversations, conversation_id: int, *, during_load=None
    ):
        handle = conversations.conversation(conversation_id)
        assert handle is not None
        env = handle.env()
        assert isinstance(env, LocalExecutionEnv)
        self.env: ExecutionEnv = env
        self.registry: Registry[Any] = Registry()
        self.changes = Changes()
        # Watch first, then load.
        self.watcher = get_or_throw(
            self.env.watch([WatchTarget("skills", recursive=True)], self.changes)
        )
        self.load(during_load)

    def load(self, during_load=None) -> None:
        text = get_or_throw(self.env.read_text_file("skills/SKILL.md"))
        if during_load is not None:
            during_load()

        async def render(_input: object, text: str = text) -> str | None:
            return text

        section = PromptSection("skill", render)
        self.registry.install(Extension("skills", sections=(section,)))

    @property
    def loaded(self) -> str:
        (extension,) = self.registry.snapshot().installed()
        text: str | None = asyncio.run(extension.sections[0].render(None))  # type: ignore[arg-type]
        assert text is not None
        return text

    def reload_on_change(self, start: int) -> None:
        target = get_or_throw(self.env.absolute_path("skills/SKILL.md"))
        self.changes.wait(lambda change: covers(change, target), start)
        self.load()


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="store")
def store_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    store = Store(tmp_path, backend)
    yield store
    store.session.close(timeout=10)


def test_a_host_watches_before_it_loads_and_again_after_a_reopen(
    store: Store, tmp_path: Path
) -> None:
    work = (tmp_path / "work").resolve()
    (work / "skills").mkdir(parents=True)
    skill = work / "skills" / "SKILL.md"
    skill.write_text("one")
    conversations = Conversations(store.session, env=build)
    conversation = conversations.create_conversation(
        {"kind": "ownerless"}, agent=AgentChange(cwd=str(work))
    )

    # Another writer edits the skill after the host read it, during the load.
    host = SkillHost(
        conversations, conversation.id, during_load=lambda: skill.write_text("two")
    )
    assert host.env.cwd == str(work)
    assert host.loaded == "one"
    host.reload_on_change(0)
    assert host.loaded == "two"

    # The host stops watching and the Session closes; an edit while no host
    # runs is not reported anywhere, nothing about the watch is stored.
    host.watcher.stop()
    seen = len(host.changes.all())
    session = store.reopen()
    skill.write_text("three")

    reopened = Conversations(session, env=build)
    again = SkillHost(reopened, conversation.id)
    assert again.env.cwd == str(work)
    assert again.loaded == "three"
    start = len(again.changes.all())
    skill.write_text("four!")
    again.reload_on_change(start)
    assert again.loaded == "four!"
    again.watcher.stop()
    assert len(host.changes.all()) == seen
