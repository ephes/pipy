"""DE22d: ``pi.generation`` version 2 and stored version 1 records.

Pi 1.5.0 ``GenerationTask`` is version 2 and migrates a version 1 record
unchanged. Native does the same: a version 1 record runs on under the
version 2 definition, its frames keep ``definition_version`` 1, and the
readers of stored generations (tool rounds, completed projection,
inspection) accept both versions.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import replace

import pytest
from generation_support import admit, definition, seed
from test_tool_boundaries import isolated, run_idle
from test_tool_execution import KeyedTool

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable import generation as generation_module
from pipy_harness.native.durable.generation_tasks import GENERATION_VERSION
from pipy_harness.native.durable.inspection import inspect_task
from pipy_harness.native.durable.inspection_values import InspectionSupport
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.tools.base import ToolExecutionResult


@contextmanager
def version_one(monkeypatch):
    """Build and run generations as a version 1 Harness wrote them."""
    with monkeypatch.context() as patched:
        patched.setattr(generation_module, "GENERATION_VERSION", 1)
        yield


def frame_versions(session, conversation) -> list[int]:
    """``definition_version`` of each stored answer's receipt, in order."""
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return [
        entry.to_tree()["data"]["receipt"]["definition_version"]
        for entry in sorted(found, key=lambda entry: entry.id)
        if entry.to_tree()["kind"] == "pi.assistant"
    ]


def record_of(scheduler, task_id):
    return next(r.to_tree() for r in scheduler.inspect() if r.id == task_id)


def test_the_current_generation_is_version_2():
    assert GENERATION_VERSION == 2


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_pending_version_1_generation_migrates_and_completes(
    tmp_path, monkeypatch, backend
):
    isolated(monkeypatch, tmp_path)
    from generation_support import Wire

    wire = Wire()
    with version_one(monkeypatch):
        old = definition(tmp_path, wire)
    assert old.version == 1
    current = definition(tmp_path, wire)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "g.sqlite"), mode="create")
    )
    try:
        with version_one(monkeypatch):
            conversation, _, task = admit(session, old, seed(tmp_path))
        stored = session.commit(lambda tx: tx.task(task)).to_tree()
        assert stored["version"] == 1
        assert stored["state"]["checkpoint"]["definition_version"] == 1
        scheduler = TaskScheduler(session, [current])
        opened, woken = scheduler.open, []

        def open_and_wake():
            opened()
            woken.append(scheduler.wake())

        scheduler.open = open_and_wake  # type: ignore[method-assign]
        run_idle(session, [], scheduler)
        # The host sees the migrating record as work, as reservation does.
        assert woken == [{"active": True}]
        record = record_of(scheduler, task)
        assert record["version"] == 2
        assert record["state"]["outcome"]["status"] == "completed", record
        # The answer's receipt is a frame the version 2 Harness wrote.
        assert frame_versions(session, conversation) == [2]
    finally:
        session.close(timeout=10)


class BlockingTool(KeyedTool):
    """Blocks its first call until released, so a close cuts the round."""

    def __init__(self, name, calls):
        super().__init__(name, calls)
        self.entered = threading.Event()
        self.release = threading.Event()

    def invoke(self, request, context):
        if not self.entered.is_set():
            self.entered.set()
            self.release.wait(10)
        return ToolExecutionResult(
            request.tool_request_id,
            "actual:" + request.tool_name,
            provider_correlation_id=request.provider_correlation_id,
            details={},
            structured_content=None,
        )


def test_a_version_1_round_cut_by_close_continues_under_version_2(
    tmp_path, monkeypatch
):
    """The waiting version 1 parent keeps its tool round across the upgrade.

    The tool child settles under the version 2 Harness, the parent's
    version 1 ``tools`` frame is read after its migration, and the next
    request and answer are written as version 2 frames.
    """

    from test_tool_boundaries import MultiRound

    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "g.sqlite")
    calls: list[object] = []
    tool = BlockingTool("read", calls)
    tools = define_tool_task(
        {"read": ToolRegistration(tool, "fixture", "1")}, workspace_root=tmp_path
    )
    wire = MultiRound((("read",), ()))
    with version_one(monkeypatch):
        old = definition(tmp_path, wire)
        session = Session(open_sqlite_storage(path, mode="create"))
        try:
            snapshot = snapshot_provider_request(
                replace(seed(tmp_path).request, available_tools=(tool.definition,))
            )
            conversation, _, task = admit(session, old, snapshot)
            scheduler = TaskScheduler(session, [old, tools])
            scheduler.open()
            scheduler.resume()
            assert tool.entered.wait(10)
            parent = session.commit(lambda tx: tx.task(task)).to_tree()
            assert parent["version"] == 1
            assert parent["state"]["status"] == "waiting"
            assert parent["state"]["checkpoint"]["definition_version"] == 1
        finally:
            closing = threading.Thread(target=session.close, kwargs={"timeout": 10})
            closing.start()
            tool.release.set()
            closing.join(20)

    current = definition(tmp_path, wire)
    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        support = InspectionSupport((current, tools))
        waiting = inspect_task(session, task, support=support)
        # A waiting version 1 generation is not refused as a version mismatch.
        assert waiting.reason != "definition_version_mismatch", waiting
        scheduler = run_idle(session, [current, tools])
        record = record_of(scheduler, task)
        assert record["version"] == 2
        assert record["state"]["outcome"]["status"] == "completed", record
        assert len(wire.calls) == 2
        # The first answer keeps the version 1 receipt it was stored with.
        assert frame_versions(session, conversation) == [1, 2]
        # Completed history and inspection read both versions.
        terminal = inspect_task(session, task, support=support)
        assert terminal.compatibility == "terminal_readonly", terminal
    finally:
        session.close(timeout=10)


def test_inspection_reports_a_version_1_generation_as_supported(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    from generation_support import Wire

    wire = Wire()
    with version_one(monkeypatch):
        old = definition(tmp_path, wire)
    current = definition(tmp_path, wire)
    session = Session(MemoryStorage())
    try:
        with version_one(monkeypatch):
            _, _, task = admit(session, old, seed(tmp_path))
        report = inspect_task(session, task, support=InspectionSupport((current,)))
        # The identity migration always applies: the record runs as version 2.
        assert (report.compatibility, report.reason) == ("supported", None), report
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_newer_frame_in_a_version_1_record_is_refused(tmp_path, monkeypatch, backend):
    """A version 1 record never holds a version 2 frame: readers refuse it."""
    isolated(monkeypatch, tmp_path)
    from generation_support import Wire

    wire = Wire()
    with version_one(monkeypatch):
        old = definition(tmp_path, wire)
    current = definition(tmp_path, wire)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "g.sqlite"), mode="create")
    )
    try:
        # Created by the version 1 definition, its frame written as version 2.
        _, _, task = admit(session, old, seed(tmp_path))
        stored = session.commit(lambda tx: tx.task(task)).to_tree()
        assert stored["version"] == 1
        assert stored["state"]["checkpoint"]["definition_version"] == 2
        report = inspect_task(session, task, support=InspectionSupport((current,)))
        assert report.compatibility == "unsupported", report
        scheduler = run_idle(session, [current])
        record = record_of(scheduler, task)
        # Not migrated, so it never runs: no request, still version 1.
        assert (record["version"], record["state"]["status"]) == (1, "pending")
        assert wire.calls == []
    finally:
        session.close(timeout=10)


def test_inspection_refuses_a_host_generation_migration(tmp_path, monkeypatch):
    """Only native's own handler migrates a generation, in the scheduler and
    in inspection alike."""
    isolated(monkeypatch, tmp_path)
    from generation_support import Wire

    from pipy_harness.native.durable.tasks import define_task

    wire = Wire()
    with version_one(monkeypatch):
        old = definition(tmp_path, wire)
    native = definition(tmp_path, wire)
    hosted = define_task(
        native.name,
        native.version,
        native.initial,
        dict(native.phases),
        native.abort,
        support=native.support,
        migrate=lambda input, checkpoint, version: {
            "input": input,
            "checkpoint": checkpoint,
        },
    )
    session = Session(MemoryStorage())
    try:
        with version_one(monkeypatch):
            _, _, task = admit(session, old, seed(tmp_path))
        report = inspect_task(session, task, support=InspectionSupport((hosted,)))
        assert (report.compatibility, report.reason) == (
            "unsupported",
            "definition_version_mismatch",
        ), report
    finally:
        session.close(timeout=10)
