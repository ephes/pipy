"""Pi 1.5 deferred commits across a crash and clean closes on the native Session.

The Pi capture in ``tests/fixtures/durable/deferred-progress-reopen.expected.json``
comes from ``scripts/durable_reference/cases/deferred-progress-reopen.mts`` on
Node SQLite with a manual clock and manual timers. Both sides hold deferred
appends to a latest, initial-fork conversation document, then store them
through a reading commit and the deadline, lose one to a crash (a failed
Session) and store one at a clean close. SQLite reopens its file; Memory
keeps its last committed image. A deferred commit writing two documents is
the one declared difference: Pi holds each document, native stores it at
once (coordinator decision, 2026-12-01, ``docs/durable-deferred-progress.md``).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, cast

import pytest

from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import DocumentId
from pipy_harness.native.durable.session_core import (
    DEFERRED,
    CommitCallback,
    CommitPublication,
    DeferredPersistence,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/deferred-progress-reopen.expected.json"
)

TEXT = define_doc(
    "test.deferred.text",
    1,
    "conversation",
    lambda: {"text": ""},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)


def labels(publication: CommitPublication) -> list[str]:
    """A sorted, ID-free label per change, as the Pi driver writes them."""
    out = []
    for change in publication.changes:
        kind = getattr(change, "kind", None)
        if kind in ("change", "retire"):
            value = getattr(change, "value", None)
            text = "" if value is None else value.thaw().get("text", "")
            out.append(f"{kind}:{text}")
        else:
            out.append(cast(Any, change).to_tree()["type"])
    return sorted(out)


class Host:
    """One Session over the store, with a manual clock and manual timers."""

    def __init__(self, store: Any, now: list[float]) -> None:
        self.store = store
        self.timers: list[dict[str, Any]] = []
        # Retention keeps documents: these timers are the held changes'.
        self.session = Session(
            store,
            now=lambda: now[0],
            set_timer=self.set_timer,
            document_retention_ms=float("inf"),
        )
        self.published: list[list[str]] = []
        self.session.observe_commits(
            CommitCallback(lambda p: self.published.append(labels(p)))
        )

    def set_timer(self, callback, delay):
        timer = {"callback": callback, "delay": delay, "off": False}
        self.timers.append(timer)

        def disarm():
            timer["off"] = True

        return disarm

    def armed(self) -> list[float]:
        return [t["delay"] for t in self.timers if not t["off"]]

    def fire(self) -> None:
        for timer in list(self.timers):
            if not timer["off"]:
                timer["off"] = True
                timer["callback"]()


class Store:
    """Memory's retained committed image, or the SQLite file reopened."""

    def __init__(self, backend: str, tmp_path: Path, monkeypatch) -> None:
        self.backend = backend
        self.path = str(tmp_path / "store.sqlite")
        self.memory = MemoryStorage()
        monkeypatch.setattr(self.memory, "close", lambda: None)
        self.opened = 0

    def open(self) -> Any:
        self.opened += 1
        if self.backend == "memory":
            return self.memory
        return open_sqlite_storage(
            self.path, mode="open" if self.opened > 1 else "create"
        )


def append(host: Host, cid: int, text: str, persistence=DEFERRED) -> None:
    def change(tx):
        tx.doc(TEXT, conversation_id=cid)["text"] += text

    host.session.commit(change, persistence=persistence)


def create(host: Host, cid: int) -> None:
    host.session.commit(lambda tx: tx.doc(TEXT, conversation_id=cid))


def run(store: Store) -> dict[str, Any]:
    now = [1000.0]
    result: dict[str, Any] = {}
    host = Host(store.open(), now)
    ids = {
        name: host.session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        for name in ("a", "b")
    }
    for cid in ids.values():
        create(host, cid)

    def current(h: Host, cid: int) -> Any:
        found = h.session.snapshot(TEXT, conversation_id=cid)
        assert found is not None
        return found

    records = {name: current(host, cid).record.id for name, cid in ids.items()}

    def memory(h: Host) -> dict[str, str]:
        return {
            name: cast(Any, current(h, cid).value.thaw())["text"]
            for name, cid in ids.items()
        }

    def stored(h: Host) -> dict[str, str | None]:
        texts: dict[str, str | None] = {}
        for name, record in records.items():
            found = h.store.document(DocumentId(record))
            texts[name] = None if found is None else found.to_tree()["value"]["text"]
        return texts

    def observe(h: Host, start: int) -> dict[str, Any]:
        return {
            "memory": memory(h),
            "stored": stored(h),
            "held": h.session.held_documents,
            "armed": h.armed(),
            "published": h.published[start:],
        }

    start = len(host.published)
    append(host, ids["a"], "a")
    append(host, ids["a"], "b")
    result["held"] = observe(host, start)

    start = len(host.published)
    host.session.commit(lambda tx: tx.append_entry(ids["a"], {"kind": "test.other"}))
    host.session.commit(lambda tx: tx.doc(TEXT, conversation_id=ids["a"]))
    result["unrelated"] = observe(host, start)

    start = len(host.published)

    def derive(tx):
        text = tx.doc(TEXT, conversation_id=ids["a"])["text"]
        tx.append_entry(ids["a"], {"kind": "test.derived", "data": text})

    host.session.commit(derive)
    result["reader"] = observe(host, start)

    now[0] = 1100
    start = len(host.published)
    append(host, ids["a"], "c", DeferredPersistence(400))
    append(host, ids["b"], "x")
    armed = host.armed()
    now[0] = 1500
    host.fire()
    result["deadline"] = {"armedBefore": armed, **observe(host, start)}

    append(host, ids["a"], "d")
    before = {"memory": memory(host), "held": host.session.held_documents}
    host.session.fail(RuntimeError("crash"))
    end = host.session.end
    assert end is not None
    try:
        host.session.close(timeout=10)
    except Exception:  # noqa: BLE001 - the failed Session refuses its close
        pass
    host = Host(store.open(), now)
    result["crash"] = {"before": before, "end": end.kind, "reopened": observe(host, 0)}

    append(host, ids["a"], "e", DeferredPersistence(math.inf))
    before_close = {
        "memory": memory(host),
        "held": host.session.held_documents,
        "armed": host.armed(),
    }
    host.session.close(timeout=10)
    host = Host(store.open(), now)
    result["close"] = {"before": before_close, "reopened": observe(host, 0)}

    start = len(host.published)

    def both(tx):
        tx.doc(TEXT, conversation_id=ids["a"])["text"] += "m"
        tx.doc(TEXT, conversation_id=ids["b"])["text"] += "m"

    host.session.commit(both, persistence=DEFERRED)
    multi = observe(host, start)
    host.session.close(timeout=10)
    host = Host(store.open(), now)
    result["multi"] = {**multi, "reopened": observe(host, 0)}
    host.session.close(timeout=10)
    return result


@pytest.fixture(params=["memory", "sqlite"])
def observed(request, tmp_path, monkeypatch):
    return run(Store(request.param, tmp_path, monkeypatch))


def pi() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text())


def test_held_changes_are_stored_by_a_reader_and_the_deadline(observed):
    expected = pi()
    for stage in ("held", "unrelated", "reader", "deadline"):
        assert observed[stage] == expected[stage], stage


def test_a_crash_loses_the_held_change_and_a_clean_close_stores_it(observed):
    expected = pi()
    assert observed["crash"] == expected["crash"]
    assert observed["close"] == expected["close"]


def test_a_two_document_deferred_commit_is_the_declared_difference(observed):
    expected = pi()["multi"]
    # Pi holds each document: memory moves, Storage and observers do not yet.
    assert expected["held"] == 2 and expected["published"] == []
    assert expected["stored"] == {"a": "abce", "b": "x"}
    # Native stores the whole commit at once with one publication.
    assert observed["multi"] == {
        **expected,
        "stored": expected["memory"],
        "held": 0,
        "armed": [],
        "published": [["change:abcem", "change:xm"]],
    }
    # Both sides find the same values after the next clean close and reopen.
    assert observed["multi"]["reopened"] == expected["reopened"]
