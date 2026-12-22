"""DE19b: the postTools and final boundaries consume the inbox (Pi v1.5.0).

Pi: inbox.ts#prepareBoundary/applyBoundary, generation.ts#answer and
#finishToolRound, harness-inbox.test.ts ("places every follow-up in one
successor run", "makes a head write stale behind a reset", "ends the run at a
queued reset after tools"). Native tool rounds continue in the same generation,
so a postTools boundary keeps the run's generation and run ID.
"""

import asyncio
import json
import threading

import pytest
from generation_support import Wire
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile, tools
from test_submission_inbox import withdraw

from pipy_harness import durable_product_api as api
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable import inbox
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.inspection_read import entries, peek_document, tasks
from pipy_harness.native.durable.resolution import GENERATION_ADMISSION
from pipy_harness.native.durable.storage import SubmissionQuery
from pipy_harness.native.durable.submissions import LIVE, RUN

MODES = ("one-at-a-time", "all")


class Script(Wire):
    """Answer ``done``; call ``keyed`` on the listed request numbers."""

    def __init__(self, tool_at=(), hold_at=0):
        super().__init__()
        self.tool_at = set(tool_at)
        self.hold_at = hold_at
        self.bodies = []
        self.reached = threading.Event()
        self.gate = threading.Event()
        self.gate.set()

    def post_json(self, url, **kwargs):
        self.bodies.append(kwargs["body"])
        index = len(self.bodies) - 1
        self.tool_calls = ("keyed",) if index in self.tool_at else ()
        if index == self.hold_at:
            self.reached.set()
            assert self.gate.wait(10)
        return super().post_json(url, **kwargs)

    def texts(self, n):
        result = []
        for message in self.bodies[n]["messages"]:
            if message["role"] == "system":
                continue
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content)
            result.append((message["role"], content))
        return result


def user(text):
    return encode_canonical(AgentUserMessage(ProductContent(text)))


async def queue(p, mode, payload, key=None):
    def admit(tx):
        return inbox.admit(tx, p._conversation_id, mode, payload, request_id=key).id

    return await asyncio.to_thread(p._session.commit, admit)


async def state(p):
    """Committed observations: entries, inbox, submissions, runs, live, header."""

    def read():
        storage = p._session._owner.storage
        cid = p._conversation_id
        trace = []
        for eid, record in sorted(entries(storage, cid).items()):
            tree = record.to_tree()
            texts = []
            for arena in tree.get("model", []):
                message = decode_canonical(arena)
                texts.append(message.content.value)
            trace.append((eid, tree["kind"], tuple(texts)))
        saved = peek_document(storage, inbox.INBOX, cid)
        items = [] if saved is None else saved["value"]["items"]
        rows = storage.scan_submissions(SubmissionQuery({"conversationId": cid}), 100)
        submissions = {r.id: r.to_tree() for r in rows.items}
        header = p._header()
        runs = {}
        for row in tasks(storage, cid):
            run = peek_document(storage, RUN, cid, key=str(row["id"]))
            if run is not None:
                runs[row["id"]] = run["value"]
        live = peek_document(storage, LIVE, cid)
        return {
            "trace": trace,
            "items": items,
            "submissions": submissions,
            "runs": runs,
            "live": None if live is None else live["value"],
            "latest": header.get("latest_generation"),
            "tasks": {r["id"]: r["state"]["status"] for r in tasks(storage, cid)},
        }

    return await p._read(read)


def model_boundaries(queued, steering, follow_up):
    """Pi applyBoundary at successive final boundaries of tool-free runs."""
    runs = []
    remaining = list(queued)
    writes = []
    while True:
        writes.extend(i for i in remaining if i[1] == "write")
        remaining = [i for i in remaining if i[1] != "write"]

        def pick(mode, queue_mode, items):
            found = [i for i in items if i[1] == mode]
            return found if queue_mode == "all" else found[:1]

        users = pick("steer", steering, remaining) + pick(
            "followUp", follow_up, remaining
        )
        users.sort(key=remaining.index)
        if not users:
            return writes, runs
        runs.append([u[0] for u in users])
        remaining = [i for i in remaining if i not in users]


async def run_held(p, wire, enqueue):
    """Hold the selected provider request, queue items, then resume to idle."""
    wire.gate.clear()
    running = asyncio.create_task(p.resume())
    try:
        assert await asyncio.to_thread(wire.reached.wait, 5)
        queued = await enqueue()
    finally:
        wire.gate.set()
    return queued, await running


async def interleaved(p):
    return [
        ("s1", "steer", await queue(p, "steer", "s1", "s1")),
        (
            "w1",
            "write",
            await queue(p, "write", {"kind": "note", "model": [user("w1")]}),
        ),
        ("f1", "followUp", await queue(p, "followUp", "f1")),
        ("s2", "steer", await queue(p, "steer", "s2")),
        ("w2", "write", await queue(p, "write", {"kind": "mark", "edits": []})),
        ("f2", "followUp", await queue(p, "followUp", "f2")),
    ]


@pytest.mark.parametrize("follow_up", MODES)
@pytest.mark.parametrize("steering", MODES)
def test_final_boundary_trace_in_all_queue_modes(tmp_path, stores, steering, follow_up):  # noqa: F811
    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            p._config.queue_modes = (steering, follow_up)
            first = await p.submit("first")
            queued, result = await run_held(p, wire, lambda: interleaved(p))
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
            seen = await state(p)
        writes, runs = model_boundaries(
            [(name, mode) for name, mode, _ in queued], steering, follow_up
        )
        ids = {name: sid for name, _, sid in queued}
        expected = [("pi.user", ("first",)), ("pi.assistant", ("done",))]
        expected += [("note", ("w1",)), ("mark", ())]
        for names in runs:
            expected += [("pi.user", (n,)) for n in names]
            expected.append(("pi.assistant", ("done",)))
        assert [(k, t) for _, k, t in seen["trace"]] == expected
        assert seen["items"] == []
        assert len(wire.bodies) == 1 + len(runs)
        # The second request sees the answer, both writes' model and its users.
        assert wire.texts(1) == [
            ("user", "first"),
            ("assistant", "done"),
            ("user", "w1"),
            *[("user", n) for n in runs[0]],
        ]
        # Each successor run is identified by its own first generation.
        generations = sorted(seen["runs"])
        assert generations[0] == first.generation_task_id
        assert len(generations) == 1 + len(runs)
        assert seen["latest"] == generations[-1]
        assert result.task_id == generations[-1]
        for n, (generation, names) in enumerate(
            zip(generations[1:], runs, strict=True)
        ):
            run = seen["runs"][generation]
            assert run["inputs"] == [ids[n] for n in names]
            assert run["active"] is False and run["runId"] == generation
            answers = set()
            for name in names:
                row = seen["submissions"][ids[name]]
                assert row["status"] == "done" and row["runId"] == generation
                answers.add(row["answer"])
            assert len(answers) == 1
            # Pi LiveRun.first: the first entry the starting boundary placed.
            opener = "w1" if n == 0 else names[0]
            assert run["first"] == seen["submissions"][ids[opener]]["entry"]
        assert all(
            seen["submissions"][ids[name]]["status"] == "done" for name, _ in writes
        )
        assert seen["live"] in (None, {})

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("steering", MODES)
def test_post_tools_steers_join_the_run(tmp_path, steering):
    registry = tools(tmp_path)

    async def exercise():
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            p._config.queue_modes = (steering, "one-at-a-time")
            first = await p.submit("first")

            async def enqueue():
                return [
                    await queue(p, "steer", "s1"),
                    await queue(p, "followUp", "f1"),
                    await queue(p, "steer", "s2"),
                    await queue(p, "write", {"kind": "note", "model": [user("w1")]}),
                ]

            (s1, f1, s2, w1), result = await run_held(p, wire, enqueue)
            seen = await state(p)
        run1 = first.generation_task_id
        steers = [s1] if steering == "one-at-a-time" else [s1, s2]
        # The same generation continues after tools with the selected steers.
        texts = wire.texts(1)
        assert texts[0] == ("user", "first") and texts[1][0] == "assistant"
        assert texts[2][0] == "tool"
        assert texts[3:] == [
            ("user", "w1"),
            *[("user", t) for t in (["s1"] if len(steers) == 1 else ["s1", "s2"])],
        ]
        assert seen["runs"][run1]["inputs"] == [first.submission_id, *steers]
        assert seen["runs"][run1]["taskId"] == run1
        answer = seen["submissions"][first.submission_id]["answer"]
        for sid in steers:
            assert seen["submissions"][sid]["runId"] == run1
            assert seen["submissions"][sid]["answer"] == answer
        assert seen["submissions"][w1]["status"] == "done"
        # Final boundary: the remaining steer (one mode) and the follow-up.
        successor = [g for g in seen["runs"] if g != run1]
        assert len(successor) == 1
        later = [f1] if steering == "all" else [f1, s2]
        assert seen["runs"][successor[0]]["inputs"] == sorted(later)
        assert seen["items"] == []
        assert result.task_id == successor[0]
        assert len(wire.bodies) == 3

    asyncio.run(asyncio.wait_for(exercise(), 30))


async def reset_scenario(p, wire):
    return await run_held(p, wire, lambda: reset_enqueue(p))


def check_reset(seen, first, ids, wire=None):
    f1, reset, late, s1 = ids
    run1 = first.generation_task_id
    old = seen["submissions"][first.submission_id]
    assert (old["status"], old["reason"]) == ("unanswered", "reset")
    assert seen["runs"][run1]["active"] is False
    assert seen["submissions"][reset]["status"] == "done"
    stale = seen["submissions"][late]
    assert (stale["status"], stale["reason"]) == ("unanswered", "stale")
    successor = [g for g in seen["runs"] if g != run1]
    assert len(successor) == 1
    assert seen["runs"][successor[0]]["inputs"] == [f1, s1]
    assert seen["latest"] == successor[0]
    reset_entry = seen["submissions"][reset]["entry"]
    assert seen["runs"][successor[0]]["first"] == reset_entry
    assert seen["live"]["runFailure"] == {
        "taskId": run1,
        "inputs": [first.submission_id],
        "reason": "reset",
        "first": first.entry_id,
    }
    assert seen["items"] == []
    if wire is not None:
        assert wire.texts(1) == [("user", "ctx"), ("user", "f1"), ("user", "s1")]
    return successor[0]


@pytest.mark.usefixtures("stores")
def test_queued_reset_after_tools_ends_the_run(tmp_path):
    registry = tools(tmp_path)

    async def exercise():
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            first = await p.submit("first")
            ids, result = await reset_scenario(p, wire)
            seen = await state(p)
        successor = check_reset(seen, first, ids, wire)
        assert result.task_id == successor
        assert seen["tasks"][first.generation_task_id] == "terminal"
        answer = seen["submissions"][ids[0]]["answer"]
        assert seen["submissions"][ids[3]]["answer"] == answer
        assert len(wire.bodies) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


def _boundary_commit(target):
    def matches(writes):
        for write in writes:
            value = write.to_tree()
            if value["type"] == "submission" and value["value"]["id"] == target:
                return value["value"]["status"] == "placed"
        return False

    return matches


async def cut_boundary(p, wire, storage, scenario, cut):
    """Run to the boundary commit and cut it once on the given side."""
    fired = []

    async def enqueue():
        if scenario == "final":
            found = [
                await queue(p, "followUp", "f1"),
                await queue(p, "write", {"kind": "note", "model": [user("w1")]}),
            ]
        else:
            found = await reset_enqueue(p)
        matches = _boundary_commit(found[0])

        def stop(writes):
            if not fired and matches(writes):
                fired.append(True)
                raise RuntimeError("cut boundary")

        storage.cut_writes(cut, stop)
        return found

    try:
        await run_held(p, wire, enqueue)
    except Exception:  # noqa: BLE001 - the cut fails the Session
        pass
    finally:
        try:
            await p.close()
        except Exception:  # noqa: BLE001 - the failed Session reports on close
            pass
    assert fired


async def reopened_twice(path, registry):
    """Two dispatch-free reopens observe the same committed state."""
    previous = None
    for _ in range(2):
        async with await api.open_durable_product_session(
            path, workspace=path.parent, tools=registry
        ) as reopened:
            seen = await state(reopened)
            if previous is not None:
                assert seen == previous
            previous = seen
    return seen


def check_cut(seen, first, cut, scenario):
    ids = sorted(i for i in seen["submissions"] if i != first.submission_id)
    row = seen["submissions"][ids[0]]
    if cut == "before":
        assert row["status"] == "queued"
        assert seen["runs"][first.generation_task_id]["active"] is True
        assert [i["id"] for i in seen["items"]] == sorted(
            i for i, r in seen["submissions"].items() if r["status"] == "queued"
        )
        assert seen["latest"] == first.generation_task_id
        assert seen["live"] is None
    else:
        assert row["status"] == "placed"
        assert seen["latest"] == row["runId"] != first.generation_task_id
        assert seen["items"] == []
        if scenario == "reset":
            assert seen["live"]["runFailure"]["reason"] == "reset"
    return ids


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("scenario", ["final", "reset"])
def test_cut_either_side_of_placement(tmp_path, stores, scenario, cut):  # noqa: F811
    registry = tools(tmp_path) if scenario == "reset" else {}

    async def exercise():
        wire = Script(tool_at={0} if scenario == "reset" else ())
        path = tmp_path / "session.sqlite"
        p = await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools=registry
        )
        first = await p.submit("first")
        await cut_boundary(p, wire, stores[str(path)], scenario, cut)
        calls = len(wire.bodies)
        ids = check_cut(await reopened_twice(path, registry), first, cut, scenario)
        assert len(wire.bodies) == calls
        # Replay: a fresh product resumes to idle with no further cut.
        replay = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, replay), tools=registry
        ) as reopened:
            result = await reopened.resume()
            assert result.status == "terminal"
            seen = await state(reopened)
        if scenario == "reset":
            check_reset(seen, first, ids)
        else:
            assert [(k, t) for _, k, t in seen["trace"]] == [
                ("pi.user", ("first",)),
                ("pi.assistant", ("done",)),
                ("note", ("w1",)),
                ("pi.user", ("f1",)),
                ("pi.assistant", ("done",)),
            ]
            assert seen["runs"][seen["latest"]]["inputs"] == [ids[0]]
            assert seen["submissions"][first.submission_id]["status"] == "done"
        # The settled provider receipt is never requested again.
        assert len(wire.bodies) + len(replay.bodies) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


async def reset_enqueue(p):
    first_entry = min((await state(p))["trace"])[0]
    return [
        await queue(p, "followUp", "f1"),
        await queue(
            p, "write", {"kind": "reset", "head": "self", "model": [user("ctx")]}
        ),
        await queue(p, "write", {"kind": "late", "head": first_entry}),
        await queue(p, "steer", "s1"),
    ]


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_final_boundary(tmp_path, cut):
    import signal
    import sqlite3
    import subprocess
    import sys
    from contextlib import closing
    from pathlib import Path

    path = tmp_path / "session.sqlite"
    program = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_inbox_boundaries import Script, queue, run_held
from test_initial_submission_identity import create
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    wire = Script()
    product = await create(Path(sys.argv[2]), wire)
    await product.submit("first")
    async def enqueue():
        target = await queue(product, "followUp", "f1")
        def stop(db):
            row = db.execute(
                f"SELECT status FROM {TABLES['submissions']} WHERE id = ?", (target,)
            ).fetchone()
            if row is None or row[0] != "placed":
                return
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain inside the hook until the kernel delivers the process signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")
        setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
        return target
    await run_held(product, wire, enqueue)
asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=30,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    async def exercise():
        previous = None
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as p:
                seen = await state(p)
                if previous is not None:
                    assert seen == previous
                previous = seen
        first, f1 = sorted(seen["submissions"])
        if cut == "before":
            assert seen["submissions"][f1]["status"] == "queued"
            assert [i["id"] for i in seen["items"]] == [f1]
            assert seen["submissions"][first]["status"] == "placed"
        else:
            assert seen["submissions"][f1]["status"] == "placed"
            assert seen["items"] == []
            assert seen["latest"] == seen["submissions"][f1]["runId"]
            assert seen["submissions"][first]["status"] == "done"
        wire = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            await p.resume()
            seen = await state(p)
        assert [(k, t) for _, k, t in seen["trace"]] == [
            ("pi.user", ("first",)),
            ("pi.assistant", ("done",)),
            ("pi.user", ("f1",)),
            ("pi.assistant", ("done",)),
        ]
        assert len(wire.bodies) == 1
        assert json.dumps(seen["runs"][seen["latest"]]["inputs"]) == json.dumps([f1])

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_changed_catalog_recovery_leaves_the_inbox_queued(tmp_path):
    """A narrowed recovery catalog must not seed a successor with saved tools."""
    from interrupted_cut_support import provider_bodies, raw
    from test_tool_interrupted_sdk import cold, start_cut

    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    start_cut(tmp_path, "effect", "safe")
    cid = next(r for r in raw(tmp_path)["tasks"] if r["kind"] == "pi.generation")[
        "conversationId"
    ]
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        sid = session.commit(
            lambda tx: inbox.admit(tx, cid, "followUp", "later", request_id="f").id
        )
    finally:
        session.close()
    result, _ = cold(tmp_path, replay="safe", current="missing")
    assert result["event"] == "result" and result["status"] == "terminal", result
    data = raw(tmp_path)
    assert [r["id"] for r in data["tasks"] if r["kind"] == "pi.generation"] == [
        next(r["id"] for r in data["tasks"] if r["kind"] == "pi.generation")
    ]
    body = provider_bodies(tmp_path)[-1]
    assert [t["function"]["name"] for t in body["tools"]] == ["later", "unused"]
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        row = session.commit(lambda tx: tx.submission(sid)).to_tree()
        items = session.snapshot(inbox.INBOX, conversation_id=cid).value.thaw()
    finally:
        session.close()
    assert row["status"] == "queued"
    assert [i["id"] for i in items["items"]] == [sid]


@pytest.mark.usefixtures("stores")
def test_unsupported_shapes_refuse_at_admission_and_settle_when_already_queued(
    tmp_path,
):
    from pipy_harness.native.durable.records import OMITTED

    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            first = await p.submit("first")
            for draft in (
                {"kind": "two", "model": [user("a"), user("b")]},
                {"kind": "pi.user", "model": [user("a")]},
                {"kind": "edit", "edits": [{"target": 1, "action": "omit"}]},
            ):
                with pytest.raises(api.DurableProductError, match="not_supported"):
                    await queue(p, "write", draft)
            with pytest.raises(api.DurableProductError, match="invalid_request"):
                await queue(p, "steer", {"rich": True})
            keyed = await queue(p, "steer", "text", "k")
            # A saved receipt wins before the new payload is validated.
            assert await queue(p, "steer", {"rich": True}, "k") == keyed

            def legacy(tx):
                # The shapes an earlier private admission could have queued.
                cid = p._conversation_id
                ids = []
                items = tx.doc(inbox.INBOX, conversation_id=cid)["items"]
                for item in (
                    {"mode": "followUp", "content": {"rich": True}},
                    {
                        "mode": "write",
                        "entry": {"kind": "two", "model": [user("a"), user("b")]},
                    },
                ):
                    kind = "write" if item["mode"] == "write" else "input"
                    row = tx.create_submission(
                        {
                            "conversationId": cid,
                            "type": kind,
                            "status": "queued",
                            "requestId": OMITTED,
                        }
                    )
                    items.append({"id": row.id, **item})
                    ids.append(row.id)
                return ids

            rich, two = await asyncio.to_thread(p._session.commit, legacy)
            result = await p.resume()
            seen = await state(p)
        assert result.status == "terminal"
        for sid in (rich, two):
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "not_supported")
        # The text steer started the successor; nothing else was placed.
        assert seen["runs"][seen["latest"]]["inputs"] == [keyed]
        assert seen["submissions"][first.submission_id]["status"] == "done"
        assert seen["items"] == []
        assert [(k, t) for _, k, t in seen["trace"]] == [
            ("pi.user", ("first",)),
            ("pi.assistant", ("done",)),
            ("pi.user", ("text",)),
            ("pi.assistant", ("done",)),
        ]
        # The successor opener is attributed through its committed run link.
        from pipy_harness.native.durable.event_projection import _facts

        facts, _, _ = _facts(result.completed)
        assert sum(key.startswith("outcome:") for key, _, _ in facts) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("rounds", [None, {2: [3]}])
def test_history_drops_a_result_whose_call_precedes_the_range(rounds):
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentToolCall,
        AgentToolResultMessage,
    )
    from pipy_harness.native.durable.generation import _history, message_entry

    class Row:
        def __init__(self, tree):
            self.tree = tree

        @property
        def id(self):
            return self.tree["id"]

        def to_tree(self):
            return self.tree

    call = AgentToolCall("call:0", "keyed", ProductContent("{}"))
    assistant = AgentAssistantMessage(ProductContent(""), tool_calls=(call,))
    result = AgentToolResultMessage(
        "pipy-tool-r", "keyed", ProductContent("out"), "call:0"
    )
    rows = [
        {"id": 1, **message_entry(AgentUserMessage(ProductContent("first")))},
        {"id": 2, **message_entry(assistant)},
        {"id": 3, **message_entry(result)},
        {"id": 4, "kind": "cut", "head": 3, "model": [user("c")]},
    ]
    entries = tuple(Row(r) for r in rows)
    # The round index still names the result's assistant, which the head cut.
    history, anchors, cutoff, _ = _history(entries, entries[-1], rounds)
    assert anchors == ()
    assert [type(m).__name__ for m in history] == ["AgentUserMessage"]
    assert cutoff == 4


@pytest.mark.usefixtures("stores")
def test_head_must_name_a_committed_input(tmp_path):
    async def exercise():
        async with await create(tmp_path / "session.sqlite", Script()) as p:
            first = await p.submit("first")
            await p.resume()
            answer = max(e for e, k, _ in (await state(p))["trace"])
            await p.submit("second")
            for head in (answer, 10**6):
                with pytest.raises(api.DurableProductError, match="invalid_request"):
                    await queue(p, "write", {"kind": "cut", "head": head})
            fine = await queue(p, "write", {"kind": "cut", "head": first.entry_id})
            assert [i["id"] for i in (await state(p))["items"]] == [fine]

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_only_a_landing_reset_ends_the_run_and_heads_must_exist(tmp_path):
    from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentToolCall
    from pipy_harness.native.durable.records import OMITTED

    registry = tools(tmp_path)

    async def exercise():
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            first = await p.submit("first")
            with pytest.raises(api.DurableProductError, match="invalid_request"):
                await queue(p, "write", {"kind": "far", "head": 10**6, "model": []})
            call = AgentToolCall("call:x", "keyed", ProductContent("{}"))
            assistant = AgentAssistantMessage(ProductContent(""), tool_calls=(call,))
            with pytest.raises(api.DurableProductError, match="not_supported"):
                await queue(
                    p,
                    "write",
                    {"kind": "a", "model": [encode_canonical(assistant)]},
                )

            async def enqueue():
                def legacy(tx):
                    cid = p._conversation_id
                    items = tx.doc(inbox.INBOX, conversation_id=cid)["items"]
                    ids = []
                    for entry in (
                        {"kind": "r", "head": "self", "model": [user("a"), user("b")]},
                        {"kind": "far", "head": 10**6},
                    ):
                        row = tx.create_submission(
                            {
                                "conversationId": cid,
                                "type": "write",
                                "status": "queued",
                                "requestId": OMITTED,
                            }
                        )
                        items.append({"id": row.id, "mode": "write", "entry": entry})
                        ids.append(row.id)
                    return ids

                return await asyncio.to_thread(p._session.commit, legacy)

            ids, result = await run_held(p, wire, enqueue)
            seen = await state(p)
        assert result.status == "terminal" and result.inspection.outcome == "completed"
        for sid in ids:
            row = seen["submissions"][sid]
            assert (row["status"], row["reason"]) == ("unanswered", "not_supported")
        # The unplaceable reset did not end the run: its input has the answer.
        assert seen["submissions"][first.submission_id]["status"] == "done"
        assert seen["live"] is None
        assert len(wire.bodies) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


async def inject(p, *items):
    """Queue items as an earlier private admission could have, unvalidated."""
    from pipy_harness.native.durable.records import OMITTED

    def legacy(tx):
        cid = p._conversation_id
        queued = tx.doc(inbox.INBOX, conversation_id=cid)["items"]
        ids = []
        for item in items:
            kind = "write" if item["mode"] == "write" else "input"
            row = tx.create_submission(
                {
                    "conversationId": cid,
                    "type": kind,
                    "status": "queued",
                    "requestId": OMITTED,
                }
            )
            queued.append({"id": row.id, **item})
            ids.append(row.id)
        return ids

    return await asyncio.to_thread(p._session.commit, legacy)


@pytest.mark.usefixtures("stores")
def test_unusable_items_take_no_slot_and_idle_resume_runs_a_deferred_boundary(
    tmp_path,
):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("first")
            await p.resume()
            assert len(wire.bodies) == 1
            # Items left behind an ended run, as a narrowed-catalog recovery
            # resume leaves them: the next resume places them first.
            rich, valid = await inject(
                p,
                {"mode": "followUp", "content": {"rich": True}},
                {"mode": "followUp", "content": "valid"},
            )
            result = await p.resume()
            seen = await state(p)
            assert result.status == "terminal"
            assert result.task_id == seen["latest"]
            row = seen["submissions"][rich]
            assert (row["status"], row["reason"]) == ("unanswered", "not_supported")
            assert seen["runs"][seen["latest"]]["inputs"] == [valid]
            assert seen["submissions"][valid]["status"] == "done"
            assert seen["items"] == []
            assert len(wire.bodies) == 2
            # Nothing queued: a further resume writes nothing.
            before = await state(p)
            await p.resume()
            assert await state(p) == before

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_reset_ended_run_refuses_event_projection(tmp_path):
    from pipy_harness.native.durable.event_projection import _facts

    registry = tools(tmp_path)

    async def exercise():
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            await p.submit("first")

            async def enqueue():
                return await queue(p, "write", {"kind": "reset", "head": "self"})

            _, result = await run_held(p, wire, enqueue)
            seen = await state(p)
        assert seen["live"]["runFailure"]["reason"] == "reset"
        assert len(seen["runs"]) == 1 and len(wire.bodies) == 1
        with pytest.raises(ValueError, match="queued reset"):
            _facts(result.completed)

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_cli_final_text_skips_an_application_assistant_write(tmp_path):
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.automation.durable_output import final_text

    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("first")
            note = encode_canonical(AgentAssistantMessage(ProductContent("note")))

            async def enqueue():
                return await queue(p, "write", {"kind": "note", "model": [note]})

            _, result = await run_held(p, wire, enqueue)
        assert result.completed.messages[-1].application
        assert final_text(result) == "done"
        from pipy_harness.native.automation.durable_output import completed_message

        rows = [completed_message(m) for m in result.completed.messages]
        assert [r.get("application", False) for r in rows] == [
            False,
            False,
            True,
        ]

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_boundary_run_tool_hold_can_be_adjudicated(tmp_path):
    from tool_support import Keyed, reporting_infrastructure_failure

    invocations = []

    class Second(Keyed):
        def invoke(self, request, context):
            invocations.append(request)
            result = super().invoke(request, context)
            if len(invocations) == 2:
                return reporting_infrastructure_failure(
                    self.root, request, context, result
                )
            return result

    registry = tools(tmp_path, port_type=Second)

    async def exercise():
        wire = Script(tool_at={0, 2})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            first = await p.submit("first")

            async def enqueue():
                return await queue(p, "followUp", "next")

            _, result = await run_held(p, wire, enqueue)
            assert result.status == "held"
            assert result.task_id != first.generation_task_id
            held = [t for t in (await p.inspect()).tasks if t.reason is not None]
            assert len(held) == 1
            decision = await p.adjudicate_interrupted(held[0].task_id, nonce="c" * 32)
            assert decision is not None
            assert await p.adjudicate_interrupted(held[0].task_id, nonce="c" * 32) == (
                decision
            )
            # Another boundary run follows; the replay still finds the
            # historical run through its persisted run document.
            await queue(p, "followUp", "third")
            final = await p.resume()
            assert final.status == "terminal"
            assert final.task_id not in (result.task_id, first.generation_task_id)
            assert await p.adjudicate_interrupted(held[0].task_id, nonce="c" * 32) == (
                decision
            )

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_deep_application_input_data_and_idle_multi_input_projection(tmp_path):
    from pipy_harness.native.durable.event_projection import _facts

    deep: object = 1
    for _ in range(1400):
        deep = [deep]

    async def exercise():
        wire = Script()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            await p.submit("first")

            def deep_input(tx):
                return inbox.admit(
                    tx,
                    p._conversation_id,
                    "followUp",
                    "deep",
                    input_entry={"kind": "chat.deep", "data": deep},
                ).id

            async def enqueue():
                return await asyncio.to_thread(p._session.commit, deep_input)

            sid, result = await run_held(p, wire, enqueue)
            assert result.status == "terminal"
            seen = await state(p)
            assert seen["runs"][seen["latest"]]["inputs"] == [sid]
        async with await create(tmp_path / "idle.sqlite", wire) as p:
            await p.submit("first")
            await p.resume()
            p._config.queue_modes = ("one-at-a-time", "all")
            a, b = await inject(
                p,
                {"mode": "followUp", "content": "a"},
                {"mode": "followUp", "content": "b"},
            )
            result = await p.resume()
            seen = await state(p)
        assert seen["runs"][seen["latest"]]["inputs"] == [a, b]
        facts, _, _ = _facts(result.completed)
        assert sum(key.startswith("outcome:") for key, _, _ in facts) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_deferred_boundary_waits_while_any_task_is_live(tmp_path):
    from generation_support import seed

    from pipy_harness.native.durable.submissions import idle_boundary

    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("first")
            await p.resume()
            (queued,) = await inject(p, {"mode": "followUp", "content": "a"})
            # A foreign live task in another conversation keeps the store busy.
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: tx.create_task(
                    GENERATION_ADMISSION,
                    encode_canonical(seed(tmp_path)),
                    ownership={"kind": "conversation"},
                    conversation_id=tx.create_conversation({"kind": "ownerless"}).id,
                ),
            )

            def raw():
                storage = p._session._owner.storage
                cid = p._conversation_id
                saved = peek_document(storage, inbox.INBOX, cid)
                return saved["value"]["items"], tasks(storage), entries(storage, cid)

            before = await asyncio.to_thread(p._session.read_on_line, raw)
            started = await p._session.acommit(
                lambda tx: idle_boundary(
                    tx, p._conversation_id, inbox.DEFAULT_QUEUE_MODES
                )
            )
            assert started is False
            assert await asyncio.to_thread(p._session.read_on_line, raw) == before
            assert [i["id"] for i in before[0]] == [queued]

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_deferred_boundary_writes_nothing_when_the_transcript_is_unreadable(
    tmp_path,
):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("first")
            await p.resume()
            (queued,) = await inject(p, {"mode": "followUp", "content": "a"})
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: tx.append_entry(p._conversation_id, {"kind": "pi.future"}),
            )
            for _ in range(2):
                with pytest.raises(api.DurableProductError):
                    await p.resume()
            row = (await p.submission_status(queued)).to_tree()
            assert row["status"] == "queued"
            assert await withdraw(p, queued) == "aborted"
            assert len(wire.bodies) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_deferred_boundary_rechecks_the_transcript_in_its_commit(tmp_path):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("first")
            await p.resume()
            (queued,) = await inject(p, {"mode": "followUp", "content": "a"})
            original = p._commit_deferred_boundary

            async def interleaved():
                # Another commit lands after the read-side check passed.
                await asyncio.to_thread(
                    p._session.commit,
                    lambda tx: tx.append_entry(
                        p._conversation_id, {"kind": "pi.future"}
                    ),
                )
                await original()

            p._commit_deferred_boundary = interleaved
            with pytest.raises(api.DurableProductError):
                await p.resume()
            row = (await p.submission_status(queued)).to_tree()
            assert row["status"] == "queued"
            assert await withdraw(p, queued) == "aborted"
            assert len(wire.bodies) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))
