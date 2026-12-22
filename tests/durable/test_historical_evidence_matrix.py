"""DE13d: one passive classifier over actual old stores and typed controls.

The original public stores come from the pinned DE12 ``df5c3137`` and B
``a069a8a8`` SDKs (see ``c2_historical_join_support``). The typed controls
rewrite one field of a current hold and are never historical evidence. Every
classification runs on SQLite, on a cold SQLite reopen and on a Memory copy,
and must leave records, revisions and invocation counters unchanged.
"""

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from c2_historical_join_support import (
    actor,
    dump,
    graph,
    historical,
    historical_sources,
    keyed_counts,
)
from historical_evidence_support import classify_memory, classify_sqlite
from test_product_session import profile, tools
from tool_support import CountedWire, InfrastructureFailureFirst, Keyed, counts

from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
from pipy_harness.native.durable.documents import define_doc, define_doc_family
from pipy_harness.native.durable.inspection_read import round_facts, tasks
from pipy_harness.native.durable.tool_execution import PROGRESS_DOC, RECEIPT_DOC
from pipy_harness.native.durable.tool_values import native_tool_output, receipt
from pipy_harness.sdk import (
    DurableProductError,
    create_durable_product_session,
    open_durable_product_session,
)


@pytest.fixture(scope="module")
def pinned_sources(tmp_path_factory):
    return historical_sources(tmp_path_factory.mktemp("de13d-pinned-sources"))


@pytest.fixture(autouse=True)
def isolated_sources(tmp_path, monkeypatch, pinned_sources):
    monkeypatch.setenv("PIPY_C2_HISTORICAL_SOURCE_ROOT", str(pinned_sources))
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        path = tmp_path / "current-private" / name
        path.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(path))


class SequentialPort(Keyed):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.definition.name == "keyed":
            self.definition = replace(self.definition, execution_mode="sequential")


def reclassify(root, task_id, registry):
    """SQLite, a cold SQLite reopen and Memory agree; nothing is written."""
    path = root / "product.sqlite"
    before, invocations = graph(root), counts(root)
    first = classify_sqlite(path, root, task_id, registry)
    cold = classify_sqlite(path, root, task_id, registry)
    memory = classify_memory(path, root, task_id, registry, before)
    assert first == cold == memory, (first, cold, memory)
    assert graph(root) == before and counts(root) == invocations
    return first


@pytest.mark.parametrize("role", ["DE12", "B"])
def test_old_pre_invoke_and_post_effect_cuts_share_one_action(tmp_path, role):
    """Zero and one independent application yield the same stored class."""
    found = {}
    for cut in ("intent-after", "effect"):
        root = tmp_path / cut
        value = historical(root, role, cut)
        task = value["child"]
        frame = task["state"]["checkpoint"]
        key = frame["intent"]["key"]
        applied = keyed_counts(root, key)
        assert applied == {
            "calls": int(cut == "effect"),
            "applications": int(cut == "effect"),
        }
        found[cut] = reclassify(root, task["id"], tools(root))
        assert keyed_counts(root, key) == applied
    assert (
        found["intent-after"]
        == found["effect"]
        == {
            "action": "interrupted",
            "detail": None,
        }
    )
    dump(tmp_path / "DE13D-CUTS.json", {"role": role, "classes": found})


@pytest.mark.parametrize("role", ["DE12", "B"])
def test_old_invalid_result_and_reporting_loss_keep_the_c2_class(tmp_path, role):
    value = historical(tmp_path, role, "error")
    task = value["child"]
    assert task["state"]["checkpoint"]["reason"] == "invalid_result"
    assert reclassify(tmp_path, task["id"], tools(tmp_path)) == {
        "action": "interrupted",
        "detail": None,
    }


def test_old_sequential_pre_intent_hold_is_the_keyless_witness_class(tmp_path):
    value = historical(tmp_path, "B", "preintent")
    task = value["child"]
    frame = task["state"]["checkpoint"]
    assert frame["intent"] is None and "pi.tool.call-key" not in task.get("memos", {})
    # The saved catalog marks the sequential tool unsupported; the current one
    # supports it, so it is changed, and the unstarted sibling would run.
    for registry in (tools(tmp_path), tools(tmp_path, port_type=SequentialPort)):
        assert reclassify(tmp_path, task["id"], registry) == {"refused": "incompatible"}
    # Under the restored saved catalog the call needs an independent witness.
    assert reclassify(tmp_path, task["id"], None) == {
        "action": "witness",
        "detail": "keyless",
    }


def test_old_failed_block_write_still_running_routes_to_c1(tmp_path):
    actor(tmp_path, "B", "produce", "backend")
    value = json.loads((tmp_path / "HISTORICAL-FRONTIER.json").read_text())
    task = value["child"]
    assert task["state"]["status"] == "running"
    assert task["state"]["checkpoint"]["phase"] == "execute"
    assert reclassify(tmp_path, task["id"], tools(tmp_path)) == {
        "action": "route",
        "detail": "c1",
    }


def test_genuine_old_settle_parser_refusal_preserves_the_receipt_class(tmp_path):
    """Archived B writes a version 2 receipt; archived DE12 cannot parse it.

    Both archived SDKs open each other's stores, so this is a genuine
    historical parser refusal: the DE12 settle handler blocks the child with
    a null intent and leaves the receipt with its prepared intent in place.
    """
    actor(tmp_path, "B", "produce", "parser")
    actor(tmp_path, "DE12", "recover", "parser")
    value = json.loads((tmp_path / "HISTORICAL-FRONTIER.json").read_text())
    task = value["child"]
    assert task["state"]["checkpoint"] == {
        "phase": "blocked",
        "version": 1,
        "intent": None,
        "reason": "incompatible",
        "call": task["input"],
    }
    stored = [d for d in value["graph"]["documents"] if d["kind"] == "pi.tool.receipt"]
    assert len(stored) == 1
    assert counts(tmp_path) == {
        "calls": 1,
        "applications": 1,
        "prepares": 1,
        "providers": 1,
    }
    assert reclassify(tmp_path, task["id"], tools(tmp_path)) == {
        "action": "receipt",
        "detail": None,
    }


def test_current_receipt_keeps_the_v3_downgrade_refusal_and_settle_route(tmp_path):
    actor(tmp_path, "B", "produce", "intent-after")
    actor(tmp_path, "C1", "recover", "receipt-after")
    child = next(
        r
        for r in graph(tmp_path)["tasks"]
        if r["kind"] == "pi.tool" and r["input"]["callId"] == "call:0"
    )
    assert child["version"] == 3
    frozen, prior = graph(tmp_path), counts(tmp_path)
    with pytest.raises(AssertionError) as refused:
        actor(tmp_path, "B", "recover", "parser")
    assert "Durable product unavailable: unavailable" in str(refused.value)
    assert graph(tmp_path) == frozen and counts(tmp_path) == prior
    assert reclassify(tmp_path, child["id"], tools(tmp_path)) == {
        "action": "route",
        "detail": "settle",
    }


# Typed controls: one field of a current reporting-loss hold is rewritten.
NEWER: object = None


def newer_receipt_doc():
    global NEWER
    if NEWER is None:
        NEWER = define_doc(
            "pi.tool.receipt",
            2,
            "task",
            dict,
            checkpoint_when=lambda _value, _ops, _info: False,
        )
    return NEWER


def _receipt(original, call, *, key=None, intent=True):
    outcome = ToolExecutionOutcome(ToolExecutor({}).error_result(call, "CONTROL"))
    saved = {
        "version": 1,
        "call": original["call"],
        "key": original["key"] if key is None else key,
        "intent": original if intent else None,
        "nativeToolOutput": native_tool_output(
            outcome, datetime(2026, 12, 9, tzinfo=timezone.utc)
        ),
    }
    receipt(saved)
    return saved


REFUSED = {"refused": "incompatible"}
CONTROLS = {
    # name: (frame intent kept, memo, receipt, expected class)
    "frame-call-mismatch": (False, "keep", "frame-call", REFUSED),
    "memo-null": (True, "null", "keyed", REFUSED),
    "memo-null-empty": (True, "null", "empty", REFUSED),
    "keyed-address-receipt": (
        True,
        "keep",
        "keyed-address",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "keyed-address-progress": (True, "keep", "keyed-progress", REFUSED),
    "conversation-receipt": (
        True,
        "keep",
        "conversation-receipt",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "memo-null-newer": (True, "null", "newer", REFUSED),
    "parent-receipt": (
        True,
        "keep",
        "parent-receipt",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "parent-progress": (True, "keep", "parent-progress", REFUSED),
    "taskless-conversation-receipt": (
        True,
        "keep",
        "taskless-receipt",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "output-null": (
        True,
        "keep",
        "output-null",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "empty": (True, "keep", "empty", {"action": "interrupted", "detail": None}),
    "empty-intentless": (
        False,
        "keep",
        "empty",
        {"action": "witness", "detail": "keyed"},
    ),
    "absent-keyless": (
        False,
        "drop",
        None,
        {"action": "witness", "detail": "keyless"},
    ),
    "absent-keyless-progress": (False, "drop", None, REFUSED),
    "intentless-progress-wrong-key": (False, "keep", "empty", REFUSED),
    "keyed-receipt": (True, "keep", "keyed", {"action": "receipt", "detail": None}),
    "keyed-receipt-intentless": (
        False,
        "keep",
        "keyed",
        {"action": "receipt", "detail": None},
    ),
    "null-intent-memo": (
        False,
        "keep",
        "null",
        {"action": "pre_intent_receipt", "detail": None},
    ),
    "null-intent-prepared-frame": (
        True,
        "keep",
        "null",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "null-intent-no-memo": (
        False,
        "drop",
        "null",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "null-intent-wrong-key": (
        False,
        "keep",
        "null-wrong",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "keyed-wrong-memo": (
        True,
        "wrong",
        "keyed",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "malformed": (
        True,
        "keep",
        "malformed",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
    "newer-empty": (
        True,
        "keep",
        "newer",
        {"action": "receipt_held_needs_repair", "detail": None},
    ),
}


# Retained progress: cleared for a keyless call, or naming another key.
PROGRESS = {
    "absent-keyless": lambda _: {},
    "intentless-progress-wrong-key": lambda old: {
        **old,
        "key": "pipy-tool-" + "3" * 32,
    },
}


def _rewrite_progress(tx, name, task_id):
    if name in PROGRESS:
        doc = tx.doc(PROGRESS_DOC, task_id=task_id)
        value = PROGRESS[name](doc.snapshot().thaw())
        doc.clear()
        doc.update(value)


def _stray_carrier(tx, kind, child, saved):
    """A second carrier of the same kind at a misaddressed location."""
    if kind == "taskless-receipt":
        cid = tx.create_conversation({"kind": "ownerless"}).id
        family = define_doc_family(
            "pi.tool.receipt",
            1,
            "conversation",
            lambda _: {},
            "latest",
            "initial",
            checkpoint_when=lambda *_: False,
        )
        tx.doc(family, conversation_id=cid, key="stray", seed=None).update(saved)
        return
    if kind in ("parent-receipt", "parent-progress"):
        token = RECEIPT_DOC if kind == "parent-receipt" else PROGRESS_DOC
        value = saved if kind == "parent-receipt" else {"call": child["input"]}
        tx.doc(token, task_id=child["owner"]).update(value)
        return
    if kind == "conversation-receipt":
        family = define_doc_family(
            "pi.tool.receipt",
            1,
            "conversation",
            lambda _: {},
            "latest",
            "initial",
            checkpoint_when=lambda *_: False,
        )
        tx.doc(
            family, conversation_id=child["conversationId"], key="stray", seed=None
        ).update(saved)
        return
    family = define_doc_family(
        "pi.tool.receipt" if kind == "keyed-address" else "pi.tool.progress",
        1,
        "task",
        lambda _: {},
        checkpoint_when=lambda *_: False,
    )
    tx.doc(family, task_id=child["id"], key="stray", seed=None).update(
        saved if kind == "keyed-address" else {"output": "CONTROL"}
    )


def _memos(child, memo):
    memos = dict(child.get("memos", {}))
    if memo == "drop":
        memos.pop("pi.tool.call-key")
    elif memo in ("wrong", "null"):
        memos["pi.tool.call-key"] = None if memo == "null" else "pipy-tool-" + "0" * 32
    return memos


def install_control(product, name):
    keep_intent, memo, kind, _ = CONTROLS[name]
    session = product._session

    def read():
        storage = session._owner.storage
        rows = tasks(storage)
        child = next(r for r in rows if r["kind"] == "pi.tool")
        parent = next(r for r in rows if r["id"] == child["owner"])
        _, assistant, _, _ = round_facts(storage, parent, rows)
        return child, assistant.tool_calls[0]

    child, call = session.read_on_line(read)
    original = child["state"]["checkpoint"]["intent"]
    frame = {
        "phase": "blocked",
        "version": 1,
        "intent": original if keep_intent else None,
        "reason": "invalid_result" if keep_intent else "incompatible",
    }
    if not keep_intent:
        frame["call"] = child["input"]
    memos = _memos(child, memo)
    if kind == "frame-call":
        frame["call"] = {**child["input"], "callId": "call:9"}
    row = {**child, "state": {"status": "pending", "checkpoint": frame}}
    row["memos"] = memos
    if not memos:
        row.pop("memos")

    values = {
        "empty": lambda: {},
        "keyed": lambda: _receipt(original, call),
        "null": lambda: _receipt(original, call, intent=False),
        "null-wrong": lambda: _receipt(
            original, call, intent=False, key="pipy-tool-" + "1" * 32
        ),
        "malformed": lambda: {"opaque": "CONTROL"},
        "output-null": lambda: {**_receipt(original, call), "nativeToolOutput": None},
        "newer": lambda: {},
    }

    def change(tx):
        _rewrite_progress(tx, name, child["id"])
        if kind in (
            "keyed-address",
            "keyed-progress",
            "conversation-receipt",
            "parent-receipt",
            "parent-progress",
            "taskless-receipt",
        ):
            _stray_carrier(tx, kind, child, _receipt(original, call))
        elif kind not in (None, "frame-call"):
            token = newer_receipt_doc() if kind == "newer" else RECEIPT_DOC
            tx.doc(token, task_id=child["id"]).update(values[kind]())
        tx.set_task(row)

    session.commit(change)
    return child["id"]


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_typed_controls_over_a_current_hold(tmp_path, name):
    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            return await asyncio.to_thread(install_control, product, name)

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    # The round's later call ran beside the held one (DE25e).
    assert counts(tmp_path)["applications"] == 2
    assert reclassify(tmp_path, task_id, registry) == CONTROLS[name][3]


def test_an_existing_decision_is_replayed_even_after_settle(tmp_path):
    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            child = next(
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            )
            assert (
                await product.adjudicate_interrupted(child.task_id, nonce="a" * 32)
            ).decision == "interrupted"
            return child.task_id

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert reclassify(tmp_path, task_id, registry) == {
        "action": "decided",
        "detail": None,
    }

    async def resumed():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            assert (await product.resume()).status == "terminal"
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.adjudicate_interrupted(task_id, nonce="b" * 32)

    asyncio.run(asyncio.wait_for(resumed(), 20))
    assert reclassify(tmp_path, task_id, registry) == {
        "action": "decided",
        "detail": None,
    }


def test_an_unvalidated_decision_audit_refuses(tmp_path):
    from pipy_harness.native.durable.historical_evidence import AUDIT

    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            admission = await product.submit("input")
            assert (await product.resume()).status == "held"
            child = next(
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            )
            await asyncio.to_thread(
                product._session.commit,
                lambda tx: tx.doc(
                    AUDIT,
                    conversation_id=admission.conversation_id,
                    key="a" * 32,
                    seed=None,
                ).update({"proposal": {"task_id": child.task_id}}),
            )
            return child.task_id

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert reclassify(tmp_path, task_id, registry) == REFUSED


@pytest.mark.parametrize(
    "broken",
    [
        "result-entry",
        "mixed-carrier",
        "unoffered-carrier",
        "correlated-model",
        "progress-key",
    ],
)
def test_classifier_refuses_a_claimed_slot_and_unbound_progress(tmp_path, broken):
    """Pure classification over captured facts with one contradiction added."""
    from pipy_harness.durable_product_store import store_paths
    from pipy_harness.native.durable.adjudication_policy import capture
    from pipy_harness.native.durable.historical_evidence import classify
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.recovery_catalog import RecoveryCatalog
    from pipy_harness.native.durable.resolution_values import ResolutionError
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            return next(
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            ).task_id

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    path, workspace = store_paths(tmp_path / "product.sqlite", tmp_path)
    before = graph(tmp_path)
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:

        def read():
            storage = session._owner.storage
            actual = header(storage, path, workspace)
            facts = capture(storage, task_id, actual)
            catalog = RecoveryCatalog.capture(actual, actual["tools"])
            assert classify(storage, facts, catalog).action == "interrupted"
            if broken == "result-entry":
                facts["entries"].append(
                    {"id": 1, "kind": "pi.tool-result", "byTaskId": task_id, "data": {}}
                )
            elif broken == "unoffered-carrier":
                facts["entries"].append(
                    {
                        "id": 1,
                        "kind": "pi.tool-result",
                        "data": {"call": {**facts["task"]["input"], "unoffered": True}},
                    }
                )
            elif broken == "correlated-model":
                from pipy_harness.native.durable.canonical_codec import (
                    encode_canonical,
                )

                rows = facts["tasks"]
                parent = next(r for r in rows if r["id"] == facts["task"]["owner"])
                _, assistant, _, _ = round_facts(storage, parent, rows)
                message = ToolExecutor({}).error_result(
                    assistant.tool_calls[0], "CONTROL"
                )
                facts["entries"].append(
                    {
                        "id": facts["task"]["input"]["assistant"] + 1000,
                        "kind": "pi.tool-result",
                        "model": [encode_canonical(message)],
                        "data": {},
                    }
                )
            elif broken == "mixed-carrier":
                # Before the assistant entry: only the outer call can refuse.
                facts["entries"].append(
                    {
                        "id": 1,
                        "kind": "pi.tool-result",
                        "data": {
                            "nativeToolReceipt": {},
                            "call": facts["task"]["input"],
                        },
                    }
                )
            else:
                facts["progress"]["value"]["key"] = "pipy-tool-" + "2" * 32
            with pytest.raises(ResolutionError, match="incompatible"):
                classify(storage, facts, catalog)

        session.read_on_line(read)
    finally:
        session.close()
    assert graph(tmp_path) == before


@pytest.mark.parametrize("second", ["proposal-only", "valid-copy"])
def test_every_decision_audit_naming_the_task_must_validate(tmp_path, second):
    """A second audit naming the task is ambiguous: classifier and SDK refuse."""
    from pipy_harness.native.durable.historical_evidence import AUDIT
    from pipy_harness.native.durable.inspection_read import peek_document

    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    def add(product, cid, task_id):
        def change(tx):
            value = {"proposal": {"task_id": task_id}}
            if second == "valid-copy":
                found = peek_document(
                    product._session._owner.storage, AUDIT, cid, key="a" * 32
                )
                value = found["value"]
            tx.doc(AUDIT, conversation_id=cid, key="b" * 32, seed=None).update(value)

        product._session.commit(change)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            admission = await product.submit("input")
            assert (await product.resume()).status == "held"
            child = next(
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            )
            await product.adjudicate_interrupted(child.task_id, nonce="a" * 32)
            await asyncio.to_thread(
                add, product, admission.conversation_id, child.task_id
            )
            return child.task_id

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert reclassify(tmp_path, task_id, registry) == REFUSED

    async def sdk():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            for nonce in ("a" * 32, "b" * 32, "c" * 32):
                with pytest.raises(DurableProductError, match="incompatible"):
                    await product.adjudicate_interrupted(task_id, nonce=nonce)

    before = graph(tmp_path)
    asyncio.run(asyncio.wait_for(sdk(), 20))
    assert graph(tmp_path) == before


def test_a_newer_progress_document_does_not_hide_the_c1_route(tmp_path):
    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)
    newer = define_doc(
        "pi.tool.progress", 2, "task", dict, checkpoint_when=lambda *_: True
    )

    def control(product):
        session = product._session
        child = session.read_on_line(
            lambda: next(
                r for r in tasks(session._owner.storage) if r["kind"] == "pi.tool"
            )
        )
        intent = child["state"]["checkpoint"]["intent"]

        def change(tx):
            tx.retire_doc(PROGRESS_DOC, task_id=child["id"])
            tx.doc(newer, task_id=child["id"]).update({"opaque": "CONTROL"})
            tx.set_task(
                {
                    **child,
                    "state": {
                        "status": "running",
                        "checkpoint": {
                            "phase": "execute",
                            "version": 1,
                            "intent": intent,
                        },
                    },
                }
            )

        session.commit(change)
        return child["id"]

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            return await asyncio.to_thread(control, product)

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert reclassify(tmp_path, task_id, registry) == {
        "action": "route",
        "detail": "c1",
    }


@pytest.mark.parametrize(
    "change", ["source-call", "other-task-bad-key", "other-task-extra-field"]
)
def test_decided_binds_the_source_call_and_ignores_other_tasks(tmp_path, change):
    """A receipt decision over an intent-less frame; then one audit change."""
    from pipy_harness.native.durable.historical_evidence import AUDIT
    from pipy_harness.native.durable.inspection_read import peek_document

    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    def edit(product, cid, task_id):
        def write(tx):
            if change == "source-call":
                found = peek_document(
                    product._session._owner.storage, AUDIT, cid, key="a" * 32
                )
                value = found["value"]
                frame = value["source"]["state"]["checkpoint"]
                assert frame["intent"] is None
                frame["call"] = {**frame["call"], "callId": "call:9"}
                doc = tx.doc(AUDIT, conversation_id=cid, key="a" * 32, seed=None)
                doc.clear()
                doc.update(value)
            elif change == "other-task-bad-key":
                tx.doc(AUDIT, conversation_id=cid, key="NOT-A-NONCE", seed=None).update(
                    {"proposal": {"task_id": task_id + 1000}}
                )
            else:
                tx.doc(AUDIT, conversation_id=cid, key="d" * 32, seed=None).update(
                    {"proposal": {"task_id": task_id + 1000, "extra": True}}
                )

        product._session.commit(write)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            admission = await product.submit("input")
            assert (await product.resume()).status == "held"
            task_id = await asyncio.to_thread(
                install_control, product, "keyed-receipt-intentless"
            )
            ack = await product.adjudicate_interrupted(task_id, nonce="a" * 32)
            assert ack.decision == "receipt"
            await asyncio.to_thread(edit, product, admission.conversation_id, task_id)
            return task_id

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    expected = (
        REFUSED if change == "source-call" else {"action": "decided", "detail": None}
    )
    assert reclassify(tmp_path, task_id, registry) == expected

    async def replay():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            if change == "source-call":
                with pytest.raises(DurableProductError, match="incompatible"):
                    await product.adjudicate_interrupted(task_id, nonce="a" * 32)
            else:
                ack = await product.adjudicate_interrupted(task_id, nonce="a" * 32)
                assert ack.decision == "receipt"

    asyncio.run(asyncio.wait_for(replay(), 20))


def test_a_carrier_appearing_before_the_commit_is_stale(tmp_path, monkeypatch):
    from pipy_harness.native.durable import adjudication

    original = adjudication.commit

    def race(session, path, workspace, current, expected, nonce, scheduler, *family):
        task = expected.facts.thaw()["task"]

        def stray(tx):
            _stray_carrier(tx, "conversation-receipt", task, {"call": task["input"]})

        session.commit(stray)
        return original(
            session, path, workspace, current, expected, nonce, scheduler, *family
        )

    monkeypatch.setattr(adjudication, "commit", race)
    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            child = next(
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            )
            with pytest.raises(DurableProductError, match="stale"):
                await product.adjudicate_interrupted(child.task_id, nonce="a" * 32)

    asyncio.run(asyncio.wait_for(scenario(), 20))


def test_a_non_tool_target_is_not_supported_after_a_decision(tmp_path):
    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            rows = (await product.inspect()).tasks
            child = next(t for t in rows if t.phase == "blocked")
            generation = next(t for t in rows if t.family != "model_tool")
            await product.adjudicate_interrupted(child.task_id, nonce="a" * 32)
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.adjudicate_interrupted(generation.task_id, nonce="b" * 32)
            return generation.task_id

    task_id = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert reclassify(tmp_path, task_id, registry) == {"refused": "not_supported"}
