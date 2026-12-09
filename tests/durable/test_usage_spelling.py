"""P19u: ``pi.usage`` in Pi's field spelling, older stores migrated on read.

Pi 1.5 stores each ``pi.usage`` bucket entry as its ``Usage``
(``input``, ``output``, ``cacheRead``, ``cacheWrite``, ``totalTokens``,
``cost`` with ``cacheRead``/``cacheWrite``/``total``, optional
``cacheWrite1h`` and ``reasoning``). Native ``pi.usage`` version 2 stores the
same spelling; a version 1 document (``cache_read``, ``cache_write``,
``total_tokens``, ``cache_write_1h``) is migrated through the document
token's ``migrate`` (DE23c): lazily on read, stored as a version 2 base by
the first commit that writes it. Memory and SQLite, with reopen, and a
SIGKILL on either side of that first commit.
"""

from __future__ import annotations

import copy
import json
import os
import signal
import subprocess
import sys
from typing import Any

import pytest
from generation_support import Wire, completion, definition, seed
from sqlite_child_support import PRELUDE

from pipy_harness.durable_rpc import session_stats
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.usage import AgentTokenPricing
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.completed_values import (
    ProjectionError,
    capture,
    document,
)
from pipy_harness.native.durable.documents import Doc, define_doc, resolve
from pipy_harness.native.durable.generation import USAGE_DOC, message_entry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

MODEL = "openai/gpt-test"
PI_FIELDS = ["input", "output", "cacheRead", "cacheWrite", "totalTokens", "cost"]
PI_COST = ["input", "output", "cacheRead", "cacheWrite", "total"]
# The version 1 document the earlier native writer stored.
OLD: Doc[Any] = define_doc(
    "pi.usage",
    1,
    "conversation",
    lambda: {"models": {}, "tools": {}, "settlements": {}},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)
OLD_ROW = {
    "input": 100,
    "output": 50,
    "cache_read": 7,
    "cache_write": 5,
    "total_tokens": 162,
    "cost": {
        "input": 0.5,
        "output": 0.25,
        "cache_read": 0.125,
        "cache_write": 0.0625,
        "total": 0.9375,
    },
    "reasoning": 2,
    "cache_write_1h": 1,
}
OLD_TOOL = {
    "input": 1,
    "output": 2,
    "cache_read": 0,
    "cache_write": 0,
    "total_tokens": 3,
    "cost": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0},
}
NEW_ROW = {
    "input": 100,
    "output": 50,
    "cacheRead": 7,
    "cacheWrite": 5,
    "totalTokens": 162,
    "cost": {
        "input": 0.5,
        "output": 0.25,
        "cacheRead": 0.125,
        "cacheWrite": 0.0625,
        "total": 0.9375,
    },
    "cacheWrite1h": 1,
    "reasoning": 2,
}
NEW_TOOL = {
    "input": 1,
    "output": 2,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 3,
    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
}


def open_store(backend, where, mode):
    """SQLite opens the file; Memory takes a fresh MemoryStorage over the
    last one's stored state (``where`` lists them), as ``test_after_run``."""
    if backend == "sqlite":
        return open_sqlite_storage(str(where), mode=mode)
    fresh = MemoryStorage()
    if mode == "open":
        previous = where[-1]
        with previous._lock:
            fresh._state = previous._state
    where.append(fresh)
    return fresh


def write_old(store, damage=None):
    """A conversation, its user input and a version 1 ``pi.usage``, as the
    earlier native writer stored them (``damage`` edits the ledger)."""
    session = Session(store)
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        session.commit(
            lambda tx: tx.append_entry(
                cid, message_entry(AgentUserMessage(ProductContent("input")))
            )
        )

        def write(tx):
            ledger = tx.doc(OLD, conversation_id=cid)
            ledger["models"][MODEL] = copy.deepcopy(OLD_ROW)
            ledger["tools"]["read"] = copy.deepcopy(OLD_TOOL)
            ledger["settlements"]["old-request"] = 1
            if damage is not None:
                damage(ledger)

        session.commit(write)
    finally:
        session.close(timeout=10)
    return cid


def stored(storage, cid):
    """The raw stored ``pi.usage`` (version and value), no migration."""
    _, address = resolve(USAGE_DOC, conversation_id=cid)
    record = storage.find_document(address)
    assert record is not None
    tree = storage.document(record.id).to_tree()
    return tree["version"], tree["value"]


def run_generation(session, tmp_path, cid):
    """One answer (16 input, 4 cache read, 10 output, 3 reasoning) charged
    to ``cid``."""
    task = definition(tmp_path, Wire(), pricing=AgentTokenPricing(1, 2, 3, 4))
    task_id = session.commit(
        lambda tx: tx.create_task(
            task,
            encode_canonical(seed(tmp_path)),
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
    )
    done, _ = completion(session, task_id)
    scheduler = TaskScheduler(session, [task])
    scheduler.open()
    scheduler.resume()
    assert done.wait(10)
    return task_id


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request, tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    return request.param


def location(backend, tmp_path):
    return [] if backend == "memory" else tmp_path / "usage.sqlite"


def test_new_writes_store_pi_spelling(backend, tmp_path):
    where = location(backend, tmp_path)
    session = Session(open_store(backend, where, "create"))
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        session.commit(
            lambda tx: tx.append_entry(
                cid, message_entry(AgentUserMessage(ProductContent("input")))
            )
        )
        run_generation(session, tmp_path, cid)
        version, value = stored(session._owner.storage, cid)
    finally:
        session.close(timeout=10)
    assert version == 2
    row = value["models"][MODEL]
    assert list(row) == [*PI_FIELDS, "reasoning"]
    assert list(row["cost"]) == PI_COST
    assert (row["input"], row["output"], row["cacheRead"]) == (16, 10, 4)
    assert (row["totalTokens"], row["reasoning"]) == (30, 3)
    if backend == "sqlite":
        reopened = Session(open_store(backend, where, "open"))
        try:
            ledger = reopened.snapshot(USAGE_DOC, conversation_id=cid).value.thaw()
            assert ledger["models"] == value["models"]
        finally:
            reopened.close(timeout=10)


def test_old_spelling_store_reads_in_pi_spelling(backend, tmp_path):
    where = location(backend, tmp_path)
    cid = write_old(open_store(backend, where, "create"))
    session = Session(open_store(backend, where, "open"))
    try:
        ledger = session.snapshot(USAGE_DOC, conversation_id=cid).value.thaw()
        assert ledger == {
            "models": {MODEL: NEW_ROW},
            "tools": {"read": NEW_TOOL},
            "settlements": {"old-request": 1},
        }
        assert list(ledger["models"][MODEL]) == [
            *PI_FIELDS,
            "cacheWrite1h",
            "reasoning",
        ]
        storage = session._owner.storage
        snapshot = capture(storage, cid)
        assert snapshot.usage.thaw()["models"] == {MODEL: NEW_ROW}
        stats = session_stats(snapshot, tmp_path / "usage.sqlite")
        assert stats["tokens"] == {
            "input": 100,
            "output": 50,
            "cacheRead": 7,
            "cacheWrite": 5,
            "total": 162,
        }
        assert stats["cost"] == 0.9375
        # Read-only access writes nothing: the store keeps version 1.
        assert stored(storage, cid) == (
            1,
            {
                "models": {MODEL: OLD_ROW},
                "tools": {"read": OLD_TOOL},
                "settlements": {"old-request": 1},
            },
        )
    finally:
        session.close(timeout=10)


def expected_after_one_answer():
    row = copy.deepcopy(NEW_ROW)
    row["input"] += 16
    row["output"] += 10
    row["cacheRead"] += 4
    row["totalTokens"] += 30
    row["reasoning"] += 3
    return row


def check_merged(version, value):
    assert version == 2
    row = value["models"][MODEL]
    expected = expected_after_one_answer()
    for field in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
        assert row[field] == expected[field], field
    assert (row["cacheWrite1h"], row["reasoning"]) == (1, 5)
    assert list(row["cost"]) == PI_COST
    assert row["cost"]["total"] > NEW_ROW["cost"]["total"]
    assert value["tools"] == {"read": NEW_TOOL}
    assert "old-request" in value["settlements"]
    assert len(value["settlements"]) == 2
    assert not any("_" in key for key in row)


def test_old_spelling_store_adds_new_spend_and_stores_version_2(backend, tmp_path):
    where = location(backend, tmp_path)
    cid = write_old(open_store(backend, where, "create"))
    session = Session(open_store(backend, where, "open"))
    try:
        run_generation(session, tmp_path, cid)
        version, value = stored(session._owner.storage, cid)
        check_merged(version, value)
    finally:
        session.close(timeout=10)
    if backend == "sqlite":
        reopened = Session(open_store(backend, where, "open"))
        try:
            assert stored(reopened._owner.storage, cid) == (version, value)
            ledger = reopened.snapshot(USAGE_DOC, conversation_id=cid).value.thaw()
            assert ledger == value
        finally:
            reopened.close(timeout=10)


CHILD = r"""
import signal, threading
from pathlib import Path
from pipy_harness.native.durable import generation, sqlite
import test_usage_spelling as t
root, cut = Path(sys.argv[1]), sys.argv[2]
cid = json.loads((root / "cid").read_text())

def die(_connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

charged = threading.Event()
original = generation._record_usage
def record(*args):
    original(*args)
    charged.set()
generation._record_usage = record

def barrier(connection):
    if charged.is_set():
        die(connection)
setattr(sqlite, "_" + cut + "_commit", barrier)
session = t.Session(t.open_store("sqlite", root / "usage.sqlite", "open"))
t.run_generation(session, root, cid)
raise AssertionError("missing cut")
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sigkill_at_the_first_writing_commit(tmp_path, cut, monkeypatch):
    keys = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")
    for name in keys:
        monkeypatch.setenv(name, str(tmp_path / name))
    path = tmp_path / "usage.sqlite"
    cid = write_old(open_store("sqlite", path, "create"))
    (tmp_path / "cid").write_text(json.dumps(cid))
    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(tmp_path), cut],
        capture_output=True,
        timeout=30,
        env={key: os.environ[key] for key in keys},
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    session = Session(open_store("sqlite", path, "open"))
    try:
        storage = session._owner.storage
        version, value = stored(storage, cid)
        if cut == "before":
            # The migration base rolled back with the charge.
            assert (version, value["models"]) == (1, {MODEL: OLD_ROW})
            assert session.snapshot(USAGE_DOC, conversation_id=cid).value.thaw()[
                "models"
            ] == {MODEL: NEW_ROW}
        else:
            check_merged(version, value)
        # The task resumes on the reopened store and is charged once.
        wire = Wire()
        task = definition(tmp_path, wire, pricing=AgentTokenPricing(1, 2, 3, 4))
        scheduler = TaskScheduler(session, [task])
        scheduler.open()
        tasks = [r.to_tree() for r in scheduler.inspect()]
        [generation_task] = [r for r in tasks if r["kind"] == "pi.generation"]
        if generation_task["state"]["status"] != "terminal":
            done, _ = completion(session, generation_task["id"])
            scheduler.resume()
            assert done.wait(10)
        # The answer was stored before the charging commit: no resend.
        assert wire.calls == []
        check_merged(*stored(storage, cid))
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(
    "broken",
    [
        lambda row: row.pop("cache_write"),
        lambda row: row["cost"].pop("cache_read"),
        lambda row: row.__setitem__("total_tokens", "30"),
        lambda row: row.__setitem__("cacheRead", 1),
        lambda row: row.__setitem__("output", -1),
        lambda row: row["cost"].__setitem__("total", -0.5),
    ],
    ids=["counter", "cost", "type", "new-spelling", "negative", "negative-cost"],
)
def test_malformed_version_1_ledger_refuses_the_migration(backend, tmp_path, broken):
    """A version 1 ledger without every counter (cost included) is not
    migrated: the read refuses and nothing is stored."""
    global OLD_ROW
    saved, OLD_ROW = OLD_ROW, copy.deepcopy(OLD_ROW)
    broken(OLD_ROW)
    try:
        where = location(backend, tmp_path)
        cid = write_old(open_store(backend, where, "create"))
    finally:
        OLD_ROW = saved
    session = Session(open_store(backend, where, "open"))
    try:
        with pytest.raises(Exception, match="usage ledger"):
            session.snapshot(USAGE_DOC, conversation_id=cid)
        storage = session._owner.storage
        with pytest.raises(Exception):
            capture(storage, cid)
        assert stored(storage, cid)[0] == 1
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(
    "damage",
    [
        lambda ledger: ledger.pop("settlements"),
        lambda ledger: ledger.pop("tools"),
        lambda ledger: ledger.__setitem__("settlements", []),
        lambda ledger: ledger["settlements"].__setitem__("other", "1"),
        lambda ledger: ledger["settlements"].__setitem__("other", -1),
        lambda ledger: ledger["settlements"].__setitem__("other", 0),
        lambda ledger: ledger["settlements"].__setitem__("other", 2**53),
        lambda ledger: ledger.__setitem__("extra", {}),
    ],
    ids=[
        "no-settlements",
        "no-tools",
        "settlements-list",
        "entry-text",
        "entry-neg",
        "entry-zero",
        "entry-unsafe",
        "extra",
    ],
)
def test_malformed_version_1_buckets_refuse_the_migration(backend, tmp_path, damage):
    """A version 1 ledger without its three buckets, or with a settlement
    that is no entry ID, is not migrated on either read path."""
    where = location(backend, tmp_path)
    cid = write_old(open_store(backend, where, "create"), damage)
    session = Session(open_store(backend, where, "open"))
    try:
        with pytest.raises(Exception, match="usage ledger"):
            session.snapshot(USAGE_DOC, conversation_id=cid)
        storage = session._owner.storage
        with pytest.raises(ProjectionError):
            capture(storage, cid)
        assert stored(storage, cid)[0] == 1
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("result", [123, [], "text", None])
def test_committed_reader_refuses_a_migration_that_is_no_object(
    backend, tmp_path, result
):
    """The committed-only reader checks a migration's result as a Session
    read does: a JSON object, else refused."""
    newer: Doc[Any] = define_doc(
        "pi.usage",
        2,
        "conversation",
        lambda: {"models": {}, "tools": {}, "settlements": {}},
        "latest",
        "initial",
        checkpoint_when=lambda *_: False,
        migrate=lambda _value, _version: result,
    )
    where = location(backend, tmp_path)
    cid = write_old(open_store(backend, where, "create"))
    session = Session(open_store(backend, where, "open"))
    try:
        with pytest.raises(Exception, match="JSON"):
            session.snapshot(newer, conversation_id=cid)
        with pytest.raises(ProjectionError):
            document(session._owner.storage, newer, cid)
    finally:
        session.close(timeout=10)
