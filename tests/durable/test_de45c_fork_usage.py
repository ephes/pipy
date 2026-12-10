"""DE45c: a fork starts with no spend and keeps its own after reopen (P19, P31).

Pi's accounting case ``scripts/durable_reference/cases/fork-usage.mts``
(observations in ``tests/fixtures/durable/fork-usage.expected.json``) charges a
parent with model and tool usage, forks at the charged entry and charges the
child. The child's buckets start empty, its own charge survives SQLite reopen,
and parent and child keep separate totals. Native ``pi.usage`` forks with the
``initial`` policy; this module checks the same observations on Memory,
SQLite and a reopened SQLite store with Pi's numbers. Pi's case records the
charges with synthetic values; no native writer records tool usage, so the
tools bucket is seeded directly here (the DE45c receipt keeps tool usage
settlement as a P19 gap).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from test_conversations import append, store_fixture, stored  # noqa: F401

from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.usage_ledger import add_usage

EXPECTED = (
    Path(__file__).resolve().parents[1] / "fixtures/durable/fork-usage.expected.json"
)


def record(session: Any, cid: int, bucket: str, key: str, usage: Any) -> None:
    def write(tx: Any) -> None:
        ledger = tx.doc(USAGE_DOC, conversation_id=cid)
        if bucket == "models":
            add_usage(ledger, key, copy.deepcopy(usage))
        else:
            ledger["tools"][key] = copy.deepcopy(usage)

    session.commit(write)


def buckets(value: Any) -> dict[str, Any]:
    return {"models": value["models"], "tools": value["tools"]}


def test_a_fork_starts_with_empty_buckets_and_keeps_its_own_spend(store):
    pi = json.loads(EXPECTED.read_text())
    [model] = pi["parent"]["models"]
    [tool] = pi["parent"]["tools"]
    session, reopen = store
    harness = Conversations(session)
    root = harness.root()
    at = append(root, "charged")
    record(session, root.id, "models", model, pi["parent"]["models"][model])
    record(session, root.id, "tools", tool, pi["parent"]["tools"][tool])

    child = root.fork(at.id, {"kind": "ownerless"})
    assert buckets(stored(session, USAGE_DOC, child.id)) == pi["atFork"]
    assert stored(session, USAGE_DOC, child.id)["settlements"] == {}
    record(session, child.id, "models", model, pi["child"]["models"][model])

    reader = reopen()
    parent = buckets(stored(reader, USAGE_DOC, root.id))
    forked = buckets(stored(reader, USAGE_DOC, child.id))
    assert parent == pi["parent"]
    assert forked == pi["child"]
    # Pi's session report sums each key over both conversations.
    total: dict[str, Any] = {"models": {}, "tools": {}}
    for ledger in (parent, forked):
        for name, usage in ledger["models"].items():
            add_usage(total, name, copy.deepcopy(usage))
        total["tools"].update(copy.deepcopy(ledger["tools"]))
    assert total == pi["session"]
