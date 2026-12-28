"""B06/B30: signals, sleeps on signals and waits ``any`` (Pi 1.6).

Pi 1.12.0 (145f6b3a) ``harness-signals.test.ts``: a value delivered from
outside wakes the task that sleeps on its key, once; a key that served a wait
serves no other; the record says why a task woke.
"""

import asyncio
import queue
import time

import pytest
from generation_support import Wire, definition
from test_conversation_drain import NO_RETRY
from test_conversation_host import host as host  # noqa: PLC0414
from test_conversation_host import ownerless
from test_de17_timers import complete
from test_scheduler_pause import admit
from test_scheduler_pause import owner as owner  # noqa: PLC0414

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.records import RecordError, TaskRecord
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.signals import (
    SUBMISSION_SETTLED,
    SignalState,
    define_signal,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import StorageWrite
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.durable.tx import ReadAfterWrite

TEXT = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
}
ANSWER = define_signal("test.answer", 1, TEXT)
WOKE = {"reason": "signal", "signal": "test.answer", "key": "a"}


async def aborted(_record, runtime, _context):
    await runtime.commit(
        lambda *_: {"status": "terminal", "outcome": {"status": "aborted"}}
    )


def sleep(*keys, until=None, phase="woke"):
    state = {"status": "sleeping", "checkpoint": {"phase": phase}}
    if keys:
        state["signals"] = [ANSWER.key(key) for key in keys]
    return state if until is None else {**state, "until": until}


def task(name, **phases):
    first = next(iter(phases))
    return define_task(name, 1, lambda _: {"phase": first}, phases, aborted)


def ask(*keys, until=None, name="test.ask"):
    """Sleeps on ``keys``, then completes with its wake and their states."""

    async def start(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep(*keys, until=until))

    async def woke(record, runtime, _context):
        states = [await runtime.read_signal(ANSWER, key) for key in keys]
        found = [s and {"kind": s.kind, "value": s.value} for s in states]
        result = {"wake": record["state"].get("wake"), "states": found}
        await runtime.commit(lambda *_: complete(result))

    return task(name, start=start, woke=woke)


def opened(owner, *tasks, **options):
    scheduler = TaskScheduler(owner, tasks, **options)
    scheduler.open()
    return scheduler


def row(owner, id):
    return owner.commit(lambda tx: tx.task(id)).to_tree()


def until_status(owner, id, status):
    end = time.monotonic() + 10
    while (found := row(owner, id)["state"])["status"] != status:
        assert time.monotonic() < end, found
        time.sleep(0.01)
    return found


def result(scheduler, id):
    record = asyncio.run(asyncio.wait_for(scheduler.await_task(id), 10))
    return record.to_tree()["state"]["outcome"]


def value(text):
    return {"kind": "value", "value": {"text": text}}


EXPIRED = {"kind": "expired", "value": None}


def test_define_signal_refuses_bad_names_versions_and_keys():
    with pytest.raises(TypeError, match='without "/"'):
        define_signal("a/b", 1, {})
    with pytest.raises(TypeError, match="positive integer"):
        define_signal("a", 0, {})
    with pytest.raises(TypeError, match="JSON schema"):
        define_signal("a", 1, "string")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="non-empty"):
        ANSWER.key("")
    assert ANSWER.key("k") == {"signal": "test.answer", "key": "k"}


def test_a_delivery_says_what_it_did(owner):
    asking = ask("a")
    id = admit(owner, asking)
    scheduler = opened(owner, asking)
    assert scheduler.signal(999_999, ANSWER, "a", {"text": "x"}) == "not_found"
    for bad in ({"text": 1}, {"text": "x", "n": float("nan")}, object()):
        assert scheduler.signal(id, ANSWER, "a", bad) == "invalid"
    assert scheduler.signal(id, ANSWER, "", {"text": "x"}) == "invalid"
    assert scheduler.signal(id, ANSWER, "a", {"text": "x"}) == "delivered"
    assert scheduler.signal(id, ANSWER, "a", {"text": "y"}) in ("duplicate", "closed")
    assert result(scheduler, id)["result"] == {"wake": WOKE, "states": [value("x")]}
    assert scheduler.signal(id, ANSWER, "a", {"text": "z"}) == "closed"


def test_an_abort_marked_task_takes_no_signal(owner):
    id = admit(owner, ask("a"))
    owner.commit(lambda tx: tx.set_task({**row_in(tx, id), "abortRequested": True}))
    done = owner.commit(lambda tx: tx.signal(id, ANSWER, "a", {"text": "x"}))
    assert done == "closed" and "memos" not in row(owner, id)


def row_in(tx, id):
    return tx.task(id).to_tree()


def test_deliveries_started_together_are_decided_against_each_other(owner):
    id = admit(owner, ask("a"))

    async def change(tx):
        return await asyncio.gather(
            *(tx.signal(id, ANSWER, k, {"text": k}) for k in ("a", "a", "b"))
        )

    done = asyncio.run(owner.acommit(change))
    assert done == ["delivered", "duplicate", "delivered"]
    assert set(row(owner, id)["memos"]) == {
        "pi.signal.test.answer/a",
        "pi.signal.test.answer/b",
    }


def test_a_signal_reads_its_task_first(owner):
    id = admit(owner, ask("a"))

    def change(tx):
        tx.set_task(row_in(tx, id))
        tx.signal(id, ANSWER, "a", {"text": "x"})

    with pytest.raises(ReadAfterWrite):
        owner.commit(change)


def test_a_sleep_wakes_on_the_first_listed_key_and_keeps_the_other(owner):
    """Both values are there before the sleep; each serves one wait."""
    wakes = []

    async def start(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep("a", "b", phase="second"))

    async def second(record, runtime, _context):
        wakes.append(record["state"]["wake"]["key"])
        await runtime.commit(lambda *_: sleep("b", phase="done"))

    async def done(record, runtime, _context):
        wakes.append(record["state"]["wake"]["key"])
        await runtime.commit(lambda *_: complete())

    two = task("test.two", start=start, second=second, done=done)
    id = admit(owner, two)
    for key in ("b", "a"):
        owner.commit(lambda tx, key=key: tx.signal(id, ANSWER, key, {"text": key}))
    assert result(opened(owner, two), id)["status"] == "completed"
    assert wakes == ["a", "b"]


def test_a_sleep_on_signals_holds_no_invocation_and_needs_no_process(owner):
    asking = ask("a")
    id = admit(owner, asking)
    scheduler = opened(owner, asking)
    scheduler.resume()
    until_status(owner, id, "sleeping")
    asyncio.run(scheduler.apause())
    assert scheduler.wake() == {"active": False}
    # A commit of its own delivers without resuming: the task can run now.
    owner.commit(lambda tx: tx.signal(id, ANSWER, "a", {"text": "later"}))
    assert scheduler.wake() == {"active": True}
    assert result(scheduler, id)["result"]["states"] == [value("later")]


def test_the_deadline_expires_the_keys_that_hold_nothing(owner):
    asking = ask("a", "b", until=2000)
    id = admit(owner, asking)
    clock = [1000.0]
    scheduler = opened(owner, asking, now=lambda: clock[0], on_wake=lambda _wake: None)
    scheduler.resume()
    until_status(owner, id, "sleeping")
    asyncio.run(scheduler.apause())
    assert scheduler.wake() == {"active": False, "at": 2000}
    clock[0] = 2000.0
    assert result(scheduler, id)["result"] == {
        "wake": {"reason": "expired"},
        "states": [EXPIRED, EXPIRED],
    }


def test_a_delivery_after_the_deadline_closes_and_expires_the_key():
    """Before the sleep is reserved: the Session's clock decides."""
    clock = [1000.0]
    session = Session(MemoryStorage(), now=lambda: clock[0])
    try:
        id = admit(session, ask("a"))
        session.commit(
            lambda tx: tx.set_task({**row_in(tx, id), "state": sleep("a", until=1500)})
        )
        clock[0] = 1500.0
        late = session.commit(lambda tx: tx.signal(id, ANSWER, "a", {"text": "x"}))
        assert late == "closed"
        assert row(session, id)["memos"] == {
            "pi.signal.test.answer/a": {"expired": True}
        }
    finally:
        session.close()


def test_a_key_delivered_late_is_kept_when_another_already_ended_the_sleep(owner):
    """The sleep ended with ``a`` before its deadline, only its task has not
    run yet: ``b`` is stored for the next sleep (Pi would lose it)."""

    async def start(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep("a", "b", until=2000, phase="second"))

    async def second(record, runtime, _context):
        assert record["state"]["wake"] == WOKE
        await runtime.commit(lambda *_: sleep("b", phase="done"))

    async def done(_record, runtime, _context):
        state = await runtime.read_signal(ANSWER, "b")
        await runtime.commit(lambda *_: complete(state.value))

    late = task("test.late", start=start, second=second, done=done)
    id = admit(owner, late)
    scheduler = opened(owner, late, now=lambda: 1000.0, on_wake=lambda _wake: None)
    scheduler.resume()
    until_status(owner, id, "sleeping")
    asyncio.run(scheduler.apause())
    # The Session's own clock is long past the deadline of 2000 ms.
    memos = {"pi.signal.test.answer/a": {"version": 1, "value": {"text": "a"}}}
    owner.commit(lambda tx: tx.set_task({**row_in(tx, id), "memos": memos}))
    sent = owner.commit(lambda tx: tx.signal(id, ANSWER, "b", {"text": "b"}))
    assert sent == "delivered"
    assert result(scheduler, id)["result"] == {"text": "b"}


@pytest.mark.parametrize("first", ["consumed", "expired"])
def test_a_key_that_served_a_wait_serves_no_other(owner, first):
    until = 1 if first == "expired" else None

    async def start(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep("a", until=until, phase="again"))

    async def again(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep("a"))

    twice = task("test.twice", start=start, again=again)
    id = admit(owner, twice)
    if first == "consumed":
        owner.commit(lambda tx: tx.signal(id, ANSWER, "a", {"text": "x"}))
    outcome = result(opened(owner, twice), id)
    assert outcome["status"] == "faulted"
    used = "it expired" if first == "expired" else "it already woke a wait"
    assert outcome["error"]["message"].endswith(f"signal test.answer key a: {used}")


def test_a_sleep_needs_something_to_wait_for(owner):
    async def start(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep())

    nothing = task("test.nothing", start=start)
    id = admit(owner, nothing)
    outcome = result(opened(owner, nothing), id)
    assert outcome["status"] == "faulted"
    assert "sleep" in outcome["error"]["message"].lower()


def test_an_abort_ends_a_sleep_on_signals_at_once(owner):
    asking = ask("a")
    id = admit(owner, asking)
    scheduler = opened(owner, asking)
    scheduler.resume()
    until_status(owner, id, "sleeping")
    assert asyncio.run(scheduler.aabort_task(id)) == "marked"
    assert result(scheduler, id)["status"] == "aborted"


def test_reading_migrates_an_older_value_and_refuses_a_newer_one(owner):
    seen = []
    newer = define_signal(
        "test.answer", 2, {"type": "string"}, migrate=lambda old, _v: old["text"]
    )
    bad = define_signal("test.answer", 2, {"type": "string"}, migrate=lambda old, _v: 1)

    async def start(_record, runtime, _context):
        for token in (newer, define_signal("test.answer", 2, {}), bad):
            try:
                seen.append(await runtime.read_signal(token, "a"))
            except ValueError as error:
                seen.append(str(error))
        try:
            await runtime.read_signal(ANSWER, "b")
        except ValueError as error:
            seen.append(str(error))
        seen.append(await runtime.read_signal(ANSWER, "none"))
        await runtime.commit(lambda *_: complete())

    reading = task("test.read", start=start)
    id = admit(owner, reading)
    owner.commit(lambda tx: tx.signal(id, ANSWER, "a", {"text": "old"}))
    owner.commit(lambda tx: tx.signal(id, newer, "b", "new"))
    assert result(opened(owner, reading), id)["status"] == "completed"
    assert seen == [
        SignalState("value", "old"),
        "Signal test.answer has no migration from version 1",
        "Signal test.answer migration from version 1 returned an invalid value",
        "Signal test.answer value has version 2, newer than 1",
        None,
    ]


def test_a_task_that_signals_itself_keeps_the_value_with_its_new_state(owner):
    async def start(_record, runtime, _context):
        async def change(tx, _row):
            assert await tx.signal(runtime.task_id, ANSWER, "a", {"text": "me"}) == (
                "delivered"
            )
            return sleep("a")

        await runtime.commit(change)

    async def woke(record, runtime, _context):
        await runtime.commit(lambda *_: complete(record["state"]["wake"]))

    own = task("test.self", start=start, woke=woke)
    id = admit(owner, own)
    assert result(opened(owner, own), id)["result"] == WOKE


def any_parent(child, entered):
    """Waits ``any`` on two children, aborts the live one, ends with its wake."""

    async def start(_record, runtime, _context):
        async def change(tx, _row):
            on = [await tx.create_task(child, {}) for _ in range(2)]
            return {
                "status": "waiting",
                "checkpoint": {"phase": "joined", "on": on},
                "on": on,
                "policy": "any",
            }

        await runtime.commit(change)
        entered.put(True)

    async def joined(record, runtime, _context):
        for id in record["state"]["checkpoint"]["on"]:
            await runtime.abort_owned(id)
        await runtime.commit(lambda *_: complete(record["state"]["wake"]))

    return task("test.any", start=start, joined=joined)


def test_a_wait_any_ends_with_the_first_ended_task(owner):
    child, entered = ask("a"), queue.Queue()
    parent = any_parent(child, entered)
    id = admit(owner, parent)
    scheduler = opened(owner, child, parent)
    scheduler.resume()
    entered.get(timeout=10)
    first, second = until_status(owner, id, "waiting")["on"]
    for each in (first, second):
        until_status(owner, each, "sleeping")
    asyncio.run(scheduler.apause())
    assert scheduler.wake() == {"active": False}
    assert row(owner, id)["state"]["status"] == "waiting"
    assert scheduler.signal(second, ANSWER, "a", {"text": "done"}) == "delivered"
    assert result(scheduler, id) == {
        "status": "completed",
        "result": {"reason": "tasks", "ended": [second]},
    }
    assert row(owner, first)["state"]["outcome"]["status"] == "aborted"


def test_a_woken_task_keeps_its_wake_until_another_checkpoint(tmp_path):
    """Also through a commit of the same checkpoint, which is no progress,
    and through a reopen."""
    path = str(tmp_path / "wake.sqlite")
    seen, runs = [], []

    async def start(_record, runtime, _context):
        await runtime.commit(lambda *_: sleep("a"))

    async def current(runtime):
        found = []
        await runtime.commit(lambda _tx, row: found.append(row))
        return found[0]["state"].get("wake"), found[0].get("restarts")

    async def woke(record, runtime, _context):
        await runtime.commit(
            lambda *_: {"status": "running", "checkpoint": {"phase": "woke"}}
        )
        seen.append(await current(runtime))
        runs.append(1)
        if len(runs) == 1:
            await runtime.signal.wait()  # the close stops the first run
            return
        await runtime.commit(
            lambda *_: {"status": "running", "checkpoint": {"phase": "after"}}
        )

    async def after(_record, runtime, _context):
        seen.append(await current(runtime))
        await runtime.commit(lambda *_: complete())

    keep = task("test.keep", start=start, woke=woke, after=after)
    session = Session(open_sqlite_storage(path, mode="create"))
    id = admit(session, keep)
    scheduler = opened(session, keep)
    scheduler.signal(id, ANSWER, "a", {"text": "go"})
    end = time.monotonic() + 10
    while not runs:
        assert time.monotonic() < end
        time.sleep(0.01)
    session.close()
    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert row(session, id)["state"] == {
            "status": "pending",
            "checkpoint": {"phase": "woke"},
            "wake": WOKE,
        }
        assert result(opened(session, keep), id)["status"] == "completed"
    finally:
        session.close()
    assert [wake for wake, _ in seen] == [WOKE, WOKE, None]


@pytest.mark.parametrize(
    "state",
    [
        {"status": "sleeping", "checkpoint": {}},
        {"status": "sleeping", "checkpoint": {}, "signals": []},
        {"status": "sleeping", "checkpoint": {}, "signals": [{"signal": "a"}]},
        {
            "status": "sleeping",
            "checkpoint": {},
            "signals": [{"signal": "a", "key": ""}],
        },
        {"status": "pending", "checkpoint": {}, "wake": {"reason": "signal"}},
        {"status": "running", "checkpoint": {}, "wake": {"reason": "tasks"}},
        {"status": "waiting", "checkpoint": {}, "on": [], "policy": "first"},
        {
            "status": "sleeping",
            "checkpoint": {},
            "until": 1,
            "wake": {"reason": "time"},
        },
    ],
)
def test_a_record_refuses_other_shapes(state):
    base = {
        "id": 2,
        "conversationId": 1,
        "kind": "k",
        "version": 1,
        "input": None,
        "background": False,
        "abortRequested": False,
    }
    with pytest.raises(RecordError):
        TaskRecord({**base, "state": state})


# -- submissions that notify a task ----------------------------------------------


SETTLED = "pi.signal.pi.submission-settled/"


def waiter(*keys):
    """Sleeps on the settlement keys, then completes with the first one's record."""

    async def start(_record, runtime, _context):
        signals = [SUBMISSION_SETTLED.key(key) for key in keys]
        await runtime.commit(lambda *_: {**sleep(), "signals": signals})

    async def woke(_record, runtime, _context):
        state = await runtime.read_signal(SUBMISSION_SETTLED, keys[0])
        await runtime.commit(lambda *_: complete(state and state.value))

    return task("test.waiter", start=start, woke=woke)


def test_the_commit_that_settles_a_submission_signals_its_task(host):
    """An input answered by its run, and a write settled at its admission."""
    conversation, waiting = ownerless(host), waiter("settled")
    wire = Wire()
    wire.release.clear()
    ids = [admit(host.session, waiting) for _ in range(2)]
    batches = []

    def observe(commit):
        batches.append([c.to_tree() for c in commit.changes if type(c) is StorageWrite])

    host.session.observe_commits(CommitCallback(observe))
    host.run([definition(host.tmp, wire, retry=NO_RETRY), waiting])

    async def main():
        note = await conversation.asubmit(
            {
                "type": "write",
                "entry": {"kind": "app.note", "data": 1},
                "notify": {"taskId": ids[1], "key": "settled"},
            }
        )
        draft = {
            "type": "input",
            "content": "go",
            "requestId": "once",
            "notify": {"taskId": ids[0], "key": "settled"},
        }
        submission = await conversation.asubmit(draft)
        # A known request keeps the task it was admitted with.
        again = {**draft, "notify": {"taskId": ids[1], "key": "other"}}
        assert (await conversation.asubmit(again)).id == submission.id
        wire.release.set()
        return await note.astatus(), await asyncio.wait_for(
            submission.await_settled(), 20
        )

    note, settled = asyncio.run(main())
    assert (note["status"], settled["status"]) == ("done", "done")
    assert [result(host.scheduler, id)["result"] for id in ids] == [settled, note]
    (batch,) = [b for b in batches if {"type": "submission", "value": settled} in b]
    (signalled,) = [w["value"] for w in batch if w["value"]["id"] == ids[0]]
    assert list(signalled["memos"]) == [SETTLED + "settled"]


def test_two_settlements_in_one_commit_reach_one_task(host):
    waiting = waiter("one", "two")
    id = admit(host.session, waiting)
    cid = ownerless(host).id

    def change(tx):
        for key in ("one", "two"):
            tx.create_submission(
                {
                    "conversationId": cid,
                    "type": "write",
                    "status": "unanswered",
                    "reason": "stale",
                    "notify": {"taskId": id, "key": key},
                }
            )

    host.session.commit(change)
    assert set(row(host.session, id)["memos"]) == {SETTLED + "one", SETTLED + "two"}


def test_a_task_to_notify_that_is_gone_fails_nothing(host):
    conversation = ownerless(host)
    host.run([definition(host.tmp, Wire(), retry=NO_RETRY)])
    entry = {"kind": "app.note", "data": 1}
    draft = {"type": "write", "entry": entry, "notify": {"taskId": 999, "key": "k"}}

    async def main():
        written = await conversation.asubmit(draft)
        for bad in (
            {"taskId": 0, "key": "k"},
            {"taskId": 1},
            {"taskId": 1, "key": ""},
            None,
        ):
            with pytest.raises(DurableProductError):
                await conversation.asubmit({**draft, "notify": bad})
        return await written.astatus()

    assert asyncio.run(main())["status"] == "done"


@pytest.mark.parametrize(
    "bad",
    [
        17,
        {"id": 2, "conversationId": 1, "type": "input", "status": "done"},
        {
            "id": 2,
            "conversationId": 1,
            "type": "input",
            "status": "unanswered",
            "reason": "x",
            "entry": "e1",
        },
    ],
)
def test_a_settlement_key_takes_only_a_settled_record(owner, bad):
    id = admit(owner, waiter("settled"))
    done = owner.commit(lambda tx: tx.signal(id, SUBMISSION_SETTLED, "settled", bad))
    assert done == "invalid"
