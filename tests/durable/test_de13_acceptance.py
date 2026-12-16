"""DE13h parent acceptance: old public stores, the current SDK/CLI and resume.

Each repair path takes an actual held store to exactly one correlated result
that the next provider request carries once; the class nothing can prove stays
held. The historical stores come from the pinned DE12 and B producers
(``c2_historical_join_support``). SQLite decisions run through the CLI in a
separate process and Memory decisions through the SDK, over a copy of the
store's current records. Independent ledgers count every prepare, invocation,
application and provider request.
"""

import asyncio
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from adjudication_sdk_support import cli, disk_logical
from c2_historical_join_support import (
    graph,
    historical,
    historical_sources,
    keyed_counts,
    minimal_env,
)
from historical_evidence_support import classify_sqlite, mirror
from task_migration_support import ObservedStorage
from test_historical_evidence_matrix import SequentialPort
from test_product_session import profile, tools
from test_public_witness import original
from test_verification_witness import export
from test_verification_witness_legacy import RECORD_REJECTION
from test_verify_blocked import calls_in
from tool_support import CountedWire, Keyed, counts
from verify_blocked_support import NONCE, install_backend, tool_messages

from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.inspection_read import entries
from pipy_harness.native.durable.tool_execution import (
    RECEIPT_DOC,
    ToolRegistration,
    _Tool,
)
from pipy_harness.sdk import (
    DurableProductError,
    create_durable_product_session,
    open_durable_product_session,
)

INTERRUPTED = "interrupted"
NOT_APPLIED = "The operation was not applied."
APPLIED = "An effect was recorded. The original tool result is unavailable."
UNCERTAIN = "<harness>\nTool execution interrupted; result is uncertain.\n</harness>"


@pytest.fixture(scope="module")
def pinned_sources(tmp_path_factory):
    return historical_sources(tmp_path_factory.mktemp("de13h-pinned-sources"))


@pytest.fixture
def sources(monkeypatch, pinned_sources):
    monkeypatch.setenv("PIPY_C2_HISTORICAL_SOURCE_ROOT", str(pinned_sources))
    return pinned_sources


def ledgers(root):
    """The independent prepare/invoke/application/provider ledgers, by name."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return {
            "prepares": sorted(db.execute("SELECT name FROM prepares")),
            "calls": sorted(db.execute("SELECT name, key FROM calls")),
            "applications": sorted(db.execute("SELECT key FROM applications")),
            "providers": db.execute("SELECT count(*) FROM providers").fetchone()[0],
        }


def snapshot(handles, root):
    """Every record, revision and counter of the store (Memory: its state)."""
    path = root / "product.sqlite"
    if handles["backend"] == "memory":
        return handles[str(path)].inner._state
    return disk_logical(path)


def copy_to_memory(handles, root):
    """Retain the historical store's current records as the Memory store."""
    path = root / "product.sqlite"
    handles[str(path)] = ObservedStorage(mirror(path, graph(root)))


async def results(product, cid, task_id):
    """The stored ``pi.tool-result`` entries ending ``task_id``."""
    rows = await product._read(
        lambda: [
            record.to_tree()
            for record in entries(product._session._owner.storage, cid).values()
        ]
    )
    return [
        e
        for e in rows
        if e["kind"] == "pi.tool-result" and e.get("byTaskId") == task_id
    ]


async def sibling_runs_beside(product, root, first):
    """The held call's healthy sibling ``later`` runs once beside it (the
    calls of a parallel round run together, DE25e): the first resume holds,
    adds that one call and asks no provider."""
    result = await product.resume()
    assert result.status == "held", result.inspection
    ran = ledgers(root)
    assert ran["providers"] == first["providers"]
    assert [n for (n,) in ran["prepares"]] == sorted(
        [n for (n,) in first["prepares"]] + ["later"]
    )
    assert [n for n, _ in ran["calls"]] == sorted(
        [n for n, _ in first["calls"]] + ["later"]
    )
    assert len(ran["applications"]) == len(first["applications"]) + 1
    return ran


async def stays_held(product, handles, root, times=2, refusal=None):
    """Ordinary resume holds (or its preflight refuses) and writes nothing."""
    prior = ledgers(root)
    found = [snapshot(handles, root)]
    for _ in range(times):
        if refusal is None:
            result = await product.resume()
            assert result.status == "held", result.inspection
        else:
            with pytest.raises(DurableProductError) as refused:
                await product.resume()
            assert refused.value.code == refusal
        found.append(snapshot(handles, root))
    assert all(state == found[0] for state in found)
    assert ledgers(root) == prior
    return found[0]


async def settled_once(product, handles, root):
    """Resume completes; resuming again and after reopen adds nothing."""
    result = await product.resume()
    assert result.status == "terminal" and result.inspection.outcome == "completed"
    state, prior = snapshot(handles, root), ledgers(root)
    again = await product.resume()
    assert again.status == "terminal" and again.inspection.outcome == "completed"
    assert snapshot(handles, root) == state and ledgers(root) == prior
    return result, state, prior


def replies(messages):
    """Each call's reply content in this request, by the call's position."""
    calls_in(messages)
    assistant = [m for m in messages if m["role"] == "assistant"][-1]
    ids = [call["id"] for call in assistant["tool_calls"]]
    return {
        "call:%d" % ids.index(m["tool_call_id"]): m["content"]
        for m in messages
        if m["role"] == "tool"
    }


def decide(root, label, task_id, action, extra=()):
    """The SQLite decision through the CLI, as a separate process."""
    code, out, err, _ = cli(
        root, label, task_id, NONCE, kind="same", action=action, extra=extra
    )
    assert code == 0, (out, err)
    return json.loads(out)


@pytest.mark.parametrize("backend", ["sqlite", "memory"])
@pytest.mark.parametrize("cut", ["intent-after", "effect"])
@pytest.mark.parametrize("role", ["DE12", "B"])
def test_historical_cut_continues_once_after_the_interrupted_decision(
    tmp_path, monkeypatch, sources, role, cut, backend
):
    root, path = tmp_path, tmp_path / "product.sqlite"
    before = historical(root, role, cut)
    child = before["child"]
    task_id, key = child["id"], child["state"]["checkpoint"]["intent"]["key"]
    applied = int(cut == "effect")
    handles = install_backend(monkeypatch, backend)
    if backend == "memory":
        copy_to_memory(handles, root)
    assert keyed_counts(root, key) == {"calls": applied, "applications": applied}
    first = ledgers(root)

    async def scenario():
        options = dict(
            workspace=root, profile=profile(root, CountedWire(root)), tools=tools(root)
        )
        async with await open_durable_product_session(path, **options) as product:
            ran = await sibling_runs_beside(product, root, first)
            await stays_held(product, handles, root)
            if backend == "memory":
                ack = (
                    await product.adjudicate_interrupted(task_id, nonce=NONCE)
                ).to_tree()
        if backend == "sqlite":
            ack = decide(root, "decide", task_id, "adjudicate-interrupted")
            assert ack.pop("operation") == "adjudicate-interrupted"
            assert (
                ack.pop("format") == "pipy-durable-output" and ack.pop("version") == 1
            )
        assert ack == {"task_id": task_id, "decision": INTERRUPTED}
        assert ledgers(root) == ran
        async with await open_durable_product_session(path, **options) as product:
            result, state, prior = await settled_once(product, handles, root)
            (entry,) = await results(product, child["conversationId"], task_id)
            value = entry["data"]["nativeToolReceipt"]
            assert value["nativeToolOutput"]["ending"] == "interrupted"
            assert value["call"]["callId"] == child["input"]["callId"] == "call:0"
            assert len(entry["model"]) == 1
            # One original key, zero or one original application; the healthy
            # sibling ``later`` runs once and the next provider request answers
            # both calls of the closed round exactly once.
            assert keyed_counts(root, key) == {
                "calls": applied,
                "applications": applied,
            }
            assert prior["providers"] == first["providers"] + 1
            assert [n for (n,) in prior["prepares"]] == sorted(
                [n for (n,) in first["prepares"]] + ["later"]
            )
            assert [n for n, _ in prior["calls"]] == sorted(
                [n for n, _ in first["calls"]] + ["later"]
            )
            assert len(prior["applications"]) == len(first["applications"]) + 1
            assert calls_in(tool_messages(root)[-1]) == ["call:0", "call:1"]
            assert replies(tool_messages(root)[-1]) == {
                "call:0": UNCERTAIN,
                "call:1": "actual fixture output",
            }
            replay = await product.adjudicate_interrupted(task_id, nonce=NONCE)
            assert replay.to_tree() == {"task_id": task_id, "decision": INTERRUPTED}
            assert snapshot(handles, root) == state
            public = json.dumps(
                [encode_canonical(m.decode()) for m in result.completed.messages]
            ) + json.dumps(tool_messages(root))
            for marker in (key, str(root), NONCE):
                assert marker not in public
        async with await open_durable_product_session(path, **options) as product:
            assert (await product.resume()).inspection.outcome == "completed"
            assert snapshot(handles, root) == state and ledgers(root) == prior

    asyncio.run(asyncio.wait_for(scenario(), 40))


def variant(root, change):
    """The saved tools with ``later`` missing or revised, or a new ``extra``."""
    registry = tools(root)
    if change == "missing":
        del registry["later"]
    elif change == "revised":
        later = registry["later"]
        registry["later"] = ToolRegistration(later.port, later.implementation, "2")
    elif change == "added":
        registry["extra"] = ToolRegistration(Keyed(root, "extra"), "fixture.extra", "1")
    return registry


@pytest.mark.parametrize("backend", ["sqlite", "memory"])
@pytest.mark.parametrize("change", ["missing", "revised", "added"])
def test_changed_tool_never_runs_and_no_new_tool_enters_the_offer(
    tmp_path, monkeypatch, sources, change, backend
):
    root, path = tmp_path, tmp_path / "product.sqlite"
    before = historical(root, "DE12", "intent-after")
    task_id = before["child"]["id"]
    handles = install_backend(monkeypatch, backend)
    if backend == "memory":
        copy_to_memory(handles, root)
    first = ledgers(root)

    async def scenario():
        saved = dict(
            workspace=root, profile=profile(root, CountedWire(root)), tools=tools(root)
        )
        async with await open_durable_product_session(path, **saved) as product:
            ack = await product.adjudicate_interrupted(task_id, nonce=NONCE)
            assert ack.decision == INTERRUPTED
        state = snapshot(handles, root)
        changed = {**saved, "tools": variant(root, change)}
        for _ in range(2):
            async with await open_durable_product_session(path, **changed) as product:
                with pytest.raises(DurableProductError) as refused:
                    await product.resume()
                assert refused.value.code == "incompatible"
            assert snapshot(handles, root) == state and ledgers(root) == first
        async with await open_durable_product_session(path, **saved) as product:
            result = await product.resume()
            assert result.inspection.outcome == "completed"
        after = ledgers(root)
        assert after["providers"] == first["providers"] + 1
        assert [n for (n,) in after["prepares"]] == ["keyed", "later"]
        assert [n for n, _ in after["calls"]] == ["later"]
        assert offers(root) == [["keyed", "later"]] * 2

    asyncio.run(asyncio.wait_for(scenario(), 40))


def offers(root):
    """The tool names each provider request offered, in order."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    return [[t["function"]["name"] for t in body.get("tools", ())] for body in bodies]


@pytest.mark.parametrize("backend", ["sqlite", "memory"])
@pytest.mark.parametrize("source", ["journal", "effect"])
def test_verified_witness_continues_once_end_to_end(
    tmp_path, monkeypatch, source, backend
):
    root = tmp_path
    handles = install_backend(monkeypatch, backend)
    decision = "applied" if source == "effect" else "not_applied"
    error = APPLIED if source == "effect" else NOT_APPLIED

    async def scenario():
        path, options, record, witness = await original(root, monkeypatch, source)
        task, cid = record["attempt"]["task"], record["attempt"]["conversation"]
        first = ledgers(root)
        assert [n for n, _ in first["calls"]] == ["keyed"] * (source == "effect")
        if backend == "sqlite":
            found = await asyncio.to_thread(
                classify_sqlite, path, root, task, options["tools"]
            )
            detail = "keyed" if source == "effect" else "keyless"
            assert found == {"action": "witness", "detail": detail}
        async with await open_durable_product_session(path, **options) as product:
            await stays_held(product, handles, root)
            if backend == "memory":
                ack = (
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
                ).to_tree()
        if backend == "sqlite":
            ack = decide(
                root,
                "verify",
                task,
                "verify-blocked",
                ("--witness", str(witness)),
            )
            assert ack.pop("operation") == "verify-blocked"
            assert (
                ack.pop("format") == "pipy-durable-output" and ack.pop("version") == 1
            )
        assert ack == {"task_id": task, "decision": decision}
        assert ledgers(root) == first
        # A tool added since the original run cannot enter the saved offer.
        added = {**options, "tools": variant(root, "added")}
        async with await open_durable_product_session(path, **added) as product:
            result, state, prior = await settled_once(product, handles, root)
            (entry,) = await results(product, cid, task)
            assert entry["data"]["nativeVerifiedFailure"]["decision"] == decision
            assert len(entry["model"]) == 1
            assert prior == {**first, "providers": first["providers"] + 1}
            assert offers(root)[-1] == offers(root)[0] == ["keyed", "later"]
            (reply,) = replies(tool_messages(root)[-1]).values()
            assert reply == error
            replay = await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert replay.to_tree() == {"task_id": task, "decision": decision}
            assert snapshot(handles, root) == state
            public = json.dumps(
                [encode_canonical(m.decode()) for m in result.completed.messages]
            ) + json.dumps(tool_messages(root))
            markers = [
                str(root),
                NONCE,
                record["id"],
                json.loads(witness.read_text())["digest"],
            ]
            if record["attempt"]["key"] is not None:
                markers.append(record["attempt"]["key"])
            for marker in markers:
                assert marker not in public
        async with await open_durable_product_session(path, **options) as product:
            assert (await product.resume()).inspection.outcome == "completed"
            assert snapshot(handles, root) == state and ledgers(root) == prior

    asyncio.run(asyncio.wait_for(scenario(), 40))


def keyless_original(root, sources):
    """Actual B sequential pre-intent hold; its journal records the rejection."""
    actor = Path(__file__).with_name("c2_historical_actor.py").read_text()
    source = sources / "B" / "source"
    subprocess.run(
        [sys.executable, "-I", "-c", RECORD_REJECTION + actor]
        + [str(root), "B", "produce", "preintent"],
        env={**minimal_env(root), "HIST_SOURCE": str(source)},
        cwd=source,
        check=True,
        timeout=30,
        stdout=subprocess.DEVNULL,
    )
    record = json.loads((root / "original-journal.json").read_text())
    return record, export(root / "witness.json", record)


async def healthy(root):
    """An unrelated healthy product run with its own ledgers completes."""
    root.mkdir()
    options = dict(
        workspace=root, profile=profile(root, CountedWire(root)), tools=tools(root)
    )
    async with await create_durable_product_session(
        root / "product.sqlite", **options
    ) as product:
        await product.submit("input")
        assert (await product.resume()).inspection.outcome == "completed"
    assert counts(root) == dict(calls=2, applications=2, prepares=2, providers=2)


@pytest.mark.parametrize("backend", ["sqlite", "memory"])
@pytest.mark.parametrize(
    "case", ["keyless-old-catalog", "opaque-receipt", "contradiction"]
)
def test_unprovable_and_contradictory_holds_stay_held(
    tmp_path, monkeypatch, sources, case, backend
):
    root, path = tmp_path / "held", tmp_path / "held" / "product.sqlite"
    root.mkdir()
    registry = tools(root)
    witness = refusal = None
    if case == "keyless-old-catalog":
        record, witness = keyless_original(root, sources)
        task = record["attempt"]["task"]
        registry = tools(root, port_type=SequentialPort)
        # The saved catalog marks the sequential tool unsupported, which no
        # current registry reproduces: the resume preflight refuses, too.
        codes, refusal = ("incompatible", "incompatible"), "incompatible"
    elif case == "opaque-receipt":
        task = historical(root, "B", "error")["child"]["id"]
        codes = ("receipt_held_needs_repair", "receipt_held_needs_repair")
    handles = install_backend(monkeypatch, backend)
    if case != "contradiction" and backend == "memory":
        copy_to_memory(handles, root)

    async def scenario():
        nonlocal task, witness, codes, registry
        if case == "contradiction":
            boundary = _Tool._prepared
            _, options, record, _ = await original(root, monkeypatch)
            monkeypatch.setattr(_Tool, "_prepared", boundary)
            registry = options["tools"]
            task = record["attempt"]["task"]
            # Another call of the same submission: a contradictory join.
            wrong = {**record, "attempt": {**record["attempt"], "call_id": "call:9"}}
            witness = export(root / "contradiction.json", wrong)
            codes = ("incompatible", "not_supported")
        options = dict(
            workspace=root, profile=profile(root, CountedWire(root)), tools=registry
        )
        first = ledgers(root)
        async with await open_durable_product_session(path, **options) as product:
            if case == "opaque-receipt":
                await asyncio.to_thread(
                    product._session.commit,
                    lambda tx: tx.doc(RECEIPT_DOC, task_id=task).update(
                        {"opaque": "SYNTHETIC_CONTROL_ONLY"}
                    ),
                )
                first = await sibling_runs_beside(product, root, first)
            state = await stays_held(product, handles, root, refusal=refusal)
            for operation, code in zip(
                (
                    lambda: product.verify_blocked(task, nonce=NONCE, witness=witness),
                    lambda: product.adjudicate_interrupted(task, nonce=NONCE),
                ),
                codes,
                strict=True,
            ):
                with pytest.raises(DurableProductError) as refused:
                    await operation()
                assert refused.value.code == code
                assert snapshot(handles, root) == state
            await healthy(tmp_path / "healthy")
            assert await stays_held(product, handles, root, refusal=refusal) == state
        async with await open_durable_product_session(path, **options) as product:
            assert await stays_held(product, handles, root, refusal=refusal) == state
        assert ledgers(root) == first

    asyncio.run(asyncio.wait_for(scenario(), 40))
