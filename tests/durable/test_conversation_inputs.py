"""DE31b: inputs and continues through an invocation-bound handle (Pi v1.5.0).

Pi: harness/submissions.ts ``admitSubmission`` through
harness/harness.ts ``boundConversation``; harness-submit-in-commit.test.ts
("rejects through a tool's conversation handle", "admits atomically from a
tool's commit through its conversation handle", "admits inside a task's
terminal commit", "rejects through a handle once its invocation is aborted,
and once it ended"), harness-continue.test.ts ("is submitted by a tool
through the handle of a conversation it owns, and rejected there while
busy": the admission half; running the child is DE31c),
harness-after-run.test.ts ("starts a fix run with a follow-up a task
admits, after the tasks"), harness-storage-failure.test.ts (a handle
submit on a failing Storage) and harness-ownership.test.ts (the held-mark
case, with an input draft). The tasks are ordinary tasks; a tool's handle
is DE31d.
"""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import Any

import pytest
from ordinary_abort_active_core_support import Active
from restart_policy_live_support import Tickets
from task_migration_support import Rig
from test_conversation_handles import ABORTED, DONE, history, reopen
from test_product_session import isolated  # noqa: F401 - autouse fixture

from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.recovery_catalog import HEADER
from pipy_harness.native.durable.scheduler import InvocationEnded, TaskScheduler
from pipy_harness.native.durable.session import SessionClosedError, SessionFailed
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, SubmissionQuery, TaskQuery
from pipy_harness.native.durable.submissions import LIVE, RUN, start_run
from pipy_harness.native.durable.tasks import define_task

MODEL = AgentChange(model=ModelRef("faux", "faux-1"))
GO = {"type": "input", "content": "go"}


async def cleanup(_row, runtime, _context):
    await runtime.commit(lambda _tx, _row: ABORTED)


def work(phase):
    return define_task(
        "handle.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )


def with_model(session, cid):
    session.commit(lambda tx: configure(tx, cid, MODEL))


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.child = value.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    with_model(value.session, value.child)
    try:
        yield value
    finally:
        value.close()


def run(rig, phase):
    definition = work(phase)
    task = rig.create(definition)
    rig.scheduler = TaskScheduler(rig.session, [definition])
    rig.scheduler.open()
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 10))
    return task, record.to_tree()["state"]


def generations(session, storage, cid):
    """The conversation's live (not terminal) generation task records."""

    def read():
        query = TaskQuery({"conversationId": cid, "kind": GENERATION_NAME})
        page = storage.scan_tasks(query, 100)
        rows = [row.to_tree() for row in page.items]
        return [row for row in rows if row["state"]["status"] != "terminal"]

    return session.read_on_line(read)


def documents(session, storage, cid, *runs):
    def read():
        saved = peek_document(storage, INBOX, cid)
        live = peek_document(storage, LIVE, cid)
        return (
            [] if saved is None else saved["value"]["items"],
            None if live is None else live["value"].get("runFailure"),
            {
                run: peek_document(storage, RUN, cid, key=str(run))["value"]
                for run in runs
            },
        )

    return session.read_on_line(read)


def text_of(entry):
    (arena,) = entry["model"]
    return decode_canonical(arena).content.value


# -- an idle child starts a run -------------------------------------------------


@pytest.mark.parametrize("form", ["own", "in"])
def test_idle_input_starts_a_run_seeded_from_the_agent(rig, form):
    """Pi "admits atomically from a tool's commit through its conversation
    handle": the placed input carries the task's byTaskId; its generation is
    seeded from the child's agent model; a repeated request ID returns it."""
    seen = {}
    draft = {**GO, "content": "from the task", "requestId": "k"}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        if form == "own":
            first = await handle.submit(draft)
            seen["status"] = await first.status()
            again = (await handle.submit({**draft, "whenIdle": "reject"})).id
            seen["ids"] = (first.id, again)
        else:
            ids = []

            async def change(tx, _current):
                ids.append(await handle.submit_in(tx, draft))

            await runtime.commit(change)
            await runtime.commit(change)
            seen["ids"] = tuple(ids)
        await runtime.commit(lambda _tx, _row: DONE)

    task, state = run(rig, phase)
    assert state == DONE
    sid, again = seen["ids"]
    assert again == sid
    entries, rows = history(rig.session, rig.storage, rig.child)
    (entry,) = entries
    assert entry["kind"] == "pi.user" and text_of(entry) == "from the task"
    assert entry["byTaskId"] == task
    (generation,) = generations(rig.session, rig.storage, rig.child)
    record = rows[sid]
    assert record["type"] == "input" and record["status"] == "placed"
    assert record["entry"] == entry["id"] and record["runId"] == generation["id"]
    assert record["requestId"] == "k"
    assert "owner" not in generation and generation["conversationId"] == rig.child
    # Admitted, not dispatched: the scheduler has no generation definition.
    assert generation["state"]["status"] == "pending"
    assert generation["state"]["checkpoint"]["phase"] == "prepare"
    seed = decode_canonical(generation["input"])
    assert (seed.request.provider_name, seed.request.model_id) == ("faux", "faux-1")
    assert seed.request.user_prompt == "from the task"
    assert seed.advertised_tool_names == ()
    items, failure, runs = documents(
        rig.session, rig.storage, rig.child, generation["id"]
    )
    assert items == [] and failure is None
    assert runs[generation["id"]] == {
        "runId": generation["id"],
        "taskId": generation["id"],
        "first": entry["id"],
        "inputs": [sid],
        "active": True,
    }
    if form == "own":
        assert seen["status"] == record
    session, storage = reopen(rig)
    try:
        assert history(session, storage, rig.child) == (entries, rows)
        assert generations(session, storage, rig.child) == [generation]
    finally:
        session.close(timeout=5)


def test_admits_inside_the_task_terminal_commit(rig):
    """Pi "admits inside a task's terminal commit": the task's own
    conversation; a raise after the admission stores nothing."""
    with_model(rig.session, rig.conversation)

    class Boom(Exception):
        pass

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(runtime.conversation_id)

        async def raising(tx, _current):
            await handle.submit_in(tx, {**GO, "content": "lost"})
            raise Boom

        with pytest.raises(Boom):
            await runtime.commit(raising)

        async def terminal(tx, _current):
            sid = await handle.submit_in(tx, {**GO, "content": "from the task"})
            return {**DONE, "outcome": {"status": "completed", "result": sid}}

        await runtime.commit(terminal)

    task, state = run(rig, phase)
    sid = state["outcome"]["result"]
    entries, rows = history(rig.session, rig.storage, rig.conversation)
    (entry,) = entries
    assert text_of(entry) == "from the task" and entry["byTaskId"] == task
    assert list(rows) == [sid] and rows[sid]["status"] == "placed"
    assert len(generations(rig.session, rig.storage, rig.conversation)) == 1


# -- busy and idle rules --------------------------------------------------------


def test_busy_queues_steers_and_follow_ups_and_refuses_rejects(rig):
    """Pi admitSubmission while a run is live: ``whenBusy`` steer/followUp
    queue in ``pi.inbox`` (with their entry), ``reject`` and a continue
    refuse ``busy``; ``whenIdle: reject`` does not apply; a known request ID
    returns first."""
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        first = (await handle.submit({**GO, "requestId": "go"})).id
        steer = (
            await handle.submit(
                {
                    "type": "input",
                    "content": "steer",
                    "whenBusy": "steer",
                    "whenIdle": "reject",
                    "entry": {"kind": "app.steer", "data": {"n": 1}},
                }
            )
        ).id

        later = []

        async def follow(tx, _current):
            later.append(
                await handle.submit_in(tx, {"type": "input", "content": "later"})
            )

        await runtime.commit(follow)
        (later,) = later
        refused = []
        for draft in (
            {**GO, "whenBusy": "reject"},
            {"type": "continue"},
            {"type": "continue", "requestId": "c"},
        ):
            try:
                await handle.submit(draft)
            except DurableProductError as error:
                refused.append(error.code)
        known = (
            await handle.submit({**GO, "requestId": "go", "whenBusy": "reject"})
        ).id
        seen.update(first=first, steer=steer, later=later, refused=refused, known=known)
        await runtime.commit(lambda _tx, _row: DONE)

    _task, state = run(rig, phase)
    assert state == DONE
    assert seen["refused"] == ["busy", "busy", "busy"]
    assert seen["known"] == seen["first"]
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert len(entries) == 1
    assert {sid: row["status"] for sid, row in rows.items()} == {
        seen["first"]: "placed",
        seen["steer"]: "queued",
        seen["later"]: "queued",
    }
    items, _failure, _runs = documents(rig.session, rig.storage, rig.child)
    assert items == [
        {
            "id": seen["steer"],
            "mode": "steer",
            "content": "steer",
            "entry": {"kind": "app.steer", "data": {"n": 1}},
        },
        {"id": seen["later"], "mode": "followUp", "content": "later"},
    ]
    assert len(generations(rig.session, rig.storage, rig.child)) == 1


def test_idle_reject_and_refusals_write_nothing(rig):
    """Pi "rejects through a tool's conversation handle" (``whenIdle:
    reject`` on an idle conversation is ``idle``), and drafts refused before
    the line."""
    bare = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    seen = []

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        unconfigured = await runtime.conversation(bare)
        cases = [
            (handle, {**GO, "whenBusy": "steer", "whenIdle": "reject"}, "idle"),
            (handle, {"type": "input"}, "invalid_request"),
            (handle, {**GO, "whenBusy": "now"}, "invalid_request"),
            (handle, {**GO, "whenIdle": "accept"}, "invalid_request"),
            (handle, {**GO, "entry": {"kind": "pi.user"}}, "invalid_request"),
            (handle, {**GO, "entry": {"kind": ""}}, "invalid_request"),
            (handle, {**GO, "entry": {"kind": "app", "x": 1}}, "invalid_request"),
            (handle, {**GO, "entry": "app"}, "invalid_request"),
            (handle, {**GO, "head": 1}, "invalid_request"),
            (handle, {**GO, "requestId": 3}, "invalid_request"),
            (handle, {"type": "continue", "content": "x"}, "invalid_request"),
            (handle, {"type": "continue", "whenBusy": "steer"}, "invalid_request"),
            (handle, {**GO, "content": [{"type": "text"}]}, "not_supported"),
            (unconfigured, GO, "not_supported"),
            (unconfigured, {"type": "continue"}, "not_supported"),
        ]
        for target, draft, code in cases:
            for form in ("own", "in"):
                try:
                    if form == "own":
                        await target.submit(draft)
                    else:

                        async def change(tx, _c, t=target, d=draft):
                            await t.submit_in(tx, d)

                        await runtime.commit(change)
                except DurableProductError as caught:
                    seen.append(caught.code == code or (draft, caught.code))
        await runtime.commit(lambda _tx, _row: DONE)

    _task, state = run(rig, phase)
    assert state == DONE
    assert seen == [True] * 30
    for cid in (rig.child, bare):
        assert history(rig.session, rig.storage, cid) == ([], {})
        assert generations(rig.session, rig.storage, cid) == []


ENDED: Any = define_task(GENERATION_NAME, 2, lambda _: {"phase": "x"}, {}, cleanup)


def _ended(rig, cid):
    """A generation of ``cid`` that already ended (completed)."""
    task = rig.session.commit(
        lambda tx: tx.create_task(
            ENDED, None, ownership={"kind": "conversation"}, conversation_id=cid
        )
    )
    rig.change(task, lambda row: row.update(state=DONE))
    return task


def _keep(rig, cid, *texts, failure=True):
    """An idle conversation whose failed run kept follow-ups queued
    (afterFailedRun ``keep``): a placed first input, its run (an ended
    generation) ended unanswered with ``runFailure``, then ``texts``
    queued."""
    generation = _ended(rig, cid)

    def change(tx):
        entry = tx.append_entry(cid, {"kind": "pi.user"})
        start_run(tx, cid, entry.id, generation, None)
        run = tx.doc(RUN, conversation_id=cid, key=str(generation), seed=None)
        run["active"] = False
        sid = run["inputs"][0]
        tx.settle_submission(sid, {"status": "unanswered", "reason": "model_error"})
        if failure:
            tx.doc(LIVE, conversation_id=cid)["runFailure"] = {
                "taskId": generation,
                "inputs": [sid],
                "reason": "model_error",
                "first": entry.id,
            }
        items = tx.doc(INBOX, conversation_id=cid)["items"]
        kept = []
        for text in texts:
            row = tx.create_submission(
                {"conversationId": cid, "type": "input", "status": "queued"}
            )
            items.append({"id": row.id, "mode": "followUp", "content": text})
            kept.append(row.id)
        return entry.id, kept

    return rig.session.commit(change)


def test_idle_continue_places_kept_items_and_itself(rig):
    """Pi idle continue: the kept items first (one-at-a-time follow-ups),
    then the continue, in one run opened at the failed run's first entry;
    ``runFailure`` is cleared."""
    first, (kept, other) = _keep(rig, rig.child, "kept", "other")
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        seen["continue"] = (await handle.submit({"type": "continue"})).id
        await runtime.commit(lambda _tx, _row: DONE)

    run(rig, phase)
    (generation,) = generations(rig.session, rig.storage, rig.child)
    gid = generation["id"]
    entries, rows = history(rig.session, rig.storage, rig.child)
    placed = entries[-1]
    assert text_of(placed) == "kept"
    assert rows[kept]["status"] == "placed" and rows[kept]["runId"] == gid
    assert rows[other]["status"] == "queued"
    record = rows[seen["continue"]]
    assert record["type"] == "continue" and record["status"] == "placed"
    assert record["runId"] == gid and "entry" not in record
    items, failure, runs = documents(rig.session, rig.storage, rig.child, gid)
    assert [item["id"] for item in items] == [other]
    assert failure is None
    assert runs[gid]["inputs"] == [kept, seen["continue"]]
    assert runs[gid]["first"] == first
    assert decode_canonical(generation["input"]).request.user_prompt == "kept"


def test_idle_continue_ignores_an_older_runs_failure(rig):
    """``submissions.start_continue`` (DE19d): only the latest run's failure
    gives a continue its first entry; a later run that answered keeps an
    older failure, and the continue opens at the entry it places."""
    _first, (kept,) = _keep(rig, rig.child, "kept")
    _ended(rig, rig.child)
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        seen["continue"] = (await handle.submit({"type": "continue"})).id
        await runtime.commit(lambda _tx, _row: DONE)

    run(rig, phase)
    (generation,) = generations(rig.session, rig.storage, rig.child)
    gid = generation["id"]
    entries, _rows = history(rig.session, rig.storage, rig.child)
    _items, failure, runs = documents(rig.session, rig.storage, rig.child, gid)
    assert runs[gid]["inputs"] == [kept, seen["continue"]]
    assert runs[gid]["first"] == entries[-1]["id"]
    assert failure is None


def test_idle_continue_without_kept_items_or_failure(rig):
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        seen["continue"] = (await handle.submit({"type": "continue"})).id
        await runtime.commit(lambda _tx, _row: DONE)

    run(rig, phase)
    (generation,) = generations(rig.session, rig.storage, rig.child)
    _items, failure, runs = documents(
        rig.session, rig.storage, rig.child, generation["id"]
    )
    assert failure is None and "first" not in runs[generation["id"]]
    assert runs[generation["id"]]["inputs"] == [seen["continue"]]
    assert history(rig.session, rig.storage, rig.child)[0] == []
    assert decode_canonical(generation["input"]).request.user_prompt == ""


def test_idle_input_queues_behind_kept_items(rig):
    """Pi: an idle conversation with queued items queues the input behind
    them and runs a final boundary; one-at-a-time places only the kept one."""
    _first, (kept,) = _keep(rig, rig.child, "kept")
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        seen["input"] = (await handle.submit({**GO, "content": "new"})).id
        await runtime.commit(lambda _tx, _row: DONE)

    run(rig, phase)
    (generation,) = generations(rig.session, rig.storage, rig.child)
    gid = generation["id"]
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert text_of(entries[-1]) == "kept"
    assert rows[kept]["status"] == "placed" and rows[kept]["runId"] == gid
    assert rows[seen["input"]]["status"] == "queued"
    items, failure, runs = documents(rig.session, rig.storage, rig.child, gid)
    assert items == [{"id": seen["input"], "mode": "followUp", "content": "new"}]
    assert failure is None
    assert runs[gid]["inputs"] == [kept]
    assert runs[gid]["first"] == entries[-1]["id"]


# -- lifetime -------------------------------------------------------------------


def test_rejects_inputs_once_aborted_and_once_ended(rig):
    """Pi "rejects through a handle once its invocation is aborted, and once
    it ended", with input drafts: no run reaches the child."""
    seen = {}
    ready, marked, release = threading.Event(), threading.Event(), threading.Event()

    async def phase(_row, runtime, context):
        seen["handle"] = await runtime.conversation(rig.child)
        ready.set()
        await context.signal.wait()
        marked.set()
        assert await asyncio.to_thread(release.wait, 10)

    definition = work(phase)
    task = rig.create(definition)
    scheduler = rig.scheduler = TaskScheduler(rig.session, [definition])
    scheduler.open()
    scheduler.resume()
    assert ready.wait(10)
    late = {**GO, "content": "late"}
    with ThreadPoolExecutor(max_workers=1) as pool:
        aborting = pool.submit(asyncio.run, scheduler.aabort_task(task))
        try:
            assert marked.wait(10)
            handle = seen["handle"]
            with pytest.raises(InvocationEnded):
                asyncio.run(handle.submit(late))
            with pytest.raises(InvocationEnded):
                asyncio.run(rig.session.acommit(lambda tx: handle.submit_in(tx, late)))
        finally:
            release.set()
        assert aborting.result(10) == "marked"
    asyncio.run(asyncio.wait_for(scheduler.await_task(task), 10))
    for draft in (late, {"type": "continue"}):
        with pytest.raises(InvocationEnded):
            asyncio.run(rig.session.acommit(lambda tx: handle.submit_in(tx, draft)))
        with pytest.raises(InvocationEnded):
            asyncio.run(handle.submit(draft))
    assert history(rig.session, rig.storage, rig.child) == ([], {})
    assert generations(rig.session, rig.storage, rig.child) == []


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_held_mark_fences_a_queued_input_submit(tmp_path, monkeypatch, backend):
    """The DE16 held-mark case with an input draft (P10): a handle submit
    queued behind the held mark's storage call raises at grant; no entry,
    submission, run or generation reaches the destination."""
    rig = Rig(backend, tmp_path)
    handles = []
    ready = threading.Event()

    async def earlier(tx, _row):
        await tx.append_entry({"kind": "earlier"})

    async def body(_row, runtime, context):
        handles.append(await runtime.conversation(child))
        await runtime.commit(earlier)
        ready.set()
        await context.signal.wait()

    stored, release = threading.Event(), threading.Event()
    child = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    with_model(rig.session, child)
    active = Active(rig, monkeypatch, body=body)

    def hold(writes):
        if not stored.is_set() and any(
            write.to_tree()["type"] == "task"
            and write.to_tree()["value"]["id"] == active.target
            and write.to_tree()["value"]["abortRequested"]
            for write in writes
        ):
            stored.set()
            assert release.wait(10)

    try:
        active.start()
        assert ready.wait(10)
        tickets = Tickets(rig.session, monkeypatch)
        rig.storage.before_commit = hold
        with ThreadPoolExecutor(max_workers=2) as pool:
            request = pool.submit(active.request)
            try:
                assert stored.wait(5)
                queued = pool.submit(
                    asyncio.run, handles[0].submit({**GO, "content": "late"})
                )
                tickets.wait(1)
                assert not active.marked.is_set()
                release.set()
                with pytest.raises(InvocationEnded):
                    queued.result(5)
                assert active.marked.is_set()
            finally:
                release.set()
                active.release()
            assert request.result(5) == "marked"
        active.done()
        earlier_entries, _ = history(rig.session, rig.storage, rig.conversation)
        assert [e["kind"] for e in earlier_entries] == ["earlier"]
        assert history(rig.session, rig.storage, child) == ([], {})
        assert generations(rig.session, rig.storage, child) == []
        assert not rig.storage.scan_submissions(SubmissionQuery({}), 10).items
    finally:
        release.set()
        active.release()
        rig.close()


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_handle_submit_on_a_failing_storage(tmp_path, backend):
    """Pi harness-storage-failure: the Storage refuses the handle's commit;
    the submit raises, the Session fails, nothing is stored (also after a
    reopen) and the handle rejects afterwards."""
    rig = Rig(backend, tmp_path)
    child = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    with_model(rig.session, child)
    seen = {}

    class DiskGone(Exception):
        pass

    def refuse(writes):
        if any(write.to_tree()["type"] == "submission" for write in writes):
            raise DiskGone

    async def phase(_row, runtime, _context):
        handle = seen["handle"] = await runtime.conversation(child)
        rig.storage.before_commit = refuse
        try:
            await handle.submit(GO)
        except BaseException as error:  # noqa: BLE001 - the observed failure
            seen["error"] = error

    definition = work(phase)
    rig.create(definition)
    scheduler = rig.scheduler = TaskScheduler(rig.session, [definition])
    scheduler.open()
    scheduler.resume()
    try:
        deadline = threading.Event()
        for _ in range(500):
            if "error" in seen:
                break
            deadline.wait(0.01)
        assert isinstance(seen["error"], (DiskGone, SessionFailed)), seen["error"]
        seen["kind"] = type(seen["error"]).__name__
        rig.storage.before_commit = None
        # The invocation ended with the failed Session: the handle rejects.
        with pytest.raises((InvocationEnded, SessionClosedError)):
            asyncio.run(seen["handle"].submit(GO))
    finally:
        rig.storage.before_commit = None
    session, storage = reopen(rig)
    try:
        assert history(session, storage, child) == ([], {})
        assert generations(session, storage, child) == []
    finally:
        session.close(timeout=5)


# -- the product conversation ---------------------------------------------------


class _Product:
    def __init__(self, cid, result=None):
        self._conversation_id = cid
        self.calls = []
        self.result = result

    async def _admission(
        self, tx, kind, message, key, when_idle, *, in_commit=False, on_abort=None
    ):
        self.calls.append((kind, None if message is None else message.content.value))
        self.calls.append((key, when_idle, in_commit))
        if isinstance(self.result, Exception):
            raise self.result
        return type("Admitted", (), {"submission_id": self.result})()


def test_the_product_conversation_admits_through_its_product(rig, monkeypatch):
    """The conversation the product binding names admits idle input and
    continues through DE18d's ``_admission`` (in-commit rules); without its
    registered product it refuses; an input entry is not DE18d's."""
    from pipy_harness.native.durable import conversation_inputs

    rig.session.commit(lambda tx: tx.doc(HEADER).update({"conversation": rig.child}))
    seen = []

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        for draft in ({**GO, "requestId": "p"}, {"type": "continue"}):
            try:
                await handle.submit(draft)
            except DurableProductError as error:
                seen.append(error.code)
        product = _Product(rig.child, DurableProductError("already_admitted"))
        conversation_inputs.register_product(runtime._scheduler, product)
        for draft in (GO, {**GO, "entry": {"kind": "app.x"}}):
            try:
                await handle.submit(draft)
            except DurableProductError as error:
                seen.append(error.code)
        seen.append(product.calls)
        await runtime.commit(lambda _tx, _row: DONE)

    _task, state = run(rig, phase)
    assert state == DONE
    assert seen == [
        "not_supported",
        "not_supported",
        "already_admitted",
        "not_supported",
        [("input", "go"), (None, None, True)],
    ]
    assert history(rig.session, rig.storage, rig.child) == ([], {})
    assert generations(rig.session, rig.storage, rig.child) == []


def test_the_product_registry_keeps_no_product_alive():
    """The registry holds the product weakly: a product that references its
    scheduler (the registry's key) is collected once dropped."""
    import gc
    import weakref

    from pipy_harness.native.durable import conversation_inputs
    from pipy_harness.native.durable.memory import MemoryStorage

    session = Session(MemoryStorage())
    try:
        scheduler = TaskScheduler(session, [])
        product = _Product(1)
        product._scheduler = scheduler
        conversation_inputs.register_product(scheduler, product)
        gone = weakref.ref(product)
        del product, scheduler
        gc.collect()
        assert gone() is None
    finally:
        session.close(timeout=5)


# -- process death at an input submit -------------------------------------------

CUT_CHILD = r"""
import asyncio, os, signal, sys, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tasks import define_task
path, cut = sys.argv[1:]
session = Session(open_sqlite_storage(path, mode="create"))
own = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
child = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
session.commit(lambda tx: configure(tx, child, AgentChange(model=ModelRef("faux", "faux-1"))))

def stop(_connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

async def abort(*args):
    raise AssertionError("abort must not dispatch")

async def phase(task, runtime, context):
    handle = await runtime.conversation(child)
    setattr(sqlite, "_" + cut + "_commit", stop)
    await handle.submit({"type": "input", "content": "once", "requestId": "once"})
    raise AssertionError("the cut did not stop the process")

definition = define_task("handle.work", 1, lambda _: {"phase": "start"}, {"start": phase}, abort)
session.commit(lambda tx: tx.create_task(definition, None, ownership={"kind": "conversation"}, conversation_id=own))
scheduler = TaskScheduler(session, [definition])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_an_input_submit_commit(tmp_path, cut):
    """A SIGKILL before and after COMMIT of a keyed input submit: nothing or
    the whole admission (entry, submission, run, generation); the rerun
    phase submits again with the same request ID and admits once."""
    path = tmp_path / "input.sqlite"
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
    child = 3
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            entries, rows = history(session, session._owner.storage, child)
            found = generations(session, session._owner.storage, child)
            assert (len(entries), len(rows), len(found)) == (stored,) * 3
        finally:
            session.close(timeout=5)

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(child)
        draft = {"type": "input", "content": "once", "requestId": "once"}
        submission = await handle.submit(draft)
        await runtime.commit(
            lambda _tx, _row: {
                **DONE,
                "outcome": {"status": "completed", "result": submission.id},
            }
        )

    definition = define_task(
        "handle.work",
        1,
        lambda _: pytest.fail("reinitialized"),
        {"start": phase},
        cleanup,
    )
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        scheduler = TaskScheduler(session, [definition])
        scheduler.open()
        (task,) = session.read_on_line(
            lambda: [
                row.id
                for row in session._owner.storage.scan_tasks(
                    TaskQuery({"kind": "handle.work"}), 10
                ).items
            ]
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 10))
        state = record.to_tree()["state"]
        assert state["outcome"]["status"] == "completed"
        entries, rows = history(session, session._owner.storage, child)
        (generation,) = generations(session, session._owner.storage, child)
        assert len(entries) == 1 and list(rows) == [state["outcome"]["result"]]
        assert rows[state["outcome"]["result"]]["runId"] == generation["id"]
    finally:
        session.close(timeout=5)


def test_a_run_end_task_admits_a_follow_up_for_a_fix_run(tmp_path):
    """Pi "starts a fix run with a follow-up a task admits, after the
    tasks": the product run is held for its after-run task, so the task's
    handle queues its keyed follow-up (busy); the final boundary after the
    task places it and the same resume runs the fix run."""
    from test_after_run import Probe
    from test_inbox_boundaries import state
    from test_product_after_run import assistants
    from test_product_session import profile, tools
    from tool_support import CountedWire

    from pipy_harness import durable_product_api as api
    from pipy_harness.native.durable.generation_agent import (
        AgentSource,
        DurableTool,
    )
    from pipy_harness.native.durable.generation_run_end import run_end_task
    from pipy_harness.native.durable.registry import Extension, Hook, Registry

    probe = Probe()
    admitted = {}

    async def tests_phase(record, runtime, context):
        label = record["input"]["label"]
        probe.runs.append(label)
        handle = await runtime.conversation(runtime.conversation_id)

        async def done(tx, _current):
            admitted["id"] = await handle.submit_in(
                tx,
                {
                    "type": "input",
                    "content": "fix the tests",
                    "requestId": "fix-1",
                    "whenBusy": "followUp",
                },
            )
            admitted["task"] = runtime.task_id
            await tx.append_entry({"kind": "test.tests", "data": label})
            return {
                "status": "terminal",
                "outcome": {"status": "completed", "result": label},
            }

        await runtime.commit(done, context)

    tests_task = define_task(
        "test.run-tests",
        1,
        lambda _input: {"phase": "run"},
        {"run": tests_phase},
        cleanup,
    )

    async def asks(run, _api, _context):
        probe.asked.append(run)
        if len(probe.asked) == 1:
            return {"tasks": [run_end_task(tests_task, {"label": "run 1"})]}
        return None

    registry_tools = tools(tmp_path)
    registry: Registry[DurableTool] = Registry()
    registry.install(
        Extension(
            "coding",
            tools=tuple(
                DurableTool(registry_tools[name].port.definition)
                for name in ("keyed", "later")
            ),
        )
    )
    registry.install(
        Extension(
            "after-run",
            tasks=(tests_task,),
            hooks=(Hook("pi.generation", {"afterRun": asks}),),
        )
    )

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path, ())),
            tools=registry_tools,
            agent=AgentSource(registry),
        ) as p:
            await p.submit("go")
            result = await p.resume()
            assert result.status == "terminal"
            seen = await state(p)
            storage = p._session._owner.storage

            def by_task():
                query = EntryQuery({"conversationId": p._conversation_id})
                page = storage.scan_entries(query, 100)
                return {e.id: e.to_tree().get("byTaskId") for e in page.items}

            owners = await p._read(by_task)
        return seen, owners

    seen, owners = asyncio.run(asyncio.wait_for(scenario(), 30))
    kinds = [kind for _, kind, _ in seen["trace"] if kind != "pi.system"]
    assert kinds == ["pi.user", "pi.assistant", "test.tests", "pi.user", "pi.assistant"]
    users = [(eid, texts) for eid, kind, texts in seen["trace"] if kind == "pi.user"]
    assert [texts for _, texts in users] == [("go",), ("fix the tests",)]
    assert len(probe.asked) == 2 and probe.runs == ["run 1"]
    # The fix run's history starts with its own input.
    assert probe.asked[1]["first"] == users[1][0]
    fix = seen["submissions"][admitted["id"]]
    assert fix["requestId"] == "fix-1" and fix["status"] == "done"
    assert fix["entry"] == users[1][0] and fix["answer"] == assistants(seen)[-1]
    assert seen["items"] == [] and seen["latest"] == fix["runId"]
    assert seen["runs"][fix["runId"]]["active"] is False
    # Placed by the generation's boundary commit, not by the task's commit.
    assert owners[users[1][0]] not in (None, admitted["task"])
