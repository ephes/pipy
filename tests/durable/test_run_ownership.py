"""DE19c: an operator retry keeps its run across later runs.

Admit A, fail it, admit B and answer it, then authorize A's retry. The retry
generation is linked to A's run in the commit of its audit; its request is
derived from A's run up to A's committed placement boundary plus the retry
chain's own entries, so B never enters it. A's receipt stays as A's failure
settled it; the retry's outcome is recorded as an attempt on A's run.

Pi durable v1.5.0 (f9a26365) has no operator retry. Its run invariant
(``live.ts#endRun``, ``generation.ts#startRun/handOver``) is what the native
edge keeps: a run's inputs settle exactly once, by the task that controls the
run when it ends; ``handOver`` moves that control to a successor generation
while the run is still active; a run started later owns its own inputs.
"""

import asyncio
import copy
import json

import pytest
from generation_support import JsonResponse
from test_inbox_boundaries import Script, queue, reopened_twice, run_held, state, user
from test_initial_submission_identity import stores  # noqa: F401
from test_product_session import profile, tools
from test_submission_settlement import ERROR, Failing, settled

from pipy_harness import durable_product_api as api
from pipy_harness.native.automation.durable_output import final_text
from pipy_harness.native.durable.completed_values import RunLink
from pipy_harness.native.durable.event_projection import CommittedEventProjection
from pipy_harness.native.durable.inspection_read import peek_document, tasks
from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.submissions import RETRY_RUN
from pipy_harness.sdk import DurableProductError, DurableRunSelection

NONCE = "a" * 32
OTHER = "b" * 32


class Scripted(Failing):
    """Failing, plus a transport error on ``raise_at`` and answer ``texts``."""

    def __init__(self, raise_at=(), texts=None, **kwargs):
        kwargs.setdefault("fail_at", ())
        super().__init__(**kwargs)
        self.raise_at = set(raise_at)
        self.answers = dict(texts or {})

    def post_json(self, url, **kwargs):
        if len(self.bodies) in self.raise_at:
            self.bodies.append(kwargs["body"])
            raise RuntimeError("transport failed")
        response = super().post_json(url, **kwargs)
        text = self.answers.get(len(self.bodies) - 1)
        if text is None or response.status_code != 200:
            return response
        body = copy.deepcopy(dict(response.body))
        body["choices"][0]["message"]["content"] = text
        return JsonResponse(200, body)


async def links(p):
    """Every retry generation's persisted run link, by generation."""

    def read():
        storage = p._session._owner.storage
        cid = p._conversation_id
        found = {}
        for row in tasks(storage, cid):
            saved = peek_document(storage, RETRY_RUN, cid, key=str(row["id"]))
            if saved is not None:
                found[row["id"]] = saved["value"]
        return found

    return await p._read(read)


async def open_with(path, wire, registry):
    return await api.open_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, wire), tools=registry
    )


async def fail_a_answer_b(p):
    a = await p.submit("first")
    failed = await p.resume()
    assert (failed.task_id, failed.inspection.outcome) == (
        a.generation_task_id,
        "failed",
    )
    b = await p.submit("second")
    done = await p.resume()
    assert (done.task_id, done.inspection.outcome) == (
        b.generation_task_id,
        "completed",
    )
    return a, b


def answer_of(seen):
    """The newest assistant entry."""
    return max(eid for eid, kind, _ in seen["trace"] if kind == "pi.assistant")


@pytest.mark.parametrize("with_tools", [False, True], ids=["plain", "tools"])
def test_retry_after_next_input_keeps_receipt_and_cuts_history(
    tmp_path,
    stores,  # noqa: F811
    with_tools,
):
    async def exercise():
        # 0: A fails; 1: B answers; 2: A's retry (a tool round with tools);
        # 3: the retry's next round.
        wire = Failing(fail_at=(0,), tool_at={2} if with_tools else ())
        registry = tools(tmp_path) if with_tools else {}
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools=registry
        ) as p:
            # A session with tools admits B after A's failure (the DE18b
            # gate is lifted: the retry's history stops at A's boundary).
            a, b = await fail_a_answer_b(p)
            before = await state(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            assert retry == await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            with pytest.raises(DurableProductError, match="successor_exists"):
                await p.authorize_retry(a.generation_task_id, nonce=OTHER)
            linked = await links(p)
            # resume() without a selection keeps the latest run's result;
            # the retry needs its explicit selection.
            with pytest.raises(DurableProductError, match="selection_required"):
                await p.resume()
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            assert result.task_id == retry.new_task_id
            assert result.inspection.outcome == "completed"
            seen = await state(p)
        gen_a, gen_b = a.generation_task_id, b.generation_task_id
        assert linked == {
            retry.new_task_id: {
                "runId": gen_a,
                "source": gen_a,
                # A's committed placement boundary: its failed answer.
                "boundary": max(
                    eid for eid, kind, _ in before["trace"] if eid < b.entry_id
                ),
                "chain": [retry.new_task_id],
            }
        }
        # B is absent from every request of A's retry.
        assert wire.texts(1) == [("user", "first"), ("user", "second")]
        assert wire.texts(2) == [("user", "first")]
        if with_tools:
            assert [role for role, _ in wire.texts(3)] == ["user", "assistant", "tool"]
            assert wire.texts(3)[0] == ("user", "first")
            assert len(wire.bodies) == 4
        else:
            assert len(wire.bodies) == 3
        # A keeps the receipt its failure settled; the retry's answer is an
        # attempt on A's run. B keeps its own run and result.
        assert settled(seen["submissions"][a.submission_id], "model_error", ERROR)
        assert (
            seen["submissions"][b.submission_id]
            == (before["submissions"][b.submission_id])
        )
        assert seen["runs"][gen_b] == before["runs"][gen_b]
        answer = answer_of(seen)
        assert seen["runs"][gen_a] == {
            **before["runs"][gen_a],
            "attempts": [
                {"taskId": retry.new_task_id, "status": "done", "answer": answer}
            ],
        }
        assert seen["live"] == before["live"]
        assert seen["latest"] == gen_b
        assert await reopened_twice(path, registry) == seen
        # A same-nonce replay after reopen finds the winner without a write.
        async with await open_with(path, Script(), registry) as p:
            assert await p.authorize_retry(gen_a, nonce=NONCE) == retry
            # The next input starts its own run after the retry.
            c = await p.submit("third")
            assert c.generation_task_id > retry.new_task_id
            assert (await p.resume()).task_id == c.generation_task_id

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_failed_retry_is_an_attempt_and_the_chain_keeps_the_run(tmp_path, stores):  # noqa: F811
    async def exercise():
        # 0: A fails; 1: B answers; 2: A's first retry fails; 3: second answers.
        wire = Failing(fail_at=(0, 2))
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a, b = await fail_a_answer_b(p)
            before = await state(p)
            first = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            failed = await p.resume(DurableRunSelection(first.new_task_id, NONCE))
            assert failed.inspection.outcome == "failed"
            # A failed attempt on an ended run leaves runFailure as it was.
            assert (await state(p))["live"] == before["live"]
            second = await p.authorize_retry(first.new_task_id, nonce=OTHER)
            done = await p.resume(DurableRunSelection(second.new_task_id, OTHER))
            assert done.inspection.outcome == "completed"
            seen = await state(p)
            linked = await links(p)
        gen_a = a.generation_task_id
        assert wire.texts(2) == wire.texts(3) == [("user", "first")]
        assert linked[second.new_task_id]["chain"] == [
            first.new_task_id,
            second.new_task_id,
        ]
        assert linked[second.new_task_id]["source"] == first.new_task_id
        assert linked[second.new_task_id]["runId"] == gen_a
        assert (
            linked[second.new_task_id]["boundary"]
            == linked[first.new_task_id]["boundary"]
        )
        assert seen["runs"][gen_a]["attempts"] == [
            {
                "taskId": first.new_task_id,
                "status": "unanswered",
                "reason": "model_error",
                "detail": ERROR,
            },
            {
                "taskId": second.new_task_id,
                "status": "done",
                "answer": answer_of(seen),
            },
        ]
        assert settled(seen["submissions"][a.submission_id], "model_error", ERROR)
        assert seen["submissions"][b.submission_id]["status"] == "done"
        assert seen["live"] == before["live"]
        assert await reopened_twice(path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


def _retry_commit(writes):
    """The authorization commit: it creates the run link document."""
    return any(
        write.to_tree()["type"] == "document.create"
        and "pipy.run.retry" in repr(write.to_tree())
        for write in writes
    )


@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_either_side_of_the_retry_commit(tmp_path, stores, cut):  # noqa: F811
    async def exercise():
        wire = Failing(fail_at=(0,))
        path = tmp_path / "session.sqlite"
        p = await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        )
        fired = []
        try:
            a, b = await fail_a_answer_b(p)

            def stop(writes):
                if not fired and _retry_commit(writes):
                    fired.append(True)
                    raise RuntimeError("cut retry")

            stores[str(path)].cut_writes(cut, stop)
            with pytest.raises(ResolutionError, match="unavailable"):
                await p.authorize_retry(a.generation_task_id, nonce=NONCE)
        finally:
            try:
                await p.close()
            except Exception:  # noqa: BLE001 - the cut fails the Session
                pass
        assert fired
        seen = await reopened_twice(path, {})
        generations = sorted(seen["tasks"])
        if cut == "before":
            assert generations == [a.generation_task_id, b.generation_task_id]
        else:
            assert len(generations) == 3
        replay = Script()
        async with await open_with(path, replay, {}) as p:
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            assert retry == await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            if cut == "after":
                assert retry.new_task_id == generations[-1]
            assert list(await links(p)) == [retry.new_task_id]
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            assert result.inspection.outcome == "completed"
            seen = await state(p)
        assert sorted(seen["tasks"]) == [
            a.generation_task_id,
            b.generation_task_id,
            retry.new_task_id,
        ]
        assert replay.texts(0) == [("user", "first")]
        assert len(replay.bodies) == 1
        assert settled(seen["submissions"][a.submission_id], "model_error", ERROR)
        assert [
            x["taskId"] for x in seen["runs"][a.generation_task_id]["attempts"]
        ] == [retry.new_task_id]

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_the_retry_commit(tmp_path, cut):
    import signal
    import sqlite3
    import subprocess
    import sys
    from contextlib import closing
    from pathlib import Path

    path = tmp_path / "session.sqlite"
    program = """
import asyncio, json, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_run_ownership import fail_a_answer_b
from test_submission_settlement import Failing
from test_initial_submission_identity import create
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    path = Path(sys.argv[2])
    product = await create(path, Failing(fail_at=(0,)))
    a, b = await fail_a_answer_b(product)
    (path.parent / "ids.json").write_text(json.dumps(
        [a.submission_id, a.generation_task_id, b.submission_id, b.generation_task_id]
    ))
    def stop(db):
        # Only the authorization commit stores a run link (kinds are JSON).
        found = db.execute(
            f"SELECT count(*) FROM {TABLES['documents']} WHERE kind = ?",
            (json.dumps("pipy.run.retry"),),
        ).fetchone()
        if found[0] == 0:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
    await product.authorize_retry(a.generation_task_id, nonce="a" * 32)
asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    sid_a, gen_a, sid_b, gen_b = json.loads((tmp_path / "ids.json").read_text())

    async def exercise():
        seen = await reopened_twice(path, {})
        assert len(seen["tasks"]) == (2 if cut == "before" else 3)
        replay = Script()
        async with await open_with(path, replay, {}) as p:
            retry = await p.authorize_retry(gen_a, nonce=NONCE)
            assert retry == await p.authorize_retry(gen_a, nonce=NONCE)
            assert list(await links(p)) == [retry.new_task_id]
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            assert result.inspection.outcome == "completed"
            seen = await state(p)
        assert sorted(seen["tasks"]) == [gen_a, gen_b, retry.new_task_id]
        assert replay.texts(0) == [("user", "first")]
        assert settled(seen["submissions"][sid_a], "model_error", ERROR)
        assert seen["submissions"][sid_b]["status"] == "done"
        assert seen["latest"] == gen_b

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("mode", ["moved", "removed", "unaudited"])
def test_conflicting_run_link_refuses(tmp_path, stores, mode):  # noqa: F811
    async def exercise():
        wire = Failing(fail_at=(0,))
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a, b = await fail_a_answer_b(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)

            def tamper(tx):
                cid = p._conversation_id
                key = str(retry.new_task_id)
                if mode == "removed":
                    # A missing link must not fall back to the whole history.
                    tx.retire_doc(RETRY_RUN, conversation_id=cid, key=key)
                    return
                link = tx.doc(RETRY_RUN, conversation_id=cid, key=key, seed=None)
                if mode == "moved":
                    link["runId"] = b.generation_task_id
                    return
                # A link without an audit edge: B would answer from A's run.
                gen_b = b.generation_task_id
                tx.doc(
                    RETRY_RUN, conversation_id=cid, key=str(gen_b), seed=None
                ).update({**link.snapshot().thaw(), "source": gen_b, "chain": [gen_b]})

            await asyncio.to_thread(p._session.commit, tamper)
            with pytest.raises(DurableProductError, match="incompatible"):
                await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            with pytest.raises(DurableProductError, match="incompatible"):
                await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            with pytest.raises(DurableProductError, match="incompatible"):
                await p.submit("third")
        # Open and inspection stay available; use still refuses (S6).
        async with await open_with(path, Script(), {}) as p:
            assert (await p.inspect(a.generation_task_id)) is not None
            with pytest.raises(DurableProductError, match="incompatible"):
                await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            with pytest.raises(DurableProductError, match="incompatible"):
                await p.submit("third")
        assert len(wire.bodies) == 2

    asyncio.run(asyncio.wait_for(exercise(), 30))


class Sink:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


def test_retry_after_a_fault_without_answer_projects_each_run(tmp_path, stores):  # noqa: F811
    """A faults before committing an assistant, so A's and B's inputs are
    adjacent; the run links still tell them apart."""
    from pipy_harness.native.agent.events import AgentRunSettled
    from pipy_harness.native.agent.results import AgentRunOutcome

    async def exercise():
        wire = Scripted(raise_at={0})
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a = await p.submit("first")
            assert (await p.resume()).inspection.outcome == "faulted"
            b = await p.submit("second")
            assert (await p.resume()).task_id == b.generation_task_id
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            assert result.inspection.outcome == "completed"
        assert wire.texts(2) == [("user", "first")]
        sink = Sink()
        CommittedEventProjection(result.completed.conversation_id, sink).apply(
            result.completed
        )
        ends = [e.result for e in sink.events if type(e) is AgentRunSettled]
        assert [r.outcome for r in ends] == [
            AgentRunOutcome.FAILED,
            AgentRunOutcome.SUCCEEDED,
            AgentRunOutcome.SUCCEEDED,
        ]
        assert [[m.content.value for m in r.messages] for r in ends[1:]] == [
            ["second", "done"],
            ["first", "done"],
        ]

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_retry_keeps_a_write_placed_after_tools(tmp_path, stores):  # noqa: F811
    """A write placed at A's postTools boundary is part of A's run even when
    A faults before appending another entry."""

    async def exercise():
        registry = tools(tmp_path)
        # 0: A's tool round (held while the write queues); 1: A's next
        # request faults; 2: B answers; 3: A's retry.
        wire = Scripted(raise_at={1}, tool_at={0})
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools=registry
        ) as p:
            a = await p.submit("first")
            write = {"kind": "note", "model": [user("w1")]}
            _, failed = await run_held(p, wire, lambda: queue(p, "write", write))
            assert failed.inspection.outcome == "faulted"
            b = await p.submit("second")
            assert (await p.resume()).task_id == b.generation_task_id
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            assert result.inspection.outcome == "completed"
        assert ("user", "w1") in wire.texts(1)
        assert wire.texts(3) == wire.texts(1)
        assert ("user", "second") not in wire.texts(3)

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_selected_retry_reports_its_own_answer(tmp_path, stores):  # noqa: F811
    async def exercise():
        texts = {1: "b answer", 2: "a retry", 3: "c answer"}
        wire = Scripted(fail_at=(0,), texts=texts)
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a, _ = await fail_a_answer_b(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            selected = DurableRunSelection(retry.new_task_id, NONCE)
            assert final_text(await p.resume(selected)) == "a retry"
            await p.submit("third")
            assert final_text(await p.resume()) == "c answer"
            # The later run answered after the retry; the retry keeps its own.
            assert final_text(await p.resume(selected)) == "a retry"

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_retry_projection_is_attributed_to_its_run(tmp_path, stores):  # noqa: F811
    from pipy_harness.native.agent.events import AgentRunSettled, AgentRunStarted
    from pipy_harness.native.agent.results import AgentRunOutcome

    async def exercise():
        wire = Failing(fail_at=(0,))
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a, b = await fail_a_answer_b(p)
            middle = (await p.resume()).completed
            sink = Sink()
            projection = CommittedEventProjection(p._conversation_id, sink)
            projection.apply(middle)
            watch = await p.observe_completed()
            observed = []

            async def listen(snapshot):
                observed.append(snapshot.runs)

            watch.start(listen)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            # The authorization commit updates an open watch's run list.
            link = RunLink(retry.new_task_id, a.generation_task_id, a.entry_id)
            for _ in range(250):
                if any(link in runs for runs in observed):
                    break
                await asyncio.sleep(0.02)
            assert any(link in runs for runs in observed)
            watch.stop()
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            later = Sink()
            projected = CommittedEventProjection(
                p._conversation_id, later, delivered=projection.delivered
            )
            projected.apply(result.completed)
            whole = Sink()
            CommittedEventProjection(p._conversation_id, whole).apply(result.completed)
        # Each fact once: the earlier projection plus the later one equal one
        # projection of the final snapshot.
        assert sink.events + later.events == whole.events
        settled_runs = [e.result for e in whole.events if type(e) is AgentRunSettled]
        assert [r.outcome for r in settled_runs] == [
            AgentRunOutcome.FAILED,
            AgentRunOutcome.SUCCEEDED,
            AgentRunOutcome.SUCCEEDED,
        ]
        texts = [[m.content.value for m in r.messages] for r in settled_runs]
        # B's run holds only B; the retry's run is A's input and its answer.
        assert texts[1] == ["second", "done"]
        assert texts[2] == ["first", "done"]
        assert settled_runs[2].usage == settled_runs[1].usage
        assert sum(type(e) is AgentRunStarted for e in later.events) == 1
        assert (
            RunLink(retry.new_task_id, a.generation_task_id, a.entry_id)
            in result.completed.runs
        )
        assert (
            RunLink(b.generation_task_id, b.generation_task_id, b.entry_id)
            in result.completed.runs
        )

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_open_settles_a_stranded_run_beside_an_earlier_runs_retry(tmp_path, stores):  # noqa: F811
    """A retry of an earlier run does not keep opening from ending the latest
    run that its generation left stranded (a terminal generation, an active
    run with placed inputs)."""
    from pipy_harness.native.durable.records import TaskId
    from pipy_harness.native.durable.scheduler import _state

    async def exercise():
        wire = Failing(fail_at=(0,))
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            a = await p.submit("first")
            await p.resume()
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            b = await p.submit("second")

            def strand(tx):
                # B's generation ends without its run ending, as an abort
                # handler cut off at the limit leaves it.
                row = p._session._owner.storage.task(TaskId(b.generation_task_id))
                tx.set_task(
                    _state(
                        row.to_tree(),
                        {"status": "terminal", "outcome": {"status": "aborted"}},
                    )
                )

            await asyncio.to_thread(p._session.commit, strand)
            assert (await state(p))["runs"][b.generation_task_id]["active"] is True
        seen = await reopened_twice(path, {})
        row = seen["submissions"][b.submission_id]
        assert (row["status"], row["reason"]) == ("unanswered", "aborted")
        assert seen["runs"][b.generation_task_id]["active"] is False
        assert seen["live"]["runFailure"]["taskId"] == b.generation_task_id
        assert settled(seen["submissions"][a.submission_id], "model_error", ERROR)

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_retry_after_an_in_commit_admission_and_a_continue(tmp_path, stores):  # noqa: F811
    """DE19c on DE18d: B admitted in the caller's commit of a tool session and
    an idle continue after it stay out of A's retry, which answers for A."""

    async def exercise():
        # 0: A fails; 1: B answers; 2: A's retry answers.
        wire = Failing(fail_at=(0,))
        registry = tools(tmp_path)
        path = tmp_path / "session.sqlite"
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools=registry
        ) as p:
            a = await p.submit("first")
            assert (await p.resume()).inspection.outcome == "failed"
            b = await p._session.acommit(lambda tx: p._submit_in_commit(tx, "second"))
            assert b.entry_id is not None
            assert (await p.resume()).task_id == b.generation_task_id
            idle = await p.submit_continue()
            await p.resume()
            assert len(wire.bodies) == 2
            before = await state(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            result = await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            assert result.inspection.outcome == "completed"
            seen = await state(p)
        assert wire.texts(2) == [("user", "first")]
        assert len(wire.bodies) == 3
        assert settled(seen["submissions"][idle.submission_id], "nothing_to_answer")
        assert seen["submissions"][b.submission_id]["status"] == "done"
        assert settled(seen["submissions"][a.submission_id], "model_error", ERROR)
        gen_a = a.generation_task_id
        assert seen["runs"][gen_a] == {
            **before["runs"][gen_a],
            "attempts": [
                {
                    "taskId": retry.new_task_id,
                    "status": "done",
                    "answer": answer_of(seen),
                }
            ],
        }
        assert await reopened_twice(path, registry) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))
