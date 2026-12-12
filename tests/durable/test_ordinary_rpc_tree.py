"""DE44q: RPC ``get_tree``, ``get_entries`` and forks at any entry on the
ordinary durable route.

Pi ``rpc-mode.ts`` answers ``get_tree`` with ``{tree, leafId}`` (the
session's ``SessionTreeNode`` roots) and ``get_entries`` with ``{entries,
leafId}`` after an optional ``since``. A durable session is one linear
branch of the records ``get_messages`` lists. A fork at a tool call whose
result comes later starts with Pi's synthesized error result
(``harness-context.test.ts``, "synthesizes missing tool results after a
fork"). Memory and SQLite.
"""

from __future__ import annotations

import json

import pytest
from test_ordinary_rpc import (  # noqa: F401
    ENV,
    TOOLS,
    Ordinary,
    ask,
    ends,
    isolated,
    roles_and_texts,
    use_wire,
    work,
)
from test_ordinary_tool_stops import Script

from pipy_harness.native.durable.context import MISSING_RESULT_TEXT

READ = (("read", '{"path": "note.txt"}'),)
ROUND = ["user", "assistant", "toolResult", "assistant"]


def chain(tree: list[dict]) -> list[dict]:
    """The entries of a linear tree, root first."""
    rows = []
    while tree:
        (node,) = tree
        assert set(node) == {"entry", "children"}
        rows.append(node["entry"])
        tree = node["children"]
    return rows


def started(tmp_path, monkeypatch, wire, *flags):
    monkeypatch.setenv(ENV, "1")
    (work(tmp_path) / "note.txt").write_text("hello\n")
    use_wire(wire, tmp_path)
    rpc = Ordinary(tmp_path, *TOOLS, *flags)
    assert ask(rpc, {"id": "p", "type": "prompt", "message": "FIRST"})["success"]
    rpc.until(ends(1))
    return rpc


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_get_tree_and_get_entries_answer_pi_s_shape(tmp_path, monkeypatch, flags):
    rpc = started(tmp_path, monkeypatch, Script(READ), *flags)
    try:
        tree = ask(rpc, {"id": "t", "type": "get_tree"})
        assert tree["success"] is True and set(tree["data"]) == {"tree", "leafId"}
        rows = chain(tree["data"]["tree"])
        assert [row["message"]["role"] for row in rows] == ROUND
        assert all(
            set(row) == {"type", "id", "parentId", "timestamp", "message"}
            and row["type"] == "message"
            and isinstance(row["timestamp"], str)
            for row in rows
        )
        assert [row["parentId"] for row in rows] == [None] + [
            row["id"] for row in rows[:-1]
        ]
        assert len({row["id"] for row in rows}) == 4
        assert tree["data"]["leafId"] == rows[-1]["id"]
        listed = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [row["message"] for row in rows] == listed
        entries = ask(rpc, {"id": "e", "type": "get_entries"})["data"]
        assert entries == {"entries": rows, "leafId": rows[-1]["id"]}
        later = ask(rpc, {"id": "e2", "type": "get_entries", "since": rows[1]["id"]})
        assert later["data"]["entries"] == rows[2:]
        missing = ask(rpc, {"id": "e3", "type": "get_entries", "since": "nope"})
        assert missing["error"] == "Entry not found: nope"
    finally:
        assert rpc.close() == 0


def test_a_fork_at_a_tool_call_starts_with_the_missing_result(tmp_path, monkeypatch):
    wire = Script(READ)
    rpc = started(tmp_path, monkeypatch, wire)
    try:
        rows = chain(ask(rpc, {"id": "t", "type": "get_tree"})["data"]["tree"])
        call = rows[1]["id"]
        reply = ask(rpc, {"id": "f", "type": "fork", "entryId": call})
        assert reply["success"], reply
        forked = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [m["role"] for m in forked] == ROUND[:3]
        assert forked[2]["isError"] is True
        assert MISSING_RESULT_TEXT in json.dumps(forked[2])
        # The child's tree lists its copied rows under its own entry IDs.
        child = chain(ask(rpc, {"id": "t2", "type": "get_tree"})["data"]["tree"])
        assert [row["message"] for row in child] == forked
        assert ask(rpc, {"id": "p2", "type": "prompt", "message": "NEXT"})["success"]
        rpc.until(ends(1))
        tools = [
            m for m in wire.calls[-1][1]["body"]["messages"] if m["role"] == "tool"
        ]
        assert [MISSING_RESULT_TEXT in json.dumps(m) for m in tools] == [True]
        # A clone of the fork carries the same history.
        assert ask(rpc, {"id": "c", "type": "clone"})["success"]
        cloned = ask(rpc, {"id": "m2", "type": "get_messages"})["data"]["messages"]
        assert cloned[:3] == forked
        assert [m["role"] for m in cloned] == [*ROUND[:3], "user", "assistant"]
    finally:
        assert rpc.close() == 0
    # The read ran once, in the parent.
    assert len(wire.calls) == 3
