"""DE31h: host conversation handle methods and conversation selection.

Pi durable v1.5.0 (f9a26365): harness/harness.ts ``ConversationImpl``
(``agent``, ``submit``, ``compact``, ``abort``, ``waitForIdle``,
``watch``), ``HarnessImpl.resolveAgent`` and ``buildEnv``, the
``EnvTarget`` of harness/types.ts and the example
``28-sandbox-per-conversation.ts`` (one environment per conversation,
selected from a conversation document). The host abort of a child
conversation's reserved work is DE31c2's open point, decided here.
"""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from types import SimpleNamespace
from typing import Any

import pytest
from compaction_task_support import Summarizer, Tracker, turns
from compaction_task_support import definition as compaction_definition
from generation_support import Wire, definition
from test_conversation_children import (
    child_state,
    create_child,
    generations,
    release_when_marked,
)
from test_conversation_drain import MODEL, NO_RETRY, kinds, live_tasks, work
from test_conversation_handles import DONE, history
from test_conversation_inputs import text_of
from test_product_session import isolated  # noqa: F401 - autouse fixture

from pipy_harness.native.durable.agent import AgentChange, ModelRef
from pipy_harness.native.durable.conversation_views import ConversationWindow
from pipy_harness.native.durable.conversations import (
    Conversations,
    EnvTarget,
    HostSubmission,
)
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.submissions import ForeignTransaction

WAIT = 20

# Pi example 28: which sandbox a conversation runs in; a fork gets none.
SANDBOX: Any = define_doc(
    "app.sandbox",
    1,
    "conversation",
    lambda: {},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)


class Host:
    """A harness Session (``Conversations``) over Memory or SQLite, with a
    scheduler attached once ``run`` opens it."""

    def __init__(self, backend, tmp_path, *, env=None):
        self.backend, self.tmp = backend, tmp_path
        self.path = tmp_path / "host.sqlite"
        storage = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.session = Session(storage)
        self.storage = storage
        self.conversations = Conversations(self.session, env=env)
        self.scheduler = None

    def run(self, definitions, **kwargs):
        self.scheduler = TaskScheduler(self.session, definitions, **kwargs)
        self.scheduler.open()
        self.conversations.attach(self.scheduler)
        return self.scheduler

    def reopen(self):
        assert self.backend == "sqlite"
        self.session.close(timeout=5)
        self.session = Session(open_sqlite_storage(str(self.path), mode="open"))
        self.storage = self.session._owner.storage
        self.conversations = Conversations(self.session)
        self.scheduler = None

    def close(self):
        self.session.close(timeout=5)


@pytest.fixture(params=["memory", "sqlite"])
def host(request, tmp_path):
    made = Host(request.param, tmp_path)
    yield made
    made.close()


def ownerless(host, change=MODEL, init=None):
    return host.conversations.create_conversation(
        {"kind": "ownerless"}, agent=change, init=init
    )


def tasks_of(host, cid):
    def read():
        rows = host.storage.scan_tasks(TaskQuery({"conversationId": cid}), 100).items
        return [row.to_tree() for row in rows]

    return host.session.read_on_line(read)


def submissions_of(host, cid):
    return history(host.session, host.storage, cid)[1]


# -- attach and refusals --------------------------------------------------------


def test_attach_checks_the_scheduler_and_methods_refuse_without_one(host, tmp_path):
    """The scheduling methods refuse before any write without an attached
    scheduler; ``attach`` takes one scheduler of the same Session, once."""
    conversation = ownerless(host)
    before = tasks_of(host, conversation.id), submissions_of(host, conversation.id)

    async def refused():
        for call in (
            conversation.asubmit({"type": "input", "content": "x"}),
            conversation.aabort(),
            conversation.await_idle(),
            conversation.acompact(),
            conversation.aagent(),
        ):
            with pytest.raises(RuntimeError):
                await call

    asyncio.run(refused())
    with pytest.raises(RuntimeError):
        conversation.compact()
    with pytest.raises(RuntimeError):
        conversation.agent()
    assert (tasks_of(host, conversation.id), submissions_of(host, conversation.id)) == (
        before
    )
    with pytest.raises(TypeError):
        host.conversations.attach(object())
    other = Session(MemoryStorage())
    try:
        with pytest.raises(ValueError):
            host.conversations.attach(TaskScheduler(other, []))
    finally:
        other.close(timeout=5)
    unopened = TaskScheduler(host.session, [])
    host.conversations.attach(unopened)
    with pytest.raises(RuntimeError):
        host.conversations.attach(unopened)
    # Pi's methods resume the scheduler: an unopened one refuses, unwritten.
    with pytest.raises(RuntimeError, match="Open the scheduler"):
        asyncio.run(conversation.asubmit({"type": "input", "content": "x"}))
    assert submissions_of(host, conversation.id) == before[1]


# -- submit ---------------------------------------------------------------------


def test_submit_runs_an_input_and_replays_its_request_id(host):
    """``asubmit`` admits an input through the DE31b admission and resumes
    the scheduler; ``await_settled`` returns the answered record; the same
    request ID returns the known submission; a display-only write is
    appended at once."""
    conversation = ownerless(host)
    wire = Wire()
    host.run([definition(host.tmp, wire, retry=NO_RETRY)])
    draft = {"type": "input", "content": "hello", "requestId": "once"}

    async def main():
        submission = await conversation.asubmit(draft)
        assert type(submission) is HostSubmission
        assert submission.conversation_id == conversation.id
        settled = await asyncio.wait_for(submission.await_settled(), WAIT)
        again = await conversation.asubmit(draft)
        written = await conversation.asubmit(
            {"type": "write", "entry": {"kind": "app.note", "data": 1}}
        )
        return submission, settled, again, written

    submission, settled, again, written = asyncio.run(main())
    entries, rows = history(host.session, host.storage, conversation.id)
    assert kinds(entries) == ["pi.user", "pi.assistant", "app.note"]
    assert text_of(entries[1]) == "done" and len(wire.calls) == 1
    assert settled["status"] == "done" and settled["answer"] == entries[1]["id"]
    assert again.id == submission.id and submission.status() == settled
    assert written.status()["status"] == "done"
    assert written.status()["entry"] == entries[2]["id"]
    assert set(rows) == {submission.id, written.id}
    if host.backend == "sqlite":
        host.reopen()
        assert history(host.session, host.storage, conversation.id) == (entries, rows)


def test_submit_queues_while_busy_and_withdraws_a_queued_input(host):
    """While the conversation's run is live a follow-up queues; the host
    submission's ``aabort`` withdraws it, a placed one is
    ``already_placed``, a settled one ``settled``; ``await_idle`` returns
    once the run ended; ``whenBusy: reject`` refuses ``busy``."""
    conversation = ownerless(host)
    wire = Wire()
    wire.release.clear()
    host.run([definition(host.tmp, wire, retry=NO_RETRY)])

    async def main():
        first = await conversation.asubmit({"type": "input", "content": "one"})
        assert await asyncio.to_thread(wire.entered.wait, WAIT)
        queued = await conversation.asubmit(
            {"type": "input", "content": "two", "whenBusy": "followUp"}
        )
        with pytest.raises(DurableProductError) as busy:
            await conversation.asubmit(
                {"type": "input", "content": "no", "whenBusy": "reject"}
            )
        status = (await first.astatus())["status"], (await queued.astatus())["status"]
        outcomes = await queued.aabort(), await first.aabort()
        wire.release.set()
        await asyncio.wait_for(conversation.await_idle(), WAIT)
        return first, queued, busy.value.code, status, outcomes, await first.aabort()

    try:
        first, queued, busy, status, outcomes, late = asyncio.run(main())
    finally:
        wire.release.set()
    assert busy == "busy" and status == ("placed", "queued")
    assert outcomes == ("aborted", "already_placed") and late == "settled"
    assert first.status()["status"] == "done"
    assert (queued.status()["status"], queued.status()["reason"]) == (
        "unanswered",
        "aborted",
    )
    entries, _rows = history(host.session, host.storage, conversation.id)
    assert [text_of(e) for e in entries] == ["one", "done"] and len(wire.calls) == 1


def test_submit_in_joins_the_callers_commit(host):
    """``asubmit_in`` admits inside a host ``acommit()`` before its first
    table write: stored with the commit, nothing when the callback raises;
    a sync transaction and a second admission refuse."""
    conversation = ownerless(host)
    wire = Wire()
    host.run([definition(host.tmp, wire, retry=NO_RETRY)])
    note = {"type": "write", "entry": {"kind": "app.note", "data": 1}}

    class Boom(Exception):
        pass

    async def main():
        async def raises(tx):
            await conversation.asubmit_in(tx, note)
            raise Boom

        with pytest.raises(Boom):
            await host.session.acommit(raises)

        async def twice(tx):
            sid = await conversation.asubmit_in(tx, note)
            with pytest.raises(Exception, match="(?i)admi|read"):
                await conversation.asubmit_in(tx, note)
            return sid

        return await host.session.acommit(twice)

    sid = asyncio.run(main())
    with pytest.raises(ForeignTransaction):
        host.session.commit(lambda tx: asyncio.run(conversation.asubmit_in(tx, note)))
    _entries, rows = history(host.session, host.storage, conversation.id)
    assert list(rows) == [sid] and rows[sid]["status"] == "done"


# -- compact ----------------------------------------------------------------------


def test_compact_admits_a_manual_compaction(host):
    """``compact`` is DE29b's manual compaction with the scheduler's
    ``pi.compaction`` definition: its task completes and places the
    summary; without the definition, or with non-text instructions, it
    refuses before writing."""
    conversation = ownerless(host)
    turns(host.session, conversation.id, "1", "2", "3")
    tracker = Tracker(host.session)
    task = compaction_definition(host.tmp, Summarizer())
    host.run([task])
    with pytest.raises(TypeError):
        conversation.compact(1)
    task_id = conversation.compact("focus on files")
    outcome = tracker.wait(task_id)["outcome"]
    assert outcome["status"] == "completed"
    (record,) = [r for r in tasks_of(host, conversation.id) if r["id"] == task_id]
    assert record["kind"] == "pi.compaction"
    assert record["input"] == {"reason": "manual", "instructions": "focus on files"}
    assert record["background"] is False
    entries, _rows = history(host.session, host.storage, conversation.id)
    assert entries[-1]["kind"] == "pi.compaction"

    second = asyncio.run(conversation.acompact())
    assert tracker.wait(second)["outcome"]["status"] == "completed"


def test_compact_without_the_definition_refuses(host):
    conversation = ownerless(host)
    host.run([])
    before = tasks_of(host, conversation.id)
    with pytest.raises(RuntimeError, match="pi.compaction"):
        conversation.compact()
    assert tasks_of(host, conversation.id) == before


# -- abort and wait_for_idle -------------------------------------------------------


def test_abort_ends_an_ownerless_conversations_run(host):
    """DE43c4 (replacing DE31h decision 44's refusal): the host's abort of an
    ownerless conversation with a live run marks its generation and
    withdraws the queued input in one commit (Pi ``abortConversation``); the
    plain mark grants the generation its cleanup, so the run ends
    ``aborted`` once its request returns, and nothing answers."""
    conversation = ownerless(host)
    wire = Wire()
    wire.release.clear()
    host.run([definition(host.tmp, wire, retry=NO_RETRY)])

    async def main():
        first = await conversation.asubmit({"type": "input", "content": "one"})
        assert await asyncio.to_thread(wire.entered.wait, WAIT)
        queued = await conversation.asubmit(
            {"type": "input", "content": "two", "whenBusy": "followUp"}
        )
        aborting = asyncio.ensure_future(conversation.aabort())
        deadline = asyncio.get_running_loop().time() + WAIT
        while not all(
            row["abortRequested"]
            for row in await asyncio.to_thread(tasks_of, host, conversation.id)
        ):
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        status = (await queued.astatus())["status"]
        wire.release.set()
        await asyncio.wait_for(aborting, WAIT)
        return first, queued, status

    try:
        first, queued, status = asyncio.run(main())
    finally:
        wire.release.set()
    assert status == "unanswered"
    assert first.status()["status"] == queued.status()["status"] == "unanswered"
    assert [row["state"]["outcome"] for row in tasks_of(host, conversation.id)] == [
        {"status": "aborted"}
    ]
    assert live_tasks(host.session, host.storage, conversation.id) == []
    assert len(wire.calls) == 1
    with pytest.raises(TypeError):
        asyncio.run(conversation.aabort(background=1))


def test_abort_returns_what_it_withdrew_and_leaves_kept_inputs_queued(host):
    """Pi 1.12 "withdraws queued inputs with entries, one by one and by
    conversation abort" and "keeps onAbort: keep inputs queued through a
    conversation abort; the next input places them"."""
    conversation = ownerless(host)
    wire = Wire()
    wire.release.clear()
    host.run([definition(host.tmp, wire, retry=NO_RETRY)])
    entry = {"kind": "chat.mention", "data": {"author": "ann"}}

    def queue(text, **fields):
        return conversation.asubmit({"type": "input", "content": text, **fields})

    async def main():
        first = await queue("one")
        assert await asyncio.to_thread(wire.entered.wait, WAIT)
        steer = await queue("s", entry=entry, whenBusy="steer")
        kept = await queue("k", entry=entry, onAbort="keep")
        later = await queue("f", onAbort="withdraw")
        aborting = asyncio.ensure_future(conversation.aabort())
        deadline = asyncio.get_running_loop().time() + WAIT
        while (await later.astatus())["status"] == "queued":
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        wire.release.set()
        result = await asyncio.wait_for(aborting, WAIT)
        assert result.withdrawn == (
            {
                "conversationId": conversation.id,
                "id": steer.id,
                "mode": "steer",
                "content": "s",
                "entry": entry,
            },
            {
                "conversationId": conversation.id,
                "id": later.id,
                "mode": "followUp",
                "content": "f",
            },
        )
        for ended in (first, steer, later):
            assert (await ended.astatus())["reason"] == "aborted"
        # Kept as a failed run keeps its queue: no run started for it.
        assert (await kept.astatus())["status"] == "queued"
        live = await asyncio.to_thread(
            live_tasks, host.session, host.storage, conversation.id
        )
        assert live == [] and len(wire.calls) == 1
        # A second abort has nothing to withdraw.
        assert (await conversation.aabort()).withdrawn == ()
        _failure, items = await asyncio.to_thread(child_state, host, conversation.id)
        assert items == [
            {
                "id": kept.id,
                "mode": "followUp",
                "content": "k",
                "entry": entry,
                "onAbort": "keep",
            }
        ]
        # The next input queues behind it and places it first.
        after = await queue("n")
        settled = [
            await asyncio.wait_for(s.await_settled(), WAIT) for s in (kept, after)
        ]
        assert [row["status"] for row in settled] == ["done", "done"]
        # The explicit withdrawal still withdraws a kept input.
        wire.release.clear()
        wire.entered.clear()
        running = await queue("b")
        assert await asyncio.to_thread(wire.entered.wait, WAIT)
        explicit = await queue("e", onAbort="keep")
        assert await explicit.aabort() == "aborted"
        wire.release.set()
        assert (await asyncio.wait_for(running.await_settled(), WAIT))["status"] == (
            "done"
        )
        with pytest.raises(DurableProductError, match="invalid_request"):
            await queue("x", onAbort="drop")

    try:
        asyncio.run(main())
    finally:
        wire.release.set()
    entries, _rows = history(host.session, host.storage, conversation.id)
    texts = [text_of(e) for e in entries if e["kind"] != "pi.assistant"]
    assert texts == ["one", "k", "n", "b"]


def _waiting_parent(host, wire, seen):
    """An ordinary task in the root conversation that creates a child,
    submits to it and waits; it records the settled record and completes."""

    async def phase(_row, runtime, _context):
        seen["child"] = await create_child(runtime)
        handle = await runtime.conversation(seen["child"])
        submission = await handle.submit({"type": "input", "content": "child"})
        seen["settled"] = await submission.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    root = host.conversations.root(agent=MODEL)
    task_def = work(phase)
    task = host.session.commit(
        lambda tx: tx.create_task(
            task_def,
            {"input": [1, None]},
            ownership={"kind": "conversation"},
            conversation_id=root.id,
        )
    )
    host.run([task_def, definition(host.tmp, wire, retry=NO_RETRY)])
    return task


def test_host_abort_reaches_a_child_conversation_without_a_cascade(host):
    """DE31c2's open point: the host's abort of a task-owned child
    conversation marks the child's generation although no ordinary owner
    cascades (Pi aborts it); the owner's handle-abort authority covers it,
    so the run ends ``aborted``, the waiting owner gets ``unanswered`` and
    completes."""
    seen = {}
    wire = Wire()
    wire.release.clear()
    task = _waiting_parent(host, wire, seen)
    scheduler = host.scheduler

    async def main():
        waiter = asyncio.ensure_future(scheduler.await_task(task))
        assert await asyncio.to_thread(wire.entered.wait, WAIT)
        child = await host.conversations.aconversation(seen["child"])
        abort = asyncio.ensure_future(child.aabort())
        await asyncio.wait_for(release_when_marked(scheduler, wire), WAIT)
        await asyncio.wait_for(abort, WAIT)
        return await asyncio.wait_for(waiter, WAIT)

    try:
        record = asyncio.run(main())
    finally:
        wire.release.set()
    assert record.to_tree()["state"] == DONE
    settled = seen["settled"]
    assert (settled["status"], settled["reason"]) == ("unanswered", "aborted")
    (generation,) = generations(host.session, host.storage, seen["child"])
    assert generation["state"]["outcome"]["status"] == "aborted"
    failure, items = child_state(host, seen["child"])
    assert failure["reason"] == "aborted" and items == []


def test_host_input_to_a_sleeping_owners_child_runs(host):
    """A child conversation whose owner task sleeps (no invocation awaits
    it): the host's input runs on the scheduler's main drain and settles;
    ``await_idle`` on the child returns while the owner still sleeps."""
    root = host.conversations.root(agent=MODEL)
    task_def = work(_never)
    sleeping = {"status": "sleeping", "checkpoint": {"phase": "start"}, "until": 1e15}

    def make(tx):
        task = tx.create_task(
            task_def,
            {"input": [1, None]},
            ownership={"kind": "conversation"},
            conversation_id=root.id,
        )
        return task, tx.create_conversation({"kind": "task", "taskId": task}).id

    task, child_id = host.session.commit(make)

    def sleep(tx):
        row = tx.task(task).to_tree()
        tx.set_task({**row, "state": sleeping})

    host.session.commit(sleep)
    wire = Wire()
    host.run([task_def, definition(host.tmp, wire, retry=NO_RETRY)])
    child = host.conversations.conversation(child_id)

    async def main():
        submission = await child.asubmit({"type": "input", "content": "hi"})
        settled = await asyncio.wait_for(submission.await_settled(), WAIT)
        await asyncio.wait_for(child.await_idle(), WAIT)
        return settled

    settled = asyncio.run(main())
    assert settled["status"] == "done" and len(wire.calls) == 1
    (owner,) = [r for r in tasks_of(host, root.id) if r["id"] == task]
    assert owner["state"]["status"] == "sleeping"


def test_wait_for_idle_on_an_idle_conversation_returns(host):
    conversation = ownerless(host)
    host.run([])
    asyncio.run(asyncio.wait_for(conversation.await_idle(), WAIT))
    asyncio.run(asyncio.wait_for(conversation.aabort(), WAIT))


# -- selection: agent, environment, scan ------------------------------------------


def _agent_rig(host):
    from pipy_harness.native.durable.generation_agent import DurableTool
    from pipy_harness.native.tools.base import ToolDefinition

    registry = Registry()
    tools = tuple(
        DurableTool(ToolDefinition(name, name, {"type": "object"}))
        for name in ("read", "bash")
    )
    registry.install(Extension("coding", tools=tools))
    source = AgentSource(registry)
    generation = definition(host.tmp, Wire(), agent=source)
    host.run([generation], agent=source)
    return registry


def test_agent_resolves_each_conversation_with_the_current_registry(host):
    """Pi ``Conversation.agent``: the committed ``pi.agent`` resolved with
    the scheduler's registry snapshot and settings, per conversation, and
    again after a change."""
    _agent_rig(host)
    first = ownerless(
        host,
        AgentChange(
            model=ModelRef("openai", "gpt-test"),
            cwd="/work/a",
            instructions="be brief",
            tools=("read",),
        ),
    )
    second = ownerless(host, AgentChange(cwd="/work/b"))
    agent = first.agent()
    assert agent.model == ModelRef("openai", "gpt-test")
    assert (agent.cwd, agent.instructions) == ("/work/a", "be brief")
    assert [tool.definition.name for tool in agent.tools] == ["read"]
    other = asyncio.run(second.aagent())
    assert other.model is None and other.cwd == "/work/b"
    assert [tool.definition.name for tool in other.tools] == ["read", "bash"]
    first.configure(AgentChange(cwd="/work/c"))
    assert first.agent().cwd == "/work/c"


def test_agent_needs_an_agent_source(host):
    conversation = ownerless(host)
    host.run([])
    with pytest.raises(RuntimeError, match="agent source"):
        conversation.agent()


def test_env_selects_one_environment_per_conversation(tmp_path, backend):
    """Pi example 28: the builder looks up each conversation's sandbox in a
    conversation document set by ``init``; a conversation without one gets
    ``None``; the target carries the agent ``cwd`` and the Session."""
    targets = []

    def build(target):
        assert type(target) is EnvTarget
        targets.append(target)
        sandbox = target.read.snapshot(SANDBOX, conversation_id=target.conversation_id)
        path = None if sandbox is None else sandbox.value.thaw().get("path")
        return None if path is None else SimpleNamespace(cwd=path)

    host = Host(backend, tmp_path, env=build)
    try:

        def sandbox(path):
            def init(tx, cid):
                tx.doc(SANDBOX, conversation_id=cid)["path"] = path

            return init

        alice = ownerless(host, AgentChange(cwd="/agent/alice"), sandbox("/sb/alice"))
        bob = ownerless(host, AgentChange(), sandbox("/sb/bob"))
        none = ownerless(host)
        assert alice.env().cwd == "/sb/alice" and bob.env().cwd == "/sb/bob"
        assert none.env() is None
        assert [(t.conversation_id, t.cwd) for t in targets] == [
            (alice.id, "/agent/alice"),
            (bob.id, None),
            (none.id, None),
        ]
        assert all(t.read is host.session for t in targets)
        assert asyncio.run(alice.aenv()).cwd == "/sb/alice"
    finally:
        host.close()


@pytest.fixture(params=["memory", "sqlite"])
def backend(request):
    return request.param


def test_env_builders_sync_async_and_absent(host, tmp_path):
    conversation = ownerless(host)
    assert conversation.env() is None and asyncio.run(conversation.aenv()) is None

    async def build(target):
        return ("env", target.conversation_id)

    other = Host("memory", tmp_path, env=build)
    try:
        made = ownerless(other)
        assert asyncio.run(made.aenv()) == ("env", made.id)
        with pytest.raises(TypeError, match="aenv"):
            made.env()
    finally:
        other.close()
    plain = Session(MemoryStorage())
    try:
        with pytest.raises(TypeError):
            Conversations(plain, env=1)
    finally:
        plain.close(timeout=5)


async def _never(*_args):
    raise AssertionError("never dispatched")


def test_scan_selects_conversations_by_owner(host):
    """Pi ``scanConversations`` from the host: by owner task and by owner
    conversation, in either order and by page, also after reopen."""
    root = host.conversations.root()

    def make(tx):
        task = tx.create_task(
            work(_never),
            {"input": [1, None]},
            ownership={"kind": "conversation"},
            conversation_id=root.id,
        )
        owned = [
            tx.create_conversation({"kind": "task", "taskId": task}).id
            for _ in range(3)
        ]
        other = tx.create_task(
            work(_never),
            {"input": [1, None]},
            ownership={"kind": "conversation"},
            conversation_id=owned[0],
        )
        nested = tx.create_conversation({"kind": "task", "taskId": other}).id
        return task, owned, nested

    task, owned, nested = host.session.commit(make)

    def ids(page):
        return [record.id for record in page.items]

    def check(conversations):
        first = conversations.scan({"ownerTaskId": task}, 2)
        rest = conversations.scan({"ownerTaskId": task}, 2, first.next)
        assert ids(first) + ids(rest) == owned and rest.next is None
        newest = conversations.scan({"ownerTaskId": task, "order": "descending"}, 5)
        assert ids(newest) == owned[::-1]
        # Owned by a task of the conversation (Pi ``ownerConversationId``).
        mine = asyncio.run(conversations.ascan({"ownerConversationId": root.id}, 10))
        assert ids(mine) == owned
        below = conversations.scan({"ownerConversationId": owned[0]}, 10)
        assert ids(below) == [nested]
        assert ids(conversations.scan({"ownerTaskId": task + 10_000}, 5)) == []
        with pytest.raises(ValueError):
            conversations.scan({"conversationId": root.id}, 5)

    check(host.conversations)
    if host.backend == "sqlite":
        host.reopen()
        check(host.conversations)


# -- watch -------------------------------------------------------------------------


def test_watch_follows_the_conversation(host):
    """Pi ``Conversation.watch`` is DE28d's watch of the conversation."""
    conversation = ownerless(host)
    calls = []
    delivered = threading.Event()

    async def listener(call, _context):
        calls.append(call)
        delivered.set()

    watch = conversation.watch(window=ConversationWindow(min=1, max=5))
    assert watch.value.entries == ()
    watch.start(listener)
    host.session.commit(
        lambda tx: tx.append_entry(conversation.id, {"kind": "app.note", "data": 1})
    )
    assert delivered.wait(WAIT)
    assert [e["kind"] for e in calls[-1].value.thaw()["entries"]] == ["app.note"]
    watch.stop()

    async def again():
        other = await conversation.awatch()
        kinds_seen = [e["kind"] for e in other.value.thaw()["entries"]]
        other.stop()
        return kinds_seen

    assert asyncio.run(again()) == ["app.note"]


# -- SIGKILL -------------------------------------------------------------------------

CUT_CHILD = r"""
import asyncio, os, signal, sys, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.agent import AgentChange, ModelRef
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
path, cut = sys.argv[1:]
session = Session(open_sqlite_storage(path, mode="create"))
conversations = Conversations(session)
child = conversations.create_conversation(
    {"kind": "ownerless"}, agent=AgentChange(model=ModelRef("faux", "faux-1"))
)
scheduler = TaskScheduler(session, [])
scheduler.open()
conversations.attach(scheduler)

def stop(_connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

setattr(sqlite, "_" + cut + "_commit", stop)
asyncio.run(child.asubmit({"type": "input", "content": "once", "requestId": "once"}))
raise AssertionError("the cut did not stop the process")
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_a_host_submit_commit(tmp_path, cut):
    """A SIGKILL before and after COMMIT of a keyed host input: nothing or
    the whole admission over two reopens; submitting again with the same
    request ID admits once."""
    path = tmp_path / "host.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", CUT_CHILD, str(path), cut],
        timeout=30,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    stored = int(cut == "after")
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (child,) = [r.id for r in Conversations(session).scan(None, 10).items]
    finally:
        session.close(timeout=5)
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            storage = session._owner.storage
            entries, rows = history(session, storage, child)
            found = generations(session, storage, child)
            assert (len(entries), len(rows), len(found)) == (stored,) * 3
        finally:
            session.close(timeout=5)
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        conversations = Conversations(session)
        scheduler = TaskScheduler(session, [])
        scheduler.open()
        conversations.attach(scheduler)
        handle = conversations.conversation(child)
        draft = {"type": "input", "content": "once", "requestId": "once"}
        submission = asyncio.run(handle.asubmit(draft))
        storage = session._owner.storage
        entries, rows = history(session, storage, child)
        (generation,) = generations(session, storage, child)
        assert len(entries) == 1 and list(rows) == [submission.id]
        assert rows[submission.id]["runId"] == generation["id"]
    finally:
        session.close(timeout=5)


async def wait_child(_row, runtime, _context):
    """Create the child once, submit with a stable key, wait and finish
    with the settled status; the host aborts the child meanwhile."""
    found = []

    async def scan(tx, _row):
        found.extend(r.id for r in await tx.scan_conversations())
        if not found:
            found.append((await tx.create_conversation()).id)

    await runtime.commit(scan)
    handle = await runtime.conversation(found[0])
    draft = {"type": "input", "content": "work", "requestId": "stable"}
    settled = await (await handle.submit(draft)).wait()
    result = {"status": settled["status"], "reason": settled.get("reason")}
    await runtime.commit(
        lambda _tx, _row: {
            "status": "terminal",
            "outcome": {"status": "completed", "result": result},
        }
    )


waiting = work(wait_child)

HOST_ABORT_CUT = r"""
import asyncio, os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from generation_support import Wire, definition
from test_conversation_host import waiting
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.agent import AgentChange, ModelRef
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.storage import ConversationQuery
path, cut = sys.argv[1], sys.argv[3]
session = Session(open_sqlite_storage(path, mode="create"))
conversations = Conversations(session)
root = conversations.root(agent=AgentChange(model=ModelRef("openai", "gpt-test")))
task = session.commit(lambda tx: tx.create_task(
    waiting, {"input": [1, None]}, ownership={"kind": "conversation"},
    conversation_id=root.id))

def stop(_connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

wire = Wire()
wire.release.clear()
generation = definition(Path(path).parent, wire, retry=GenerationRetry(False, 0, 0))
scheduler = TaskScheduler(session, [waiting, generation])
scheduler.open()
conversations.attach(scheduler)
scheduler.resume()
assert wire.entered.wait(30)
(child,) = conversations.scan({"ownerTaskId": task}, 10).items
# The child's request runs; the host's abort commit is cut.
setattr(sqlite, "_" + cut + "_commit", stop)
asyncio.run(conversations.conversation(child.id).aabort())
raise AssertionError("the cut did not stop the process")
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_a_host_abort_of_a_child(tmp_path, cut):
    """A SIGKILL before or after ``COMMIT`` of the host's abort mark of a
    child conversation, while the child's request runs: two reopens read
    the child generation unmarked or marked. After the restart the owner's
    rerun finds the same child and submission; unmarked, the retried child
    answers; marked, its authority comes from durable state (a plain mark
    in a task-owned conversation): the run is aborted without a request and
    the input settles ``unanswered`` (``aborted``)."""
    from test_conversation_children import run_program

    path = tmp_path / "host-abort.sqlite"
    run_program(HOST_ABORT_CUT, path, cut)

    def located(session):
        conversations = Conversations(session)
        (root_task,) = [
            r.id
            for r in session.read_on_line(
                lambda: (
                    session._owner.storage.scan_tasks(
                        TaskQuery({"kind": "drain.work"}), 10
                    ).items
                )
            )
        ]
        (child,) = conversations.scan({"ownerTaskId": root_task}, 10).items
        return root_task, child.id

    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            task, child = located(session)
            (generation,) = generations(session, session._owner.storage, child)
            assert generation["abortRequested"] is (cut == "after")
            assert "abortReason" not in generation
        finally:
            session.close(timeout=5)
    wire = Wire()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        retry = GenerationRetry(True, 1, 1)
        scheduler = TaskScheduler(
            session, [waiting, definition(tmp_path, wire, retry=retry)]
        )
        scheduler.open()
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), WAIT))
        result = record.to_tree()["state"]["outcome"]["result"]
        entries, rows = history(session, session._owner.storage, child)
        assert len(rows) == 1
        if cut == "before":
            assert result == {"status": "done", "reason": None}
            assert kinds(entries) == ["pi.user", "pi.assistant"]
        else:
            assert result == {"status": "unanswered", "reason": "aborted"}
            assert kinds(entries) == ["pi.user"] and wire.calls == []
        assert live_tasks(session, session._owner.storage, child) == []
    finally:
        session.close(timeout=5)
