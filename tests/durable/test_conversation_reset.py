"""DE30a: the public conversation reset (Pi v1.5.0 ``Conversation.reset``).

Pi: harness.ts#reset writes ``{kind: "pi.reset", head: "self"}`` with the
handoff as its user message through ``admitSubmission``;
harness-inbox.test.ts ("resets an idle conversation at once, with or without
handoff text", "ends the run at a queued reset after tools and runs earlier
follow-ups in the new context", "places a queued reset after the answer at
the final boundary", "makes a head write stale behind a reset placed earlier
in the same boundary") and harness-input-entries.test.ts ("queues a
data-only write behind a queued reset, so it lands after the reset and stays
visible"). Memory and SQLite through the ``stores`` fixture (each reopen a
fresh Session and owner); SQLite SIGKILL cuts in a child process.
"""

import asyncio
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from test_inbox_boundaries import Script, queue, run_held, state, user
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile, tools

from pipy_harness import durable_product_api as api
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentSystemMessage,
    AgentUserMessage,
)
from pipy_harness.native.durable import conversation_reset
from pipy_harness.native.durable.context import read_session_context
from pipy_harness.native.durable.product_values import DurableProductError


async def reset(p, handoff=None, key=None):
    return await asyncio.to_thread(
        conversation_reset.reset,
        p._session,
        p._conversation_id,
        handoff,
        request_id=key,
    )


async def view(p, at=None):
    return await asyncio.to_thread(
        read_session_context, p._session, p._conversation_id, at
    )


def texts(context):
    """The context's non-system messages as (role, text)."""
    roles = {AgentUserMessage: "user", AgentAssistantMessage: "assistant"}
    return [
        (roles[type(m)], m.content.value)
        for m in context.messages
        if type(m) is not AgentSystemMessage
    ]


def kinds(seen):
    return [(k, t) for _, k, t in seen["trace"]]


@pytest.mark.usefixtures("stores")
def test_idle_reset_appends_at_once_with_or_without_handoff(tmp_path):
    path = tmp_path / "session.sqlite"

    async def exercise():
        async with await create(path, Wire()) as p:
            first = await p.submit("first")
            await p.resume()
            before = await view(p)
            assert texts(before) == [("user", "first"), ("assistant", "done")]
            answer = before.entries[-1].id

            plain = await reset(p)
            row = plain.to_tree()
            assert row["status"] == "done" and row["type"] == "write"
            context = await view(p)
            assert context.head is not None
            head = context.head.to_tree()
            assert head["kind"] == "pi.reset" and "model" not in head
            assert head["head"] == context.head.id == row["entry"]
            assert texts(context) == []

            handed = (await reset(p, "carry on")).to_tree()
            context = await view(p)
            assert context.head.id == context.head.to_tree()["head"] == handed["entry"]
            assert texts(context) == [("user", "carry on")]
            # The cut history stays readable at its entries.
            assert texts(await view(p, answer)) == texts(before)
            seen = await state(p)
        assert kinds(seen) == [
            ("pi.user", ("first",)),
            ("pi.assistant", ("done",)),
            ("pi.reset", ()),
            ("pi.reset", ("carry on",)),
        ]
        assert seen["submissions"][first.submission_id]["status"] == "done"
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            assert texts(await view(p)) == [("user", "carry on")]
            assert texts(await view(p, answer)) == texts(before)
            assert await state(p) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_queued_reset_after_tools_runs_earlier_follow_ups_in_the_new_context(
    tmp_path,
):
    registry = tools(tmp_path)

    async def exercise():
        wire = Script(tool_at={0})
        async with await api.create_durable_product_session(
            tmp_path / "s.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as p:
            first = await p.submit("a")

            async def enqueue():
                follow = await queue(p, "followUp", "f")
                queued = await reset(p)
                assert queued.to_tree()["status"] == "queued"
                return follow, queued.id

            (follow, reset_id), _ = await run_held(p, wire, enqueue)
            seen = await state(p)
            context = await view(p)
        row = seen["submissions"][first.submission_id]
        assert (row["status"], row["reason"]) == ("unanswered", "reset")
        assert [k for k, _ in kinds(seen)] == [
            "pi.user",
            "pi.assistant",
            "pi.tool-result",
            "pi.reset",
            "pi.user",
            "pi.assistant",
        ]
        assert seen["trace"][4][2] == ("f",)
        entry = seen["submissions"][reset_id]["entry"]
        assert seen["trace"][3][0] == entry
        assert context.head.id == context.head.to_tree()["head"] == entry
        # The follow-up's request starts at the reset.
        assert wire.texts(1) == [("user", "f")]
        assert len(wire.bodies) == 2
        assert seen["submissions"][follow]["status"] == "done"
        assert seen["live"]["runFailure"]["reason"] == "reset"

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("handoff", [None, "handoff"])
@pytest.mark.usefixtures("stores")
def test_queued_reset_lands_after_the_answer_at_the_final_boundary(tmp_path, handoff):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            first = await p.submit("a")

            async def enqueue():
                return (await reset(p, handoff)).id

            sid, result = await run_held(p, wire, enqueue)
            seen = await state(p)
            context = await view(p)
        assert seen["submissions"][first.submission_id]["status"] == "done"
        assert seen["submissions"][sid]["status"] == "done"
        expected = () if handoff is None else (handoff,)
        assert kinds(seen) == [
            ("pi.user", ("a",)),
            ("pi.assistant", ("done",)),
            ("pi.reset", expected),
        ]
        assert texts(context) == [("user", t) for t in expected]
        # The run's completed projection reads; a plain reset projects nothing.
        assert [m.entry_id for m in result.completed.messages][:2] == [
            seen["trace"][0][0],
            seen["trace"][1][0],
        ]
        assert len(wire.bodies) == 1

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_head_write_is_stale_behind_a_reset_placed_earlier_in_the_boundary(
    tmp_path,
):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("a")

            async def enqueue():
                target = min((await state(p))["trace"])[0]
                await reset(p)
                return await queue(p, "write", {"kind": "summary", "head": target})

            summary, _ = await run_held(p, wire, enqueue)
            seen = await state(p)
        row = seen["submissions"][summary]
        assert (row["status"], row["reason"]) == ("unanswered", "stale")
        assert seen["items"] == []

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_display_only_write_queues_behind_a_queued_reset_and_lands_after_it(
    tmp_path,
):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("a")

            async def enqueue():
                queued = await reset(p, "fresh")
                note = await queue(p, "write", {"kind": "note", "data": {"v": 1}})
                rows = (await state(p))["submissions"]
                assert rows[note]["status"] == "queued"
                return queued.id, note

            (sid, note), _ = await run_held(p, wire, enqueue)
            seen = await state(p)
            context = await view(p)
        assert [k for k, _ in kinds(seen)] == [
            "pi.user",
            "pi.assistant",
            "pi.reset",
            "note",
        ]
        assert seen["submissions"][note]["entry"] == seen["trace"][3][0]
        assert seen["submissions"][sid]["entry"] == seen["trace"][2][0]
        assert [e.to_tree()["kind"] for e in context.entries] == ["pi.reset", "note"]
        assert texts(context) == [("user", "fresh")]

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_a_repeated_request_id_returns_the_known_reset(tmp_path):
    async def exercise():
        wire = Script()
        async with await create(tmp_path / "session.sqlite", wire) as p:
            await p.submit("a")
            await p.resume()
            idle = await reset(p, "x", key="idle")
            assert (await reset(p, "x", key="idle")).id == idle.id
            await p.submit("b")

            async def enqueue():
                queued = await reset(p, key="busy")
                again = await reset(p, key="busy")
                assert again.id == queued.id
                assert [i["id"] for i in (await state(p))["items"]] == [queued.id]
                return queued.id

            await run_held(p, wire, enqueue)
            seen = await state(p)
        assert [k for k, _ in kinds(seen)].count("pi.reset") == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_refusals_store_nothing(tmp_path):
    from pipy_harness.native.durable import inbox

    async def exercise():
        async with await create(tmp_path / "session.sqlite", Wire()) as p:
            await p.submit("a")
            await p.resume()
            before = await state(p)
            with pytest.raises(TypeError):
                await reset(p, 7)
            with pytest.raises(TypeError):
                await reset(p, b"bytes")
            with pytest.raises(DurableProductError):
                await reset(p, key=5)
            answer = encode_assistant("x")
            for entry in (
                {"kind": "pi.reset", "head": "self", "data": {}},
                {"kind": "pi.reset", "head": "self", "edits": []},
                {"kind": "pi.reset", "head": before["trace"][0][0]},
                {"kind": "pi.reset"},
                {"kind": "pi.reset", "head": "self", "model": [answer]},
                {"kind": "pi.reset", "head": "self", "model": []},
                {"kind": "pi.reset", "head": "self", "model": [user("a"), user("b")]},
                {"kind": "pi.user", "model": [user("u")]},
                {"kind": "pi.compaction", "head": "self"},
            ):
                with pytest.raises(DurableProductError) as caught:
                    await queue(p, "write", entry)
                assert caught.value.code == "not_supported", entry
            assert await state(p) == before
            assert inbox.supported_write({"kind": "pi.reset", "head": "self"})

    asyncio.run(asyncio.wait_for(exercise(), 30))


def encode_assistant(text):
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.durable.canonical_codec import encode_canonical

    return encode_canonical(AgentAssistantMessage(ProductContent(text)))


# ─── SIGKILL cuts (SQLite, child process) ─────────────────────────────────

_IDLE_CHILD = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_initial_submission_identity import create
from pipy_harness.native.durable import conversation_reset, sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    product = await create(Path(sys.argv[2]), Wire())
    await product.submit("first")
    await product.resume()
    def stop(db):
        row = db.execute(
            f"SELECT id FROM {TABLES['submissions']} WHERE request_id = ?", ('"r"',)
        ).fetchone()
        if row is None:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
    await asyncio.to_thread(
        conversation_reset.reset, product._session, product._conversation_id,
        "h", request_id="r",
    )
asyncio.run(run())
"""

_BOUNDARY_CHILD = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_inbox_boundaries import Script, queue, run_held
from test_initial_submission_identity import create
from pipy_harness.native.durable import conversation_reset, sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    wire = Script()
    product = await create(Path(sys.argv[2]), wire)
    await product.submit("first")
    async def enqueue():
        follow = await queue(product, "followUp", "f1")
        target = (await asyncio.to_thread(
            conversation_reset.reset, product._session,
            product._conversation_id, "h",
        )).id
        def stop(db):
            row = db.execute(
                f"SELECT status FROM {TABLES['submissions']} WHERE id = ?", (target,)
            ).fetchone()
            if row is None or row[0] != "done":
                return
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")
        setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
        return follow
    await run_held(product, wire, enqueue)
asyncio.run(run())
"""


def _kill(program, path, cut):
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


async def _twice(path, tmp_path):
    previous = None
    for _ in range(2):
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            seen = await state(p)
            if previous is not None:
                assert seen == previous
            previous = seen
    return seen


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_an_idle_reset_admission(tmp_path, cut):
    path = tmp_path / "session.sqlite"
    _kill(_IDLE_CHILD, path, cut)

    async def exercise():
        seen = await _twice(path, tmp_path)
        resets = [e for e, k, _ in seen["trace"] if k == "pi.reset"]
        assert len(resets) == (0 if cut == "before" else 1)
        wire = Wire()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            row = (await reset(p, "h", key="r")).to_tree()
            assert row["status"] == "done"
            seen = await state(p)
            assert texts(await view(p)) == [("user", "h")]
        assert kinds(seen) == [
            ("pi.user", ("first",)),
            ("pi.assistant", ("done",)),
            ("pi.reset", ("h",)),
        ]
        if cut == "after":
            assert row["entry"] == resets[0]
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_the_boundary_placing_a_reset(tmp_path, cut):
    path = tmp_path / "session.sqlite"
    _kill(_BOUNDARY_CHILD, path, cut)

    async def exercise():
        seen = await _twice(path, tmp_path)
        first, follow, sid = sorted(seen["submissions"])
        if cut == "before":
            assert seen["submissions"][sid]["status"] == "queued"
            assert [i["id"] for i in seen["items"]] == [follow, sid]
        else:
            assert seen["submissions"][sid]["status"] == "done"
            assert seen["submissions"][follow]["status"] == "placed"
            assert seen["items"] == []
        wire = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            await p.resume()
            seen = await state(p)
        assert kinds(seen) == [
            ("pi.user", ("first",)),
            ("pi.assistant", ("done",)),
            ("pi.reset", ("h",)),
            ("pi.user", ("f1",)),
            ("pi.assistant", ("done",)),
        ]
        # The follow-up's request, sent once, opens with the handoff.
        assert len(wire.bodies) == 1
        assert wire.texts(0) == [("user", "h"), ("user", "f1")]
        assert seen["submissions"][first]["status"] == "done"
        assert seen["submissions"][follow]["status"] == "done"

    asyncio.run(asyncio.wait_for(exercise(), 60))
