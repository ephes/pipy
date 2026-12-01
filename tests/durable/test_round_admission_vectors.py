"""DE25 test-only, single parallel round. U46 at Pi 1.5.0 (f9a26365)."""

from functools import partial

import pytest
from generation_support import seed
from test_generation_kernel_equivalence import _kernel_admissions
from test_task_runtime import abort

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentToolCall
from pipy_harness.native.durable.documents import Doc, define_doc
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tasks import define_task


# Fixture definitions only. The product still stores generation v1 / tool v2.
def task(kind, version, phase):
    return define_task(kind, version, lambda _: {"phase": phase}, {phase: abort}, abort)


TOOL = task("pi.tool", 3, "call")
GENERATION = task("pi.generation", 2, "tools")
ROUND: Doc[dict] = define_doc(
    "fixture.admission", 1, "task", dict, checkpoint_when=lambda *_: False
)


def admit_round(tx, parent, names, offered, limit, spent):
    draft = tx.doc(ROUND, task_id=parent)
    if "slots" in draft:
        return draft.snapshot().thaw()
    slots = []
    for index, name in enumerate(names):
        call_id = f"call-{index}"
        slot = {"callId": call_id, "name": name}
        if spent == limit:
            slot.update(
                status="done", decision="budget_exhausted", result="budget_exhausted"
            )
        else:
            spent += 1
            unoffered = {} if name in offered else {"unoffered": True}
            task_id = tx.create_task(
                TOOL,
                {"kind": "model", "callId": call_id, **unoffered},
                ownership={"kind": "task", "taskId": parent},
            )
            slot.update(taskId=task_id, status="pending", **unoffered)
            slot["decision"] = "unauthorized" if unoffered else "execute"
        slots.append(slot)
    draft.update(slots=slots, offered=list(offered), limit=limit, spent=spent)
    return draft.snapshot().thaw()


def finish(tx, parent, index, resolve):
    slot = tx.doc(ROUND, task_id=parent)["slots"][index]
    row = tx.task(slot["taskId"]).to_tree()
    assert row["input"]["callId"] == slot["callId"]
    if row["input"].get("unoffered"):
        result = "tool_unavailable"
    else:
        result = resolve(slot["name"], slot["callId"])
    tx.set_task(
        {
            **row,
            "state": {
                "status": "terminal",
                "outcome": {"status": "completed", "result": result},
            },
        }
    )
    slot.update(status="done", result=result)


@pytest.mark.parametrize(
    ("spent", "names", "decisions"),
    [
        (3, ("read", "ghost"), ("budget_exhausted", "budget_exhausted")),
        (2, ("read", "read"), ("execute", "budget_exhausted")),
        (2, ("ghost", "read"), ("unauthorized", "budget_exhausted")),
        (0, ("read", "ghost", "read"), ("execute", "unauthorized", "execute")),
    ],
)
def test_atomic_admission_reopen_and_reverse_settlement(
    tmp_path, spent, names, decisions
):
    limit = 3
    offered = ("read",)
    calls = [
        AgentToolCall(f"wire-{i}", name, ProductContent("{}"))
        for i, name in enumerate(("read",) * spent + names)
    ]
    ordinary = _kernel_admissions(seed(tmp_path, offered), calls, limit)
    assert tuple(a.transition.action.value for _, a in ordinary[spent:]) == decisions

    path = str(tmp_path / "round.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        parent = session.commit(
            lambda tx: tx.create_task(
                GENERATION, {}, conversation_id=cid, ownership={"kind": "conversation"}
            )
        )
        admit = partial(
            admit_round,
            parent=parent,
            names=names,
            offered=offered,
            limit=limit,
            spent=spent,
        )

        def rollback(tx):
            admit(tx)
            raise RuntimeError("cut before admission commit")

        with pytest.raises(RuntimeError, match="cut before admission commit"):
            session.commit(rollback)
        assert (
            session.commit(lambda tx: tx.doc(ROUND, task_id=parent).snapshot().thaw())
            == {}
        )
        assert (
            len(session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 10)).items) == 1
        )
        admitted = session.commit(admit)
    finally:
        session.close(timeout=5)

    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert session.commit(admit) == admitted
        assert admitted["spent"] == min(limit, spent + len(names))
        assert (admitted["offered"], admitted["limit"]) == (list(offered), limit)
        slots = admitted["slots"]
        assert [s["decision"] for s in slots] == list(decisions)
        tasks = [s["taskId"] for s in slots if "taskId" in s]
        rows = [
            r.to_tree()
            for r in session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 10)).items
        ]
        assert [r["id"] for r in rows if r["kind"] == "pi.tool"] == tasks
        resolved = []

        def resolve(name, call_id):
            resolved.append(call_id)
            assert name == "read", "unoffered tool reached registry"
            return call_id

        for i, (slot, decision) in reversed(
            list(enumerate(zip(slots, decisions, strict=True)))
        ):
            assert slot["callId"] == f"call-{i}"
            if decision == "budget_exhausted":
                assert "taskId" not in slot and slot["status"] == "done"
                continue
            assert slot["status"] == "pending"
            row = session.commit(lambda tx: tx.task(slot["taskId"])).to_tree()
            assert (row["kind"], row["version"], row["state"]["status"]) == (
                "pi.tool",
                3,
                "pending",
            )
            assert (slot.get("unoffered"), row["input"].get("unoffered")) == (
                (True, True) if decision == "unauthorized" else (None, None)
            )
            session.commit(lambda tx: finish(tx, parent, i, resolve))
        final = session.commit(admit)
        assert final["spent"] == admitted["spent"]
        assert resolved == [
            s["callId"] for s in reversed(slots) if s["decision"] == "execute"
        ]
        results = {
            "unauthorized": "tool_unavailable",
            "budget_exhausted": "budget_exhausted",
        }
        assert [(s["callId"], s["status"], s["result"]) for s in final["slots"]] == [
            (f"call-{i}", "done", results.get(d, f"call-{i}"))
            for i, d in enumerate(decisions)
        ]
        for slot in final["slots"]:
            if "taskId" in slot:
                row = session.commit(lambda tx: tx.task(slot["taskId"])).to_tree()
                assert row["state"]["outcome"]["result"] == slot["result"]
    finally:
        session.close(timeout=5)
