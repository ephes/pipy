"""DE40e, phase ``storage-jsonl-v1``: Pi's JSONL storage cases as scripted steps.

Pi durable 1.12.0 ``test/jsonl-storage.test.ts`` ("Pico JsonlStorage
publication and recovery" and "JsonlStorage batches"), each case written as
a list of steps that ``jsonl_storage_capture.mts`` runs on Pi's
``JsonlStorage`` over Node's file system and
``tests/durable/jsonl_storage_runner.py`` runs on native
``open_jsonl_storage``; plus decision 16's task histories and the values
outside decision 2's shared subset (decision 3). IDs are the ones Pi's
``mintId`` hands out in the test (the root conversation is 1).

Steps (every one records what it observed, see the runner):

- ``{"do": "open", "fsync"?: bool, "fail"?: failure}``: open the directory
  through a fresh instrumented file system (Pi ``JsonlStorage.open``,
  native ``open_jsonl_storage`` with ``mode="create"`` while there is no
  ``main.jsonl`` and ``"open"`` after).
- ``{"do": "fail", "fail": failure}`` / ``{"do": "clear"}``: arm one failure
  of the current file system and reset its counters and operation log, as
  Pi's ``InstrumentedEnv.fail`` and ``clear``. A failure is
  ``{"operation", "call", "mode"}`` with Pi's operations and modes, or
  ``{"operation": "join"}``: every later path join fails (Pi's
  ``FailingJoin``).
- ``{"do": "commit", "batches": [[write, ...], ...]}``: one
  ``Storage.commit`` call. ``{"$invalid": true}`` in a write is a value the
  storage port refuses (Pi's ``1n``).
- ``{"do": "read", "read": ...}``: ``conversation``, ``entry``, ``task``,
  ``submission``,
  ``document`` (with ``at``) or ``findDocument`` (with ``address``, ``at``),
  or ``{"read": "mint"}``.
- ``{"do": "edit", "file", "edit": "append" | "write", "hex"}`` and
  ``{"do": "edit", "file", "edit": "cut-last-line"}`` (drop the second half
  of the last line and its newline, as the batch case's ``tornAt``) and
  ``{"do": "edit", "file", "edit": "duplicate"}`` (append the file to
  itself), ``{"do": "edit", "file", "edit": "insert-unconfirmed"}`` (the
  record Pi's "confirmed record after an unconfirmed" case puts between the
  first two lines) and ``{"do": "edit", "file", "edit": "drop-value"}``
  (remove ``payload.content.value`` of a one-line document sidecar): raw
  changes of the directory between instances.
- ``{"do": "files"}``: the directory's files and bytes.
- ``{"do": "close"}``.

Print as JSON for the Node driver.
"""

from __future__ import annotations

import json
import sys
from typing import Any

ROOT = 1


def pending(id: int, phase: str = "ready") -> dict[str, Any]:
    return {
        "id": id,
        "conversationId": ROOT,
        "kind": "test.task",
        "version": 1,
        "input": None,
        "state": {"status": "pending", "checkpoint": {"phase": phase}},
        "background": False,
        "abortRequested": False,
    }


def terminal(id: int) -> dict[str, Any]:
    return {
        "id": id,
        "conversationId": ROOT,
        "kind": "test.task",
        "version": 1,
        "input": None,
        "state": {
            "status": "terminal",
            "outcome": {"status": "completed", "result": None},
        },
        "background": False,
        "abortRequested": False,
    }


def task(value: dict[str, Any]) -> dict[str, Any]:
    return {"type": "task", "value": value}


def session(id: int, kind: str = "test.document") -> dict[str, Any]:
    return {"id": id, "kind": kind, "scope": {"kind": "session"}}


def base(value: dict[str, Any], version: Any = 1) -> dict[str, Any]:
    return {"kind": "base", "version": version, "value": value}


def delta(ops: list[Any]) -> dict[str, Any]:
    return {"kind": "delta", "version": 1, "ops": ops}


def create(record: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
    return {"type": "document.create", "record": record, "content": content}


def change(id: int, content: dict[str, Any]) -> dict[str, Any]:
    return {"type": "document.change", "id": id, "content": content}


def retire(id: int) -> dict[str, Any]:
    return {"type": "document.retire", "id": id}


def entry(id: int, kind: str) -> dict[str, Any]:
    return {"type": "entry", "value": {"id": id, "conversationId": ROOT, "kind": kind}}


def commit(*batches: list[dict[str, Any]]) -> dict[str, Any]:
    return {"do": "commit", "batches": list(batches)}


def read(what: str, **arguments: Any) -> dict[str, Any]:
    return {"do": "read", "read": what, **arguments}


def doc(id: int, at: Any = "current") -> dict[str, Any]:
    return read("document", id=id, at=at)


def fail(operation: str, call: int = 0, mode: str = "before") -> dict[str, Any]:
    return {"do": "fail", "fail": {"operation": operation, "call": call, "mode": mode}}


def opened(**options: Any) -> dict[str, Any]:
    return {"do": "open", **options}


ROOT_COMMIT = commit([{"type": "conversation", "value": {"id": ROOT}}])
OPEN = opened()
FILES = {"do": "files"}
CLOSE = {"do": "close"}
CLEAR = {"do": "clear"}


def edit(file: str, kind: str, data: bytes | None = None) -> dict[str, Any]:
    step: dict[str, Any] = {"do": "edit", "file": file, "edit": kind}
    if data is not None:
        step["hex"] = data.hex()
    return step


def publication() -> dict[str, list[dict[str, Any]]]:
    cases: dict[str, list[dict[str, Any]]] = {}
    cases["opens-through-node-adapter"] = [
        OPEN,
        ROOT_COMMIT,
        read("conversation", id=ROOT),
        FILES,
    ]
    cases["publishes-before-reclaiming"] = [
        OPEN,
        ROOT_COMMIT,
        commit([task(pending(2))]),
        commit([create(session(3), base({"count": 0}))]),
        commit([change(3, delta([]))]),
        commit([change(3, base({"count": 1}))]),
        FILES,
        commit([retire(3)]),
        commit([task(terminal(2))]),
        FILES,
        CLOSE,
        OPEN,
        read("task", id=2),
        doc(3),
    ]
    cases["live-task-replacements-by-ordinal"] = [
        OPEN,
        ROOT_COMMIT,
        commit([task(pending(2, "first")), task(pending(2, "second"))]),
        FILES,
        CLOSE,
        OPEN,
        read("task", id=2),
    ]
    cases["complete-plus-torn-unconfirmed-append"] = [
        OPEN,
        ROOT_COMMIT,
        fail("append", 1, "short"),
        commit([task(pending(2, "first")), task(pending(2, "second-" + "x" * 512))]),
        FILES,
        CLOSE,
        OPEN,
        read("task", id=2),
        FILES,
    ]
    cases["join-failure-after-preparation"] = [
        OPEN,
        {"do": "fail", "fail": {"operation": "join"}},
        commit(
            [{"type": "conversation", "value": {"id": 100}}],
            [
                create(
                    {"id": 101, "kind": "state", "scope": {"kind": "session"}},
                    base({}),
                )
            ],
        ),
        read("conversation", id=100),
        CLOSE,
        OPEN,
        read("conversation", id=100),
        FILES,
    ]
    cases["preparation-failure-usable"] = [
        OPEN,
        ROOT_COMMIT,
        CLEAR,
        commit(
            [
                {
                    "type": "entry",
                    "value": {
                        "id": 2,
                        "conversationId": ROOT,
                        "kind": "bad",
                        "data": {"$invalid": True},
                    },
                }
            ]
        ),
        read("entry", id=2),
        commit([entry(2, "good")]),
        FILES,
    ]
    for call, mode in [
        (1, "before"),
        (1, "after"),
        (1, "short"),
        (2, "before"),
        (2, "after"),
        (3, "before"),
        (3, "short"),
        (3, "after"),
    ]:
        cases[f"append-{call}-{mode}"] = [
            OPEN,
            ROOT_COMMIT,
            fail("append", call, mode),
            commit(
                [
                    create(session(2, "first"), base({"text": "α"})),
                    create(session(3, "second"), base({"text": "β"})),
                ]
            ),
            doc(2),
            FILES,
            CLOSE,
            OPEN,
            doc(2),
            doc(3),
            FILES,
        ]
    for call, mode in [(1, "before"), (1, "after"), (2, "before"), (2, "after")]:
        cases[f"flush-{call}-{mode}"] = [
            opened(fsync=True),
            ROOT_COMMIT,
            fail("flush", call, mode),
            commit(
                [
                    create(session(2, "flush.first"), base({})),
                    create(session(3, "flush.second"), base({})),
                ]
            ),
            FILES,
            CLOSE,
            OPEN,
            doc(2),
            doc(3),
        ]
    for fsync in (False, True):
        cases[f"flush-order-{'fsync' if fsync else 'plain'}"] = [
            opened(fsync=fsync),
            ROOT_COMMIT,
            CLEAR,
            commit(
                [
                    create(session(3, "second"), base({})),
                    create(session(2, "first"), base({})),
                ]
            ),
            CLEAR,
            commit([change(2, base({"checkpoint": True}))]),
            CLEAR,
            commit([entry(4, "main-only")]),
            commit([task(pending(5))]),
            CLEAR,
            commit([task(terminal(5))]),
            FILES,
        ]
    return cases


def reclamation() -> dict[str, list[dict[str, Any]]]:
    cases: dict[str, list[dict[str, Any]]] = {}
    for operation, mode in [
        ("write", "before"),
        ("write", "short"),
        ("write", "after"),
        ("rename", "before"),
        ("rename", "after"),
    ]:
        cases[f"reclaim-{operation}-{mode}"] = [
            OPEN,
            ROOT_COMMIT,
            commit([create(session(2), base({"count": 0}))]),
            commit([change(2, delta([["s", ["count"], 1]]))]),
            fail(operation, 1, mode),
            commit([change(2, base({"count": 2}))]),
            doc(2),
            FILES,
            CLOSE,
            OPEN,
            doc(2),
            FILES,
        ]
    for mode in ("before", "after"):
        cases[f"retirement-remove-{mode}"] = [
            OPEN,
            ROOT_COMMIT,
            commit(
                [
                    task(pending(2)),
                    create(
                        {
                            "id": 3,
                            "kind": "task.document",
                            "scope": {"kind": "task", "taskId": 2},
                        },
                        base({"count": 1}),
                    ),
                ]
            ),
            fail("remove", 1, mode),
            commit([retire(3)]),
            doc(3),
            FILES,
            CLOSE,
            OPEN,
            doc(3),
            read("task", id=2),
            FILES,
        ]
    for mode in ("before", "after"):
        cases[f"authorizing-flush-{mode}"] = [
            opened(fsync=True),
            ROOT_COMMIT,
            commit([create(session(2), base({"count": 0}))]),
            fail("flush", 2, mode),
            commit([change(2, base({"count": 2}))]),
            doc(2),
            FILES,
            CLOSE,
            opened(fsync=True, fail={"operation": "flush", "call": 1, "mode": mode}),
            doc(2),
            FILES,
            CLOSE,
            opened(fsync=True),
            doc(2),
            FILES,
        ]
    for mode in ("before", "after"):
        cases[f"reclaim-temporary-flush-{mode}"] = [
            opened(fsync=True),
            ROOT_COMMIT,
            commit([create(session(2), base({"count": 0}))]),
            fail("flush", 3, mode),
            commit([change(2, base({"count": 2}))]),
            CLEAR,
            commit([change(2, delta([["s", ["count"], 3]]))]),
            FILES,
            CLOSE,
            opened(fsync=True),
            doc(2),
            FILES,
        ]
    for mode in ("before", "after"):
        cases[f"terminal-task-remove-{mode}"] = [
            OPEN,
            ROOT_COMMIT,
            commit([task(pending(2))]),
            fail("remove", 1, mode),
            commit([task(terminal(2))]),
            read("task", id=2),
            FILES,
            CLOSE,
            OPEN,
            read("task", id=2),
            FILES,
        ]
    cases["later-deltas-in-replacement"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(session(2), base({"count": 0}))]),
        commit([change(2, base({"count": 10}))]),
        commit([change(2, delta([["s", ["count"], 11]]))]),
        FILES,
        CLOSE,
        OPEN,
        doc(2),
    ]
    rewindable = {
        "id": 2,
        "kind": "rewindable",
        "scope": {"kind": "conversation", "conversationId": ROOT},
        "history": "rewindable",
        "fork": "asOf",
    }
    cases["rewindable-history-never-reclaimed"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(rewindable, base({"count": 0}))]),
        commit([change(2, delta([["s", ["count"], 1]]))]),
        commit([change(2, base({"count": 2}))]),
        commit([retire(2)]),
        FILES,
        CLOSE,
        OPEN,
        doc(2, 2),
        doc(2, 3),
        doc(2),
        FILES,
    ]
    latest = {
        "id": 4,
        "kind": "latest",
        "scope": {"kind": "conversation", "conversationId": ROOT},
        "history": "latest",
        "fork": "current",
    }
    session_address = {"kind": "session", "scope": {"kind": "session"}}
    cases["retired-sidecars-reclaimed"] = [
        OPEN,
        ROOT_COMMIT,
        commit(
            [
                task(pending(2)),
                create(session(3, "session"), base({})),
                create(latest, base({})),
                create(
                    {"id": 5, "kind": "task", "scope": {"kind": "task", "taskId": 2}},
                    base({}),
                ),
            ]
        ),
        commit([retire(3), retire(4), retire(5), task(terminal(2))]),
        FILES,
        CLOSE,
        OPEN,
        read("task", id=2),
        doc(3),
        doc(4),
        doc(5),
        read("findDocument", address=session_address, at=2),
        read("findDocument", address=session_address, at=3),
    ]
    return cases


def recovery() -> dict[str, list[dict[str, Any]]]:
    cases: dict[str, list[dict[str, Any]]] = {}
    torn = '{"text":"€'.encode()[:-1]
    cases["torn-utf8-tails"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(session(2), base({"text": "kept"}))]),
        CLOSE,
        edit("doc-2.jsonl", "append", torn),
        edit("main.jsonl", "append", torn),
        FILES,
        OPEN,
        FILES,
        commit([change(2, delta([]))]),
        FILES,
    ]
    stale = {
        "format": 1,
        "type": "record",
        "seq": 4,
        "ordinal": 0,
        "payload": {"type": "task", "value": pending(2, "stale")},
    }
    cases["unconfirmed-tail-without-resurrection"] = [
        OPEN,
        ROOT_COMMIT,
        commit([task(pending(2))]),
        commit([task(terminal(2))]),
        FILES,
        CLOSE,
        edit(
            "task-2.jsonl",
            "append",
            (
                json.dumps(stale, separators=(",", ":"), ensure_ascii=False) + "\n"
            ).encode(),
        ),
        OPEN,
        FILES,
        read("task", id=2),
        read("mint"),
        commit([{"type": "conversation", "value": {"id": 3}}]),
    ]
    cases["missing-confirmed-record"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(session(2), base({}))]),
        CLOSE,
        edit("doc-2.jsonl", "write", b""),
        OPEN,
        FILES,
    ]
    cases["confirmed-after-unconfirmed"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(session(2), base({"count": 0}))]),
        commit([change(2, delta([["s", ["count"], 1]]))]),
        CLOSE,
        edit("doc-2.jsonl", "insert-unconfirmed"),
        OPEN,
        FILES,
    ]
    cases["non-increasing-sequence"] = [
        OPEN,
        ROOT_COMMIT,
        CLOSE,
        edit("main.jsonl", "duplicate"),
        OPEN,
        FILES,
    ]
    cases["invalid-document-content"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(session(2), base({}))]),
        CLOSE,
        edit("doc-2.jsonl", "drop-value"),
        OPEN,
        FILES,
    ]
    cases["malformed-main-line"] = [
        OPEN,
        ROOT_COMMIT,
        CLOSE,
        edit("main.jsonl", "append", b"{bad}\n"),
        OPEN,
        FILES,
    ]
    cases["malformed-sidecar-line"] = [
        OPEN,
        ROOT_COMMIT,
        CLOSE,
        edit("doc-99.jsonl", "write", b"{bad}\n"),
        OPEN,
        FILES,
    ]
    source = {
        "id": 3,
        "kind": "notes",
        "scope": {"kind": "conversation", "conversationId": ROOT},
        "history": "rewindable",
        "fork": "asOf",
    }
    copied = {**source, "id": 4, "scope": {"kind": "conversation", "conversationId": 5}}
    cases["submission-and-copy"] = [
        OPEN,
        ROOT_COMMIT,
        commit(
            [
                {
                    "type": "submission",
                    "value": {
                        "id": 2,
                        "conversationId": ROOT,
                        "type": "input",
                        "status": "queued",
                        "requestId": "request-1",
                    },
                },
                create(source, base({"n": 0})),
            ]
        ),
        commit([change(3, delta([["s", ["n"], 1]]))]),
        commit(
            [{"type": "conversation", "value": {"id": 5}}],
            [{"type": "document.copy", "record": copied, "source": {"id": 3, "at": 2}}],
        ),
        FILES,
        CLOSE,
        OPEN,
        read("submission", id=2),
        doc(4),
        doc(3),
        FILES,
    ]
    entries = [3, 4, 5]
    cases["batch-markers-one-write"] = [
        OPEN,
        ROOT_COMMIT,
        commit([create(session(2), base({"n": 0}))]),
        CLEAR,
        commit(
            *[
                [entry(id, "note"), change(2, delta([["s", ["n"], index + 1]]))]
                for index, id in enumerate(entries)
            ]
        ),
        read("entry", id=5),
        FILES,
        CLOSE,
        edit("main.jsonl", "cut-last-line"),
        OPEN,
        FILES,
        read("entry", id=3),
        read("entry", id=4),
        read("entry", id=5),
        doc(2),
        commit([change(2, delta([["s", ["n"], 9]]))]),
        CLOSE,
        OPEN,
        doc(2),
        FILES,
    ]
    return cases


def _line(value: Any) -> bytes:
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


def _marker(*writes: Any) -> bytes:
    return _line({"format": 1, "type": "commit", "seq": 2, "writes": list(writes)})


def _record(payload: Any, seq: int = 2) -> bytes:
    return _line(
        {"format": 1, "type": "record", "seq": seq, "ordinal": 0, "payload": payload}
    )


# One complete corrupt line per message of Pi's parseMainMarker,
# validateMainOperation, parseSidecarRecord and validateDocumentContent
# (and the strict UTF-8 decoder), each opened after the root commit.
CORRUPT_LINES: dict[str, tuple[str, bytes]] = {
    "marker-format": (
        "main.jsonl",
        _line({"format": 2, "type": "commit", "seq": 2, "writes": []}),
    ),
    "marker-writes": (
        "main.jsonl",
        _line({"format": 1, "type": "commit", "seq": 2, "writes": {}}),
    ),
    "write-shape": ("main.jsonl", _marker(1)),
    "conversation-write": (
        "main.jsonl",
        _marker({"type": "conversation", "value": {}}),
    ),
    "submission-write": ("main.jsonl", _marker({"type": "submission", "value": []})),
    "entry-write": ("main.jsonl", _marker({"type": "entry", "value": {"id": "3"}})),
    "terminal-task-write": (
        "main.jsonl",
        _marker({"type": "task", "value": {"id": 3, "state": {"status": "pending"}}}),
    ),
    "document-retirement": (
        "main.jsonl",
        _marker({"type": "document.retire", "id": 0.5}),
    ),
    "task-sidecar-write": (
        "main.jsonl",
        _marker({"type": "task.sidecar", "id": 3, "ordinal": -1}),
    ),
    "document-creation": (
        "main.jsonl",
        _marker({"type": "document.create", "record": {"id": 3}, "ordinal": -1}),
    ),
    "document-change": ("main.jsonl", _marker({"type": "document.change", "id": 3})),
    "unknown-write": ("main.jsonl", _marker({"type": "document.copy", "id": 3})),
    "main-utf8": ("main.jsonl", b'{"text":"\xff"}\n'),
    "record-sequence": ("doc-3.jsonl", _record({"type": "task"}, seq=0)),
    "record-payload": ("doc-3.jsonl", _record([])),
    "live-task-record": (
        "task-3.jsonl",
        _record({"type": "task", "value": {"id": 3, "state": {"status": "terminal"}}}),
    ),
    "document-record": (
        "doc-3.jsonl",
        _record({"type": "document", "id": "3", "content": base({})}),
    ),
    "document-content": (
        "doc-3.jsonl",
        _record(
            {"type": "document", "id": 3, "content": {"kind": "delta", "version": 1}}
        ),
    ),
    "document-content-version": (
        "doc-3.jsonl",
        _record({"type": "document", "id": 3, "content": base({}, version=0)}),
    ),
    "unknown-record": ("doc-3.jsonl", _record({"type": "other"})),
    "sidecar-utf8": ("doc-3.jsonl", b'{"text":"\xc3"}\n'),
}


def corruption() -> dict[str, list[dict[str, Any]]]:
    return {
        f"corrupt-{name}": [
            OPEN,
            ROOT_COMMIT,
            CLOSE,
            edit(file, "append", line),
            OPEN,
            FILES,
        ]
        for name, (file, line) in CORRUPT_LINES.items()
    }


def task_histories() -> dict[str, list[dict[str, Any]]]:
    """Decision 16: a task written live, terminal and live again."""

    live, done = task(pending(2, "live")), task(terminal(2))
    again = task(pending(2, "again"))
    return {
        "task-live-terminal-live-one-call": [
            OPEN,
            ROOT_COMMIT,
            CLEAR,
            commit([live], [done], [again]),
            read("task", id=2),
            FILES,
            CLOSE,
            OPEN,
            read("task", id=2),
            FILES,
        ],
        "task-live-terminal-live-three-calls": [
            OPEN,
            ROOT_COMMIT,
            commit([live]),
            commit([done]),
            CLEAR,
            commit([again]),
            FILES,
            CLOSE,
            OPEN,
            read("task", id=2),
            FILES,
        ],
        "task-terminal-then-live-one-call": [
            OPEN,
            ROOT_COMMIT,
            commit([live]),
            CLEAR,
            commit([done], [again]),
            FILES,
            CLOSE,
            OPEN,
            read("task", id=2),
            FILES,
        ],
    }


# Decision 3: owned values outside the shared subset. Python's json writes
# them as native does, so the Node driver reads the nearest JavaScript value.
OUTSIDE_SUBSET = {
    "data": [
        1.0,
        -0.0,
        1e21,
        1000000000000000128,
        "🌱",
        "🌱",
        {"z": 0, "2": {}, "1": []},
    ]
}


def native_values() -> dict[str, list[dict[str, Any]]]:
    return {
        "values-outside-shared-subset": [
            OPEN,
            ROOT_COMMIT,
            commit([create(session(2), base(OUTSIDE_SUBSET))]),
            commit([change(2, delta([["s", ["data", 0], 2.0]]))]),
            FILES,
            CLOSE,
            OPEN,
            doc(2),
            FILES,
        ],
        "document-version-not-safe-integer": [
            OPEN,
            ROOT_COMMIT,
            commit([create(session(2), base({"n": 1}, version=0.5))]),
            FILES,
            CLOSE,
            OPEN,
            doc(2),
            FILES,
        ],
    }


def cases() -> dict[str, list[dict[str, Any]]]:
    return {
        **publication(),
        **reclamation(),
        **recovery(),
        **corruption(),
        **task_histories(),
        **native_values(),
    }


# The cases whose files and reads compare through decision 3's mask.
VALUE_CASES = frozenset(native_values())


if __name__ == "__main__":
    json.dump(cases(), sys.stdout)
