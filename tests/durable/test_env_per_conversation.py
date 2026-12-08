"""DE32b7: one environment per conversation (Pi v1.5.0).

Pi: ``test/examples/28-sandbox-per-conversation.ts`` (the host's ``env``
builder looks a conversation's sandbox up in a conversation document of its
own, ``app.sandbox`` with ``fork: "initial"``, through the target's committed
``read``; a conversation without one gets no environment, so its tools fail
cleanly), ``harness/harness.ts`` (``buildEnv`` for the conversation the
call runs in, a task-owned child included) and ``harness/tool.ts`` (the
environment built per call from the conversation's agent ``cwd`` at that
time). Native: ``Conversations(env=...)`` (DE31h, decision 17) with the
coding tools (DE33g) and the ``subagent`` tool (DE31e), Memory and SQLite,
each with a reopen.
"""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from generation_support import SPEC, definition
from test_conversation_handles import history
from test_conversation_inputs import text_of
from test_subagent_tool import TASK, _answered, _is_child, _reply
from test_tool_boundaries import isolated
from test_tool_conversations import owned

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AgentChange, ModelRef
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.coding_tools.extension import create_coding_tools
from pipy_harness.native.durable.conversations import Conversations, EnvTarget
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.subagent_tool import subagent_extension
from pipy_harness.native.durable.tool_execution import define_tool_task
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.tools.base import ToolDefinition

WAIT = 30
MODEL = AgentChange(model=ModelRef(SPEC.provider_name, SPEC.model_id))
NO_RETRY = GenerationRetry(False, 0, 0)
# Pi's ``requireEnv`` throw, as the coding tools report it (``tool_error``).
NO_ENV = (
    "<harness>\n[error (tool_error)] No execution environment is configured\n</harness>"
)

# Example 28: which sandbox a conversation runs in. ``fork: "initial"``: a
# fork gets no sandbox until the app assigns one.
SANDBOX: Any = define_doc(
    "app.sandbox",
    1,
    "conversation",
    lambda: {},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)


async def sandboxed(target: EnvTarget) -> LocalExecutionEnv | None:
    """Example 28's builder: committed reads only; a conversation without a
    sandbox gets no environment."""
    found = await target.read.asnapshot(SANDBOX, conversation_id=target.conversation_id)
    value: Any = {} if found is None else found.value.thaw()
    path = value.get("path")
    return None if path is None else LocalExecutionEnv(cwd=path)


def at_cwd(target: EnvTarget) -> LocalExecutionEnv | None:
    """An environment at the conversation's agent ``cwd``."""
    return None if target.cwd is None else LocalExecutionEnv(cwd=target.cwd)


def _user_text(body: dict[str, Any]) -> str:
    users = [m for m in body["messages"] if m["role"] == "user"]
    content = users[-1]["content"]
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content)
    return str(content)


class NoteWire:
    """Example 28's faux script: the model writes the user's text to
    ``note.txt``, then says ``Saved.``."""

    def __init__(self) -> None:
        self.calls = 0

    def post_json(self, url, **kwargs):
        self.calls += 1
        body = kwargs["body"]
        if body["messages"][-1]["role"] == "tool":
            return _reply("Saved.", ())
        note = {"path": "note.txt", "content": _user_text(body)}
        return _reply("", (("write", note),))


def coding_source(*extensions) -> AgentSource:
    registry: Registry[DurableTool] = Registry()
    registry.install(create_coding_tools())
    for extension in extensions:
        registry.install(extension)
    return AgentSource(registry)


def declared(source: AgentSource) -> tuple[ToolDefinition, ...]:
    """The installed tools' declarations, as a seed authorizes them."""
    found = []
    for _, tool in source.registry.snapshot().tools():
        port = tool.registration.port.definition
        found.append(
            ToolDefinition(
                port.name,
                port.description,
                port.input_schema,
                schema_mode=port.schema_mode,
            )
        )
    return tuple(found)


class Host:
    """A harness Session over Memory or SQLite with ``Conversations(env=…)``
    and a scheduler; ``reopen`` closes and opens it again on the same
    store (Memory keeps its state).

    A host input advertises no tools (DE31 decisions 11 and 60), so the
    host places each turn with a seed that authorizes the installed tools,
    as DE31's tests do: the user entry and a generation of the
    conversation in one commit."""

    def __init__(self, backend: str, root: Path, env, wire, source) -> None:
        self.backend, self.root, self.env = backend, root, env
        self.wire, self.source = wire, source
        self.tools = declared(source)
        self.path = root / "host.sqlite"
        self.storage: Any = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self._open(Session(self.storage))

    def _open(self, session: Session) -> None:
        self.session = session
        self.conversations = Conversations(session, env=self.env)
        self.generation = definition(
            self.root, self.wire, agent=self.source, retry=NO_RETRY
        )
        definitions = [self.generation, define_tool_task({}, workspace_root=self.root)]
        self.scheduler = TaskScheduler(session, definitions, agent=self.source)
        self.scheduler.open()
        self.conversations.attach(self.scheduler)
        self.scheduler.resume()

    def reopen(self) -> None:
        self.session.close(timeout=10)
        if self.backend == "sqlite":
            self.storage = open_sqlite_storage(str(self.path), mode="open")
        else:
            storage = MemoryStorage()
            with self.storage._lock:
                storage._state = self.storage._state
            self.storage = storage
        self._open(Session(self.storage))

    def close(self) -> None:
        self.session.close(timeout=10)

    def _tasks(self) -> list[dict[str, Any]]:
        storage = self.storage
        return self.session.read_on_line(
            lambda: [r.to_tree() for r in storage.scan_tasks(TaskQuery({}), 1000).items]
        )

    def ask(self, conversation, text: str) -> None:
        """Place ``text`` as a turn authorized to call the installed tools
        and wait until every task has settled."""
        message = AgentUserMessage(ProductContent(text))
        request = ProviderRequest(
            "",
            text,
            SPEC.provider_name,
            SPEC.model_id,
            self.root,
            messages=(message,),
            available_tools=self.tools,
        )
        seed = encode_canonical(snapshot_provider_request(request))

        def place(tx):
            tx.append_entry(conversation.id, message_entry(message))
            return tx.create_task(
                self.generation,
                seed,
                ownership={"kind": "conversation"},
                conversation_id=conversation.id,
            )

        task = self.session.commit(place)
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            rows = self._tasks()
            if all(row["state"]["status"] == "terminal" for row in rows):
                (row,) = [r for r in rows if r["id"] == task]
                assert row["state"]["outcome"]["status"] == "completed", row
                return
            time.sleep(0.02)
        raise AssertionError((self._tasks(), self.session.failure))

    def results(self, cid: int) -> list[tuple[bool, str]]:
        entries, _ = history(self.session, self.storage, cid)
        found = []
        for entry in entries:
            if entry["kind"] == "pi.tool-result":
                result: Any = decode_canonical(entry["model"][0])
                found.append((result.is_error, result.content.value))
        return found

    def last_text(self, cid: int) -> str:
        entries, _ = history(self.session, self.storage, cid)
        assert entries[-1]["kind"] == "pi.assistant"
        return text_of(entries[-1])


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


def sandbox_init(path: Path):
    def init(tx, cid):
        tx.doc(SANDBOX, conversation_id=cid)["path"] = str(path)

    return init


def assign(conversation, path: Path) -> None:
    """The app assigns a sandbox to a conversation in its own commit."""

    def change(tx):
        tx.doc(SANDBOX, conversation_id=conversation.id)["path"] = str(path)

    conversation.commit(change)


# -- example 28 --------------------------------------------------------------------


def test_example_28_one_sandbox_per_conversation(tmp_path, monkeypatch, backend):
    """Alice's and Bob's conversations each get a sandbox in their creating
    commit; the model's ``write`` lands in each conversation's own sandbox.
    After a reopen the builder reads the committed sandbox again."""
    isolated(monkeypatch, tmp_path)
    sandboxes = {name: tmp_path / name for name in ("alice", "bob")}
    for path in sandboxes.values():
        path.mkdir()
    host = Host(backend, tmp_path, sandboxed, NoteWire(), coding_source())
    try:
        made = {
            name: host.conversations.create_conversation(
                {"kind": "ownerless"}, agent=MODEL, init=sandbox_init(path)
            )
            for name, path in sandboxes.items()
        }
        for name, conversation in made.items():
            host.ask(conversation, f"from {name}")
            assert host.results(conversation.id) == [
                (False, "Successfully wrote to note.txt")
            ]
            assert host.last_text(conversation.id) == "Saved."
        assert (sandboxes["alice"] / "note.txt").read_text() == "from alice"
        assert (sandboxes["bob"] / "note.txt").read_text() == "from bob"
        assert not (tmp_path / "note.txt").exists()
        host.reopen()
        bob = host.conversations.conversation(made["bob"].id)
        assert bob is not None
        host.ask(bob, "again from bob")
        assert (sandboxes["bob"] / "note.txt").read_text() == "again from bob"
        assert (sandboxes["alice"] / "note.txt").read_text() == "from alice"
        assert asyncio.run(bob.aenv()).cwd == str(sandboxes["bob"])
    finally:
        host.close()


def test_a_fork_gets_no_environment_until_assigned(tmp_path, monkeypatch, backend):
    """``fork: "initial"``: a fork of Alice's conversation starts without a
    sandbox, so its ``write`` fails cleanly (``require_env``) and nothing is
    written anywhere; once the app assigns one, the fork's tools run there,
    also after a reopen, and Alice's sandbox is untouched."""
    isolated(monkeypatch, tmp_path)
    alice_box, fork_box = tmp_path / "alice", tmp_path / "fork"
    alice_box.mkdir()
    fork_box.mkdir()
    host = Host(backend, tmp_path, sandboxed, NoteWire(), coding_source())
    try:
        alice = host.conversations.create_conversation(
            {"kind": "ownerless"}, agent=MODEL, init=sandbox_init(alice_box)
        )
        host.ask(alice, "from alice")
        entries, _ = history(host.session, host.storage, alice.id)
        fork = alice.fork(entries[-1]["id"], {"kind": "ownerless"})
        assert asyncio.run(fork.aenv()) is None
        host.ask(fork, "from the fork")
        assert host.results(fork.id)[-1] == (True, NO_ENV)
        assert (alice_box / "note.txt").read_text() == "from alice"
        assert list(fork_box.iterdir()) == []
        assign(fork, fork_box)
        assert asyncio.run(fork.aenv()).cwd == str(fork_box)
        host.reopen()
        fork = host.conversations.conversation(fork.id)
        assert fork is not None
        host.ask(fork, "from the fork again")
        assert host.results(fork.id)[-1] == (False, "Successfully wrote to note.txt")
        assert (fork_box / "note.txt").read_text() == "from the fork again"
        assert (alice_box / "note.txt").read_text() == "from alice"
        # Alice's own conversation keeps its sandbox.
        alice = host.conversations.conversation(alice.id)
        assert alice is not None
        assert asyncio.run(alice.aenv()).cwd == str(alice_box)
    finally:
        host.close()


# -- the host selects the cwd ---------------------------------------------------------


def test_the_host_selects_a_conversations_cwd(tmp_path, monkeypatch, backend):
    """DE31h's ``configure`` moves a conversation's agent ``cwd``; the next
    tool call's environment is built from it, and ``env()`` agrees with the
    call, also after a reopen."""
    isolated(monkeypatch, tmp_path)
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    host = Host(backend, tmp_path, at_cwd, NoteWire(), coding_source())
    try:
        conversation = host.conversations.create_conversation(
            {"kind": "ownerless"},
            agent=AgentChange(model=MODEL.model, cwd=str(one)),
        )
        assert conversation.env().cwd == str(one)
        host.ask(conversation, "first")
        conversation.configure(AgentChange(cwd=str(two)))
        assert conversation.env().cwd == str(two)
        host.ask(conversation, "second")
        assert (one / "note.txt").read_text() == "first"
        assert (two / "note.txt").read_text() == "second"
        host.reopen()
        conversation = host.conversations.conversation(conversation.id)
        assert conversation is not None
        assert conversation.env().cwd == str(two)
        host.ask(conversation, "third")
        assert (two / "note.txt").read_text() == "third"
        assert (one / "note.txt").read_text() == "first"
    finally:
        host.close()


# -- a task-owned child conversation ---------------------------------------------------


class DelegatingWire:
    """Example 21 with example 28's notes: the parent delegates to a
    ``subagent`` child that writes ``from child``, then writes ``from
    parent`` itself and answers."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.order: list[str] = []

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        tools = sum(m["role"] == "tool" for m in body["messages"])
        with self.lock:
            self.order.append("child" if _is_child(body) else "parent")
        if _is_child(body):
            if _answered(body):
                return _reply("child done", ())
            return _reply(
                "", (("write", {"path": "note.txt", "content": "from child"}),)
            )
        if tools == 0:
            return _reply("", (("subagent", {"task": TASK}),))
        if tools == 1:
            return _reply(
                "", (("write", {"path": "note.txt", "content": "from parent"}),)
            )
        return _reply("parent done", ())


def test_a_task_owned_childs_tools_get_the_childs_environment(
    tmp_path, monkeypatch, backend
):
    """The ``subagent`` call's child runs its ``write`` with the
    environment built for the child conversation (its own sandbox, one per
    conversation), not the parent's; the parent's own ``write`` uses the
    parent's. After a reopen each conversation still selects its own."""
    isolated(monkeypatch, tmp_path)
    targets: list[tuple[int, str | None]] = []
    lock = threading.Lock()

    def per_conversation(target: EnvTarget) -> LocalExecutionEnv:
        with lock:
            targets.append((target.conversation_id, target.cwd))
        path = tmp_path / f"sandbox-{target.conversation_id}"
        path.mkdir(exist_ok=True)
        return LocalExecutionEnv(cwd=str(path))

    wire = DelegatingWire()
    host = Host(
        backend,
        tmp_path,
        per_conversation,
        wire,
        coding_source(subagent_extension()),
    )
    try:
        parent = host.conversations.create_conversation(
            {"kind": "ownerless"},
            agent=AgentChange(model=MODEL.model, cwd=str(tmp_path)),
        )
        host.ask(parent, "Delegate, then leave a note.")
        assert wire.order == ["parent", "child", "child", "parent", "parent"]
        assert host.last_text(parent.id) == "parent done"
        subagent = min(
            host.session.read_on_line(
                lambda: [
                    r.to_tree()
                    for r in host.storage.scan_tasks(
                        TaskQuery({"kind": TOOL_NAME}), 100
                    ).items
                ]
            ),
            key=lambda row: row["id"],
        )
        (child,) = owned(host.session, subagent["id"])
        assert child != parent.id
        assert (tmp_path / f"sandbox-{child}" / "note.txt").read_text() == "from child"
        assert (
            tmp_path / f"sandbox-{parent.id}" / "note.txt"
        ).read_text() == "from parent"
        # The child copies the parent's agent, ``cwd`` included; the target
        # names the child.
        assert (child, str(tmp_path)) in targets
        assert host.results(child) == [(False, "Successfully wrote to note.txt")]
        results = host.results(parent.id)
        assert results[0] == (False, "child done")
        assert results[1] == (False, "Successfully wrote to note.txt")
        host.reopen()
        handle = host.conversations.conversation(child)
        assert handle is not None
        assert handle.env().cwd == str(tmp_path / f"sandbox-{child}")
        assert host.results(child) == [(False, "Successfully wrote to note.txt")]
    finally:
        host.close()
