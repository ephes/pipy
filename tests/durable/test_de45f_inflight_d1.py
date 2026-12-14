"""DE45f: abort, observer failure and close while a storage call is in flight, under D1.

The bridge (``2026-11-03-durable-release-1.5-bridge.md``, deviation D1; U14,
U17) keeps the Session line held through storage. These checks hold one
commit inside its storage call, queue a second job behind it and then cancel
the queued job, fail an observer or close the Session, on Memory and SQLite.
The stored prefix after the cut (reopened for SQLite) must equal exactly the
commits that resolved, and each of them was published once, in seq order.
The bridge's U14 (invocation-bound submit behind a held abort mark) and U17
(close drains an admitted commit) stay with DE16:
``test_conversation_handles.py`` and ``test_session_batch_writer.py``.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session import (
    CancelLatch,
    SessionClosedError,
    SessionFailed,
)
from pipy_harness.native.durable.session_core import (
    CommitCallback,
    CommitCancelled,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import ConversationQuery

WAIT = 10


class Held:
    """A storage whose next commit call blocks until released (after its entry)."""

    def __init__(self, raw: Any) -> None:
        self.raw = raw
        self.entered = threading.Event()
        self.release = threading.Event()
        self.hold = False
        commit = raw.commit

        def held(batches: Any, receive: Any) -> Any:
            if self.hold:
                self.hold = False
                self.entered.set()
                assert self.release.wait(WAIT)
            return commit(batches, receive)

        raw.commit = held  # type: ignore[method-assign]


def storage(backend: str, path: Path) -> Any:
    if backend == "memory":
        raw = MemoryStorage()
        raw.close = lambda: None  # type: ignore[method-assign]  # outlives the Session
        return raw
    return open_sqlite_storage(str(path), mode="create", durability="normal")


def stored_conversations(backend: str, raw: Any, path: Path) -> list[int]:
    if backend == "memory":
        reader = raw
    else:
        reader = open_sqlite_storage(str(path), mode="open")
    try:
        return sorted(
            c.id for c in reader.scan_conversations(ConversationQuery({}), 100).items
        )
    finally:
        if backend != "memory":
            reader.close()


def create(session: Session, **kwargs: Any) -> int:
    return session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"}).id, **kwargs
    )


def background(target: Any) -> tuple[threading.Thread, dict[str, Any]]:
    out: dict[str, Any] = {}

    def body() -> None:
        try:
            out["value"] = target()
        except BaseException as error:  # noqa: BLE001 - the outcome is the assertion
            out["error"] = error

    thread = threading.Thread(target=body)
    thread.start()
    return thread, out


def queued(session: Session, count: int) -> None:
    """Wait until ``count`` tickets wait on the line."""
    deadline = time.monotonic() + WAIT
    while len(session._owner._queue) < count:
        assert time.monotonic() < deadline, "the job never queued"
        time.sleep(0.001)


def rig(
    backend: str, tmp_path: Path
) -> tuple[Session, Held, Path, list[int], list[Any]]:
    path = tmp_path / "store.sqlite"
    held = Held(storage(backend, path))
    reports: list[Any] = []
    session = Session(held.raw, on_report=reports.append)
    published: list[int] = []
    session.observe_commits(CommitCallback(lambda p: published.append(p.seq)))
    return session, held, path, published, reports


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_job_cancelled_while_an_earlier_commit_is_stored_never_starts(
    backend, tmp_path
):
    session, held, path, published, reports = rig(backend, tmp_path)
    held.hold = True
    first, first_out = background(lambda: create(session))
    assert held.entered.wait(WAIT)
    latch = CancelLatch()
    second, second_out = background(lambda: create(session, cancel=latch.view()))
    queued(session, 1)
    latch.cancel()
    held.release.set()
    first.join(WAIT)
    second.join(WAIT)
    assert isinstance(second_out.get("error"), CommitCancelled)
    assert "error" not in first_out
    session.close(timeout=WAIT)
    # Cancellation is checked when the job starts: nothing of it was stored.
    assert stored_conversations(backend, held.raw, path) == [first_out["value"]]
    assert len(published) == 1


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_failing_host_observer_during_a_held_call_is_contained(backend, tmp_path):
    session, held, path, published, reports = rig(backend, tmp_path)

    def failing(_publication: Any) -> None:
        raise RuntimeError("observer failure")

    session.observe_commits(CommitCallback(failing))
    held.hold = True
    first, first_out = background(lambda: create(session))
    assert held.entered.wait(WAIT)
    second, second_out = background(lambda: create(session))
    queued(session, 1)
    held.release.set()
    first.join(WAIT)
    second.join(WAIT)
    assert "error" not in first_out and "error" not in second_out
    assert session.failure is None
    assert reports
    session.close(timeout=WAIT)
    ids = [first_out["value"], second_out["value"]]
    assert stored_conversations(backend, held.raw, path) == sorted(ids)
    assert published == sorted(published) and len(published) == 2


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_failing_internal_listener_fails_the_queued_job_and_keeps_the_prefix(
    backend, tmp_path
):
    session, held, path, published, reports = rig(backend, tmp_path)

    def failing(_publication: Any) -> None:
        raise RuntimeError("internal listener failure")

    session._follow_commits(failing)
    held.hold = True
    first, first_out = background(lambda: create(session))
    assert held.entered.wait(WAIT)
    second, second_out = background(lambda: create(session))
    queued(session, 1)
    held.release.set()
    first.join(WAIT)
    second.join(WAIT)
    # The durable commit resolves; the queued job never reaches storage.
    assert "error" not in first_out
    assert isinstance(second_out.get("error"), SessionFailed)
    assert session.failure is not None
    session.close(timeout=WAIT)
    assert stored_conversations(backend, held.raw, path) == [first_out["value"]]


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_close_during_a_held_call_stores_and_publishes_admitted_work(backend, tmp_path):
    session, held, path, published, reports = rig(backend, tmp_path)
    held.hold = True
    first, first_out = background(lambda: create(session))
    assert held.entered.wait(WAIT)
    second, second_out = background(lambda: create(session))
    queued(session, 1)
    closer, closer_out = background(lambda: session.close(timeout=WAIT))
    deadline = time.monotonic() + WAIT
    while not session._owner._line_sealed:
        assert time.monotonic() < deadline
        time.sleep(0.001)
    # A job arriving after close began is refused at once.
    with pytest.raises(SessionClosedError):
        create(session)
    held.release.set()
    for thread in (first, second, closer):
        thread.join(WAIT)
    assert "error" not in closer_out
    assert "error" not in first_out
    resolved = [first_out["value"]]
    if "value" in second_out:
        resolved.append(second_out["value"])
    else:
        assert isinstance(second_out["error"], SessionClosedError)
    # Exactly the commits that resolved are stored, each published once.
    assert stored_conversations(backend, held.raw, path) == sorted(resolved)
    assert len(published) == len(resolved)
