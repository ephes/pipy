"""DE22 preparation: pure after-tool transforms over a pinned receipt."""

import asyncio
import threading
from dataclasses import replace

import pytest
from generation_support import completion
from test_task_runtime import abort

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentToolCall, AgentToolResultMessage
from pipy_harness.native.agent.turn import transform_tool_result
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task


class PurePolicy:
    def transform_result(self, call, result, arguments, parent_call_id):
        return ProductContent(
            f"{arguments['decision']} {call.tool_name}: {result.content.value}"
        )


def receipt(kind):
    return AgentToolResultMessage(
        "pipy-tool-request-7",
        "read",
        ProductContent(kind),
        "wire-3",
        is_error=kind != "success",
        details={"code": kind},
    )


CALL = AgentToolCall("wire-3", "read", ProductContent("{}"))


@pytest.mark.parametrize("kind", ["success", "error", "interrupted"])
def test_replay_before_consuming_commit_uses_first_writer_memo(tmp_path, kind):
    path = str(tmp_path / "replay.sqlite")
    raw = receipt(kind)
    attempts = []
    evaluated = threading.Event()

    async def phase(task, runtime, context):
        # Contending candidates for the same key. On replay neither is the
        # original winner, so recomputing from a fresh choice is observable.
        candidates = ("late-a", "late-b") if attempts else ("a", "b")
        decisions = await asyncio.gather(
            *(runtime.memo("decision", x) for x in candidates)
        )
        assert decisions[0] == decisions[1]
        transformed = transform_tool_result(
            PurePolicy(),
            CALL,
            decode_canonical(task["input"]),
            {"decision": decisions[0]},
            None,
        )
        attempts.append(transformed)
        if len(attempts) == 1:
            evaluated.set()
            await context.signal.wait()
            return
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {
                    "status": "completed",
                    "result": encode_canonical(transformed),
                },
            }
        )

    definition = define_task(
        "fixture.transform", 1, lambda _: {"phase": "apply"}, {"apply": phase}, abort
    )
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        task_id = session.commit(
            lambda tx: tx.create_task(
                definition,
                encode_canonical(raw),
                conversation_id=cid,
                ownership={"kind": "conversation"},
            )
        )
        scheduler = TaskScheduler(session, [definition])
        scheduler.open()
        scheduler.resume()
        assert evaluated.wait(5)
    finally:
        session.close(timeout=5)

    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        row = session.commit(lambda tx: tx.task(task_id)).to_tree()
        winner = row["memos"]["decision"]
        assert winner in ("a", "b")
        assert row["state"] == {"status": "pending", "checkpoint": {"phase": "apply"}}
        done, _ = completion(session, task_id)
        scheduler = TaskScheduler(session, [definition])
        scheduler.open()
        scheduler.resume()
        assert done.wait(5)
        outcome = session.commit(lambda tx: tx.task(task_id)).to_tree()["state"][
            "outcome"
        ]
    finally:
        session.close(timeout=5)

    expected = encode_canonical(
        replace(raw, content=ProductContent(f"{winner} read: {kind}"))
    )
    assert [encode_canonical(message) for message in attempts] == [expected, expected]
    assert outcome == {"status": "completed", "result": expected}


def test_throwing_pure_hook_propagates_from_ordinary_kernel():
    class ThrowingPolicy(PurePolicy):
        def transform_result(self, call, result, arguments, parent_call_id):
            raise ValueError("fixture refused result")

    raw = receipt("interrupted")
    with pytest.raises(ValueError, match="fixture refused result"):
        transform_tool_result(ThrowingPolicy(), CALL, raw, {}, None)
    assert encode_canonical(raw) == encode_canonical(receipt("interrupted"))
