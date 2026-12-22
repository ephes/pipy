"""DE45b: preregistered submission SIGKILL cuts on SQLite and portable JSONL.

The DE45a worksheet (``parity-inventory-v1.json`` ``preregistration``) fixes the
process protocol for the ``before-admission``, ``queued-admission`` and
``run-admission`` cuts and adds ``jsonl`` to DE45b's kill backends. Each case
here follows it:

* A paused writer child signals the exact cut from inside the storage call and
  blocks until the parent's SIGKILL; no cut is reached by timing.
* The faux provider appends one line per external call to a counter file
  outside the store, so external calls are counted apart from persisted rows.
* A fresh writer process performs the first recovery (the resend and the run),
  and a fresh reader process performs the second reopen. Both report the same
  projection: identities, sequences, settled outcomes, usage, display keys and
  counts. The reader also resends the request key and must write nothing.

``run-admission`` is covered here at its ``commit before client ack`` point.
Its ``committed intent``, ``external effect`` and ``saved receipt`` points are
task effects. Only the external effect is killed exactly, after the effect and
before its receipt, by ``test_task_runtime_sqlite.py`` (DE40d) on SQLite and
JSONL; that cell is partial. The kills after the intent commit and after the
saved receipt are open: the DE45b receipt names related task and session kills
for them and leaves them to DE45c. Memory
keeps its state in the process, so it takes no part in a SIGKILL recovery; the
in-process Memory and SQLite cuts of the same admissions are
``test_initial_submission_identity.py``, ``test_submission_admission.py`` and
``test_host_commit.py``.

The negative controls at the end prove that the projection comparison sees
each mutation the DE45 audit names for these cuts: a lost field, a repeated
effect, a write after the cut that should not exist and a stale head.
"""

from __future__ import annotations

import copy
import json
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from generation_support import Wire
from sqlite_child_support import Child
from task_migration_support import ObservedStorage
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness import durable_product_store
from pipy_harness.native.durable import inbox
from pipy_harness.native.durable.inspection_read import entries, peek_document, tasks
from pipy_harness.native.durable.jsonl import open_jsonl_storage
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import SubmissionQuery

BACKENDS = ("sqlite", "jsonl")
# cut id -> (preregistered cut family, product operation, storage point)
CUTS = {
    "before-admission": ("before-admission", "submit", "before"),
    "queued-steer": ("queued-admission", "steer", "after"),
    "queued-follow-up": ("queued-admission", "follow_up", "after"),
    # The same cut; the first recovery aborts the run instead of running it.
    "queued-withdraw": ("queued-admission", "follow_up", "after"),
    "commit-before-ack": ("run-admission", "submit", "after"),
}
# Within one store the first recovery and the second reopen must agree on
# every stored field and on the completed view. Across SQLite and JSONL,
# provider attempt identities and wall-clock times are opaque and may
# differ, so ``semantic`` compares ids, sequences, kinds, user text,
# submissions, the inbox, task states, usage, display keys, runs and counts.
MODES = {"steer": "steer", "follow_up": "followUp"}


class CountingWire(Wire):
    """The fixture provider, counting each external call in a file."""

    def __init__(self, effects: Path) -> None:
        super().__init__()
        self.effects = effects

    def post_json(self, url: str, **kwargs: Any) -> Any:
        with self.effects.open("a") as stream:
            stream.write("call\n")
        return super().post_json(url, **kwargs)


def say(event: str, **fields: Any) -> None:
    """One JSON event line for the parent (as ``sqlite_child_support``'s)."""
    sys.stdout.write(json.dumps({"event": event, "pid": os.getpid(), **fields}) + "\n")
    sys.stdout.flush()


def effect_count(effects: Path) -> int:
    return len(effects.read_text().splitlines()) if effects.exists() else 0


def use_backend(backend: str) -> dict[str, ObservedStorage]:
    """Route the product's store factory to ``backend``; keep each handle."""
    handles: dict[str, ObservedStorage] = {}
    assert backend in BACKENDS

    def open_store(path: str, *, mode: str, **kwargs: Any) -> ObservedStorage:
        # The product passes SQLite's durability; JSONL takes no such option.
        inner = (
            open_jsonl_storage(path, mode=mode)
            if backend == "jsonl"
            else open_sqlite_storage(path, mode=mode, **kwargs)
        )
        handles[path] = ObservedStorage(inner)
        return handles[path]

    setattr(durable_product_store, "open_sqlite_storage", open_store)  # noqa: B010 - the store seam
    return handles


def _strings(model: Any) -> list[str]:
    """The text of the codec's string nodes, in node order."""
    found = []
    for tree in model if isinstance(model, list) else [model]:
        for node in tree.get("nodes", []) if isinstance(tree, dict) else []:
            if node.get("tag") == "string":
                found.append(bytes.fromhex(node["value"]).decode())
    return found


def user_texts(projection: dict[str, Any]) -> list[str]:
    return [
        text
        for entry in projection["entries"]
        if entry["row"]["kind"] == "pi.user"
        for text in _strings(entry["row"].get("model"))
    ]


def semantic(projection: dict[str, Any]) -> dict[str, Any]:
    """The backend-independent part of a projection."""
    completed = projection["completed"]
    return {
        "conversation": projection["conversation"],
        "entries": [
            [e["id"], e["seq"], e["row"]["kind"]] for e in projection["entries"]
        ],
        "user_texts": user_texts(projection),
        "submissions": projection["submissions"],
        "inbox": projection["inbox"],
        "tasks": [
            [t["id"], t["kind"], t["state"]["status"]] for t in projection["tasks"]
        ],
        # Settlements are keyed by opaque provider attempt identities.
        "usage": None
        if completed["usage"] is None
        else {
            **completed["usage"],
            "settlements": sorted(completed["usage"]["settlements"].values()),
        },
        "displays": completed["displays"],
        "runs": completed["runs"],
        "outcomes": completed["outcomes"],
        "messages": completed["messages"],
        "pending_inputs": completed["pending_inputs"],
        "counts": projection["counts"],
    }


def _plain(value: Any) -> Any:
    """JSON values of stored trees and owned JSON (via ``thaw``)."""
    return json.loads(
        json.dumps(value, default=lambda v: v.thaw() if hasattr(v, "thaw") else list(v))
    )


async def _ignore(_snapshot: Any) -> None:
    return None


async def completed_view(product: Any) -> dict[str, Any]:
    """The product's completed view: usage, display keys, runs and outcomes."""
    watch = await product.observe_completed()
    try:
        watch.start(_ignore)
        snapshot = await watch.drain()
    finally:
        watch.stop()
    return {
        "usage": _plain(snapshot.usage),
        "displays": [
            [d.entry_id, d.commit_seq, d.kind, _plain(d.data)]
            for d in snapshot.displays
        ],
        "runs": [
            [r.task_id, r.run_id, r.input_entry_id, list(r.additional_input_entries)]
            for r in snapshot.runs
        ],
        "outcomes": [[o.task_id, o.kind, _plain(o.outcome)] for o in snapshot.outcomes],
        "messages": len(snapshot.messages),
        "pending_inputs": snapshot.pending_input_count,
    }


async def project(product: Any) -> dict[str, Any]:
    """Identities, sequences, outcomes, usage, display keys and counts."""

    def read() -> dict[str, Any]:
        storage = product._session._owner.storage
        conversation = product._header()["conversation"]
        rows = entries(storage, conversation)
        submissions = storage.scan_submissions(
            SubmissionQuery({"conversationId": conversation}), 128
        ).items
        task_rows = tasks(storage)
        saved = peek_document(storage, inbox.INBOX, conversation)
        return {
            "conversation": conversation,
            "entries": [
                {
                    "id": i,
                    "seq": storage.entry(i).commit_seq,
                    "row": json.loads(json.dumps(r.to_tree())),
                }
                for i, r in sorted(rows.items())
            ],
            "submissions": [_plain(s.to_tree()) for s in submissions],
            "inbox": [] if saved is None else _plain(saved["value"]["items"]),
            "tasks": [_plain(t) for t in task_rows],
            "counts": {
                "entries": len(rows),
                "submissions": len(submissions),
                "tasks": len(task_rows),
            },
        }

    projection = await product._read(read)
    projection["completed"] = await completed_view(product)
    return projection


async def _operate(product: Any, operation: str, text: str, key: str) -> Any:
    if operation == "submit":
        return await product.submit(text, request_id=key)
    return await getattr(product, operation)(text, request_id=key)


def _receipt(admission: Any) -> list[Any]:
    return [
        admission.conversation_id,
        admission.entry_id,
        admission.generation_task_id,
        admission.submission_id,
    ]


async def cut_child(backend: str, path: Path, cut: str, effects: Path) -> None:
    """Writer killed at the cut: it reports the cut and blocks inside storage."""
    _, operation, point = CUTS[cut]
    handles = use_backend(backend)
    product = await api.create_durable_product_session(
        path,
        workspace=path.parent,
        profile=profile(path.parent, CountingWire(effects)),
        tools={},
    )
    storage = handles[str(path)]

    async def note(tx: Any) -> int:
        # A display-only entry, so the completed view carries a display key.
        return await tx.append_entry("app.note", {"cut": cut})

    await product.commit(note)  # type: ignore[arg-type]
    if operation != "submit":
        # The first input makes the conversation busy until its run ends.
        await product.submit("first", request_id="run")

    def stop(writes: Any) -> None:
        say(
            "cut",
            cut=cut,
            point=point,
            writes=sorted({w.to_tree()["type"] for w in writes}),
            effects=effect_count(effects),
        )
        threading.Event().wait(30)
        raise AssertionError("the parent did not kill at the cut")

    storage.cut_writes(point, stop)
    await _operate(
        product, operation, "queued" if operation != "submit" else "first", "key"
    )
    raise AssertionError("the cut was not reached")


async def recover_child(backend: str, path: Path, cut: str, effects: Path) -> None:
    """First recovery in a fresh writer: resend the request, then run to the end."""
    _, operation, _ = CUTS[cut]
    handles = use_backend(backend)
    effects_at_open = effect_count(effects)
    async with await api.open_durable_product_session(
        path,
        workspace=path.parent,
        profile=profile(path.parent, CountingWire(effects)),
        tools={},
    ) as product:
        storage = handles[str(path)]
        opened = await project(product)
        resend = await _operate(product, operation, "resent", "key")
        resend_commits = len(storage.commits)
        again = await _operate(product, operation, "again", "key")
        if cut == "queued-withdraw":
            await product.abort()
        await product.resume()
        commits_before_settled = len(storage.commits)
        settled = await _operate(product, operation, "settled", "key")
        assert len(storage.commits) == commits_before_settled
        say(
            "recovered",
            effects_at_open=effects_at_open,
            opened=opened,
            resend=_receipt(resend),
            again=_receipt(again),
            settled=_receipt(settled),
            resend_commits=resend_commits,
            status=(await product.submission_status(resend.submission_id)).to_tree(),
            projection=await project(product),
            effects=effect_count(effects),
        )


async def read_child(backend: str, path: Path, cut: str, effects: Path) -> None:
    """Second reopen in a fresh reader: the same projection, no write at all."""
    _, operation, _ = CUTS[cut]
    handles = use_backend(backend)
    async with await api.open_durable_product_session(
        path, workspace=path.parent, tools={}
    ) as product:
        storage = handles[str(path)]
        resend = await _operate(product, operation, "late", "key")
        say(
            "read",
            projection=await project(product),
            resend=_receipt(resend),
            commits=len(storage.commits),
            effects=effect_count(effects),
        )


CHILD = """
import asyncio
from pathlib import Path
import test_de45b_submission_cuts as cuts
role, backend, path, cut, effects = sys.argv[1:6]
asyncio.run(asyncio.wait_for(
    getattr(cuts, role + "_child")(backend, Path(path), cut, Path(effects)), 30
))
"""


def _run(role: str, backend: str, path: Path, cut: str, effects: Path, home: Path):
    with Child(CHILD, role, backend, str(path), cut, str(effects), home=home) as child:
        if role == "cut":
            event = child.expect("cut")
            child.kill_group()
            assert child.wait() == -signal.SIGKILL
            return event
        event = child.expect({"recover": "recovered", "read": "read"}[role])
        assert child.wait() == 0, child.evidence()
        return event


def _scenario(tmp_path: Path, backend: str, cut: str) -> dict[str, Any]:
    root = tmp_path / backend
    root.mkdir()
    root = root.resolve()  # the product keys its store by the resolved path
    path = root / "session.store"
    effects = root / "effects.txt"
    return {
        "cut": _run("cut", backend, path, cut, effects, root),
        "recovered": _run("recover", backend, path, cut, effects, root),
        "read": _run("read", backend, path, cut, effects, root),
    }


def compare_recoveries(first: dict[str, Any], second: dict[str, Any]) -> list[str]:
    """Differences between the first recovery and the second reopen."""
    problems = []
    if first["projection"] != second["projection"]:
        problems.append("projection")
    if first["settled"] != second["resend"]:
        problems.append("request receipt")
    if first["effects"] != second["effects"]:
        problems.append("external calls")
    if second["commits"] != 0:
        problems.append("write on second reopen")
    return problems


@pytest.fixture(scope="module")
def observed(tmp_path_factory):
    """Each cut on each kill backend once, in its own fresh processes."""
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def get(backend: str, cut: str) -> dict[str, Any]:
        if (backend, cut) not in found:
            found[backend, cut] = _scenario(
                tmp_path_factory.mktemp(f"{backend}-{cut}"), backend, cut
            )
        return found[backend, cut]

    return get


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("cut", list(CUTS))
def test_cut_recovery_and_second_reopen_agree(observed, backend, cut):
    found = observed(backend, cut)
    event, first, second = found["cut"], found["recovered"], found["read"]
    family, operation, point = CUTS[cut]
    assert event["point"] == point and event["effects"] == 0
    assert "submission" in event["writes"]
    assert compare_recoveries(first, second) == []
    projection = first["projection"]
    opened = first["opened"]
    assert first["effects_at_open"] == 0
    assert first["resend"] == first["again"]
    assert first["settled"][3] == first["resend"][3]
    statuses = [
        [s["requestId"], s["status"], s.get("reason")]
        for s in projection["submissions"]
    ]
    kinds = {e["id"]: e["row"]["kind"] for e in projection["entries"]}
    rows = {s["id"]: s for s in projection["submissions"]}
    # The fixture's display entry is in the completed view on every reopen.
    assert [d[2:] for d in projection["completed"]["displays"]] == [
        ["app.note", {"cut": cut}]
    ]
    assert opened["completed"]["displays"] == projection["completed"]["displays"]
    if family == "before-admission":
        # Zero accepted input, run, submission and effects (only the display
        # entry); the resend is the first admission and commits it.
        assert opened["counts"] == {"entries": 1, "submissions": 0, "tasks": 0}
        assert opened["inbox"] == [] and opened["completed"]["runs"] == []
        assert first["resend_commits"] == 1
        assert user_texts(projection) == ["resent"]
        assert statuses == [["key", "done", None]]
        assert first["effects"] == 1
    elif family == "run-admission":
        # The admission commit is stored; the resend returns exactly its
        # entry, run and submission without a commit.
        assert opened["counts"] == {"entries": 2, "submissions": 1, "tasks": 1}
        (user,) = [e["id"] for e in opened["entries"] if e["row"]["kind"] == "pi.user"]
        (task,) = opened["tasks"]
        (row,) = opened["submissions"]
        assert first["resend"] == [opened["conversation"], user, task["id"], row["id"]]
        assert first["resend_commits"] == 0
        assert user_texts(projection) == ["first"]
        assert statuses == [["key", "done", None]]
        assert first["effects"] == 1
    else:
        # The queued submission, its key and its inbox mode survive; the
        # resend returns it without a commit.
        (queued,) = [s for s in opened["submissions"] if s.get("status") == "queued"]
        assert queued["requestId"] == "key"
        assert [[i["id"], i["mode"]] for i in opened["inbox"]] == [
            [queued["id"], MODES[operation]]
        ]
        assert opened["completed"]["pending_inputs"] == 1
        assert first["resend"] == [queued["conversationId"], None, None, queued["id"]]
        assert first["resend_commits"] == 0
        assert projection["inbox"] == []
        if cut == "queued-withdraw":
            # The abort withdraws it exactly once; no provider call is made.
            assert statuses == [
                ["run", "unanswered", "aborted"],
                ["key", "unanswered", "aborted"],
            ]
            assert user_texts(projection) == ["first"]
            assert first["effects"] == 0
            return
        # Recovery places it exactly once, in a run of its own, and answers it.
        assert statuses == [["run", "done", None], ["key", "done", None]]
        assert user_texts(projection) == ["first", "queued"]
        assert first["effects"] == 2
        (placed,) = [
            e["id"]
            for e in projection["entries"]
            if e["row"]["kind"] == "pi.user"
            and _strings(e["row"].get("model")) == ["queued"]
        ]
        assert rows[first["settled"][3]]["entry"] == placed
    # Every answered submission is answered by the result of the run its
    # receipt names: that run took its entry as input and completed with
    # exactly that assistant entry, the fixture provider's reply.
    runs = {r[0]: r for r in projection["completed"]["runs"]}
    outcomes = {o[0]: o[2] for o in projection["completed"]["outcomes"]}
    texts = {e["id"]: _strings(e["row"].get("model")) for e in projection["entries"]}
    for row in projection["submissions"]:
        run = runs[row["runId"]]
        assert row["entry"] in [run[2], *run[3]]
        assert outcomes[row["runId"]] == {
            "status": "completed",
            "result": {"entryId": row["answer"]},
        }
        assert kinds[row["answer"]] == "pi.assistant"
        assert texts[row["answer"]][0] == "done"
    assert projection["completed"]["messages"] == 2 * len(projection["submissions"])
    assert projection["completed"]["pending_inputs"] == 0
    settled = rows[first["settled"][3]]
    assert first["settled"][1:3] == [settled["entry"], settled["runId"]]
    assert second["effects"] == first["effects"]


@pytest.mark.parametrize("cut", list(CUTS))
def test_sqlite_and_jsonl_recover_the_same_state(observed, cut):
    sqlite, jsonl = (observed(backend, cut)["read"] for backend in BACKENDS)
    assert semantic(sqlite["projection"]) == semantic(jsonl["projection"])
    assert sqlite["resend"] == jsonl["resend"]
    assert (
        sqlite["projection"]["entries"][-1]["seq"]
        == jsonl["projection"]["entries"][-1]["seq"]
    )
    assert sqlite["effects"] == jsonl["effects"]


def _mutants(read: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lost, repeated, late, stale = (copy.deepcopy(read) for _ in range(4))
    del lost["projection"]["submissions"][0]["requestId"]
    repeated["effects"] += 1
    late["projection"]["entries"].append(
        copy.deepcopy(late["projection"]["entries"][-1])
    )
    late["projection"]["counts"]["entries"] += 1
    late["commits"] = 1
    stale["projection"]["entries"] = stale["projection"]["entries"][:-1]
    return {
        "lost-field": lost,
        "repeated-effect": repeated,
        "late-write": late,
        "stale-head": stale,
    }


@pytest.mark.parametrize("backend", BACKENDS)
def test_negative_controls_are_seen_by_the_comparison(observed, backend):
    found = observed(backend, "queued-steer")
    first, second = found["recovered"], found["read"]
    assert compare_recoveries(first, second) == []
    for name, mutant in _mutants(second).items():
        assert compare_recoveries(first, mutant), name
