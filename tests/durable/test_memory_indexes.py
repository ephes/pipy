"""Memory keeps its indexes incrementally (DE-memidx), equal to a full rebuild.

The behaviour case pins every index after mixed commits, refusals and rollbacks
against a rebuild from the stored tables and documents. The scaling cases count
work, never wall-clock time: the Python and C calls of one commit and the peak
memory it allocates must not grow with the size of the store.
"""

from __future__ import annotations

import ast
import dis
import sys
import threading
import tracemalloc
from functools import cache, partial
from pathlib import Path
from typing import Any

import pytest
from test_memory_storage import (
    address,
    change_document,
    commit,
    create_document,
    document_query,
    entry,
    ids,
    snapshot,
    submission,
    task,
)

from pipy_harness.native.durable import memory
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.storage import (
    ConversationQuery,
    StorageClosedError,
    StorageWrite,
    SubmissionQuery,
    TaskQuery,
)

CONVERSATION = {"kind": "conversation", "conversationId": 1}
REWINDABLE = {"history": "rewindable", "fork": "initial"}


def rebuild(state: Any) -> dict[str, dict[Any, Any]]:
    """Every derived index, rebuilt from the tables and documents alone."""
    built: dict[str, dict[Any, list[int]]] = {
        name: {} for name in ("owners", "statuses", "entries", "heads", "scopes")
    }
    roles: dict[int, str] = {}
    for kind, table in state.tables.items():
        for id, record in sorted(table.items()):
            roles[id] = kind
            value = record.to_tree()
            if kind == "conversation" and "owner" in value:
                for key in ("conversationId", "taskId"):
                    built["owners"].setdefault((key, value["owner"][key]), []).append(
                        id
                    )
            elif kind == "entry":
                conversation = value["conversationId"]
                built["entries"].setdefault(conversation, []).append(id)
                if "head" in value:
                    built["heads"].setdefault(conversation, []).append(id)
            elif kind in {"task", "submission"}:
                status = (
                    value["status"]
                    if kind == "submission"
                    else value["state"]["status"]
                )
                built["statuses"].setdefault((kind, status), []).append(id)
    addresses: dict[Any, int] = {}
    for id, stored in sorted(state.documents.items()):
        roles[id] = "document"
        record = stored.to_tree()["record"]
        built["scopes"].setdefault(memory._scope_key(record["scope"]), []).append(id)
        if "retiredAt" not in record:
            addresses[memory._address_key(record)] = id
    result: dict[str, dict[Any, Any]] = {
        name: {key: tuple(value) for key, value in index.items()}
        for name, index in built.items()
    }
    result["roles"] = roles
    result["addresses"] = addresses
    result["entry_seqs"] = dict.fromkeys(state.tables["entry"])
    return result


def maintained(state: Any) -> dict[str, dict[Any, Any]]:
    """The indexes the store keeps, in the shape of ``rebuild``."""
    result: dict[str, dict[Any, Any]] = {
        name: {key: tuple(value) for key, value in getattr(state, name).items()}
        for name in ("owners", "statuses", "entries", "heads", "scopes")
    }
    result["roles"] = dict(state.roles)
    result["addresses"] = dict(state.addresses)
    result["entry_seqs"] = dict.fromkeys(state.entry_seqs)
    return result


def check(store: MemoryStorage) -> None:
    assert maintained(store._state) == rebuild(store._state)
    # Every incarnation at an address is a document stored at that address.
    for key, incarnations in store._state.incarnations.items():
        assert incarnations, key
        for id in incarnations:
            record: Any = store._state.documents[id].to_tree()["record"]
            assert memory._address_key(record) == key


def refused(store: MemoryStorage, error: type[BaseException], *writes: Any) -> None:
    before = snapshot(store._state)
    with pytest.raises(error):
        commit(store, *writes)
    assert snapshot(store._state) == before
    check(store)


def test_incremental_indexes_match_a_full_rebuild_after_mixed_commits(monkeypatch):
    store = MemoryStorage()
    steps: list[tuple[Any, ...]] = [
        ({"type": "conversation", "value": {"id": 1}},),
        # Out-of-order ids, heads in two conversations, a task created and
        # moved in one batch, an owned conversation.
        (
            entry(50, head=2),
            entry(40),
            task(3),
            task(7),
            task(7, "running"),
            submission(8, "a"),
            {
                "type": "conversation",
                "value": {"id": 5, "owner": {"conversationId": 1, "taskId": 3}},
            },
        ),
        (entry(45, 5, head=1), entry(60, 5), task(3, "running"), submission(8, "b")),
        (
            task(3, "terminal"),
            submission(9, "b", status="placed", entry=40),
            submission(8, "a", status="placed", entry=50),
            create_document(70),
            create_document(71, scope=CONVERSATION, kind="note", key="k", **REWINDABLE),
            create_document(72, scope={"kind": "task", "taskId": 3}),
        ),
        # A replacement at one address: the old incarnation retires in the
        # batch that creates the new one, the new one listed first.
        (create_document(73), {"type": "document.retire", "id": 70}),
        (change_document(73, {"v": 1}), {"type": "document.retire", "id": 71}),
        (create_document(74, scope=CONVERSATION, kind="note", key="k", **REWINDABLE),),
        (
            task(7, "pending"),
            entry(30, head=3),
            task(11),
            change_document(74, {"v": 2}),
        ),
    ]
    for writes in steps:
        commit(store, *writes)
        check(store)

    # Refusals at every stage leave every table, index and counter as it was.
    refused(store, RuntimeError, task(12), entry(80), entry(80))
    refused(store, RuntimeError, task(3, "pending"), entry(81), create_document(82))
    refused(
        store,
        RuntimeError,
        entry(83, head=1),
        submission(8, "c"),
        {"type": "document.retire", "id": 73},
        create_document(84),
        create_document(85),
    )
    refused(store, RuntimeError, change_document(70, {}), task(7, "terminal"))

    def fault(candidate: Any, counts: Any) -> Any:
        raise MemoryError("late allocation fault")

    with monkeypatch.context() as patch:
        patch.setattr(memory, "_validate_document_candidate", fault)
        refused(
            store,
            MemoryError,
            {
                "type": "conversation",
                "value": {"id": 86, "owner": {"conversationId": 5, "taskId": 7}},
            },
            entry(87, 5, head=4),
            task(7, "terminal"),
            submission(9, "d"),
            create_document(88, scope=CONVERSATION, kind="other", **REWINDABLE),
            {"type": "document.retire", "id": 73},
        )
    original = memory._materialize_current

    def interrupted(*args: Any) -> Any:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(memory, "_materialize_current", interrupted)
        refused(
            store,
            KeyboardInterrupt,
            entry(89, head=5),
            task(3, "pending"),
            create_document(90),
        )
    assert memory._materialize_current is original

    # A refused later batch keeps the earlier one of the same call.
    result = store.commit(
        (
            (StorageWrite(entry(91)), StorageWrite(task(7, "terminal"))),
            (StorageWrite(entry(92)), StorageWrite(entry(92))),
        ),
        lambda index, seq: None,
    )
    assert result.stored == 1 and isinstance(result.refused, RuntimeError)
    check(store)

    assert ids(store.scan_tasks(TaskQuery({"status": "terminal"}), 10)) == [3, 7]
    assert ids(store.scan_tasks(TaskQuery({"status": "pending"}), 10)) == [11]
    assert ids(store.scan_submissions(SubmissionQuery({"status": "placed"}), 10)) == [
        8,
        9,
    ]
    assert store.submission_by_request(1, "a").id == 8
    assert store.submission_by_request(1, "b").id == 9
    assert ids(store.scan_conversations(ConversationQuery({"ownerTaskId": 3}), 10)) == [
        5
    ]
    assert store.find_latest_head_marker(1).id == 50
    assert store.find_latest_head_marker(5).id == 45
    assert ids(store.scan_documents(document_query(), 10)) == [73]
    assert store.find_document(address()).id == 73
    assert store.entry(92) is None and store.entry(91) is not None


# Scaling ---------------------------------------------------------------------


def _filled(size: int) -> MemoryStorage:
    """A store of about ``size`` records: entries, tasks and documents."""
    store = MemoryStorage()
    commit(store, {"type": "conversation", "value": {"id": 1}})
    for id in range(100, 100 + size):
        writes: list[dict[str, Any]] = [entry(id, head=1) if id % 7 == 0 else entry(id)]
        if id % 4 == 0:
            writes = [task(id)]
        elif id % 4 == 1:
            writes = [create_document(id, kind=f"k{id}")]
        commit(store, *writes)
    return store


def _measured(index: int, base: int) -> tuple[dict[str, Any], ...]:
    """One commit touching every index: a new entry, head, task, submission and
    document, a status move of an existing task and a document retirement."""
    id = base + index * 10
    return (
        entry(id, head=1),
        task(id + 1),
        task(104, "running" if index % 2 == 0 else "pending"),
        submission(id + 2, f"r{index}"),
        create_document(id + 3, kind=f"m{id}"),
        {"type": "document.retire", "id": 101 + 4 * index},
    )


def _calls(store: MemoryStorage, writes: tuple[dict[str, Any], ...]) -> int:
    count = 0

    def profile(frame: Any, event: str, arg: Any) -> None:
        nonlocal count
        if event in {"call", "c_call"}:
            count += 1

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        commit(store, *writes)
    finally:
        sys.setprofile(previous)
    return count


def _peak(store: MemoryStorage, writes: tuple[dict[str, Any], ...]) -> int:
    started = not tracemalloc.is_tracing()
    if started:
        tracemalloc.start()
    try:
        current, _ = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        commit(store, *writes)
        return tracemalloc.get_traced_memory()[1] - current
    finally:
        if started:
            tracemalloc.stop()


def _cost(size: int) -> tuple[int, int]:
    """The least calls and peak bytes of four like commits at ``size``.

    The least of four, because a list or dict growing past its capacity may
    reallocate during any one of them.
    """
    store = _filled(size)
    base = 100 + size + 10
    calls = min(_calls(store, _measured(i, base)) for i in range(4))
    peak = min(_peak(store, _measured(i, base + 100)) for i in range(4, 8))
    return calls, peak


def test_one_commit_does_work_independent_of_the_store_size():
    small_calls, small_peak = _cost(200)
    large_calls, large_peak = _cost(2000)
    # A rebuild visits every record: ten times the store, ten times the calls.
    assert large_calls <= small_calls * 5 // 4, (small_calls, large_calls)
    # A copy of a table or an index grows with the store as well.
    assert large_peak <= 2 * small_peak + 4096, (small_peak, large_peak)


def test_a_maintained_store_still_matches_a_rebuild():
    store = _filled(300)
    for index in range(6):
        commit(store, *_measured(index, 1000))
    check(store)
    assert 104 in store._state.statuses[("task", "pending")]
    assert ("task", "running") not in store._state.statuses


# Interrupts ------------------------------------------------------------------


ARMED = {"on": True}


class _Interrupting(dict):
    """A map whose changes are interrupted while armed, before they happen."""

    def __setitem__(self, key: Any, value: Any) -> None:
        if ARMED["on"]:
            raise KeyboardInterrupt
        super().__setitem__(key, value)


class _InterruptingList(list):
    def insert(self, index: Any, value: Any) -> None:
        if ARMED["on"]:
            raise KeyboardInterrupt
        super().insert(index, value)

    def append(self, value: Any) -> None:
        if ARMED["on"]:
            raise KeyboardInterrupt
        super().append(value)

    def __delitem__(self, index: Any) -> None:
        if ARMED["on"]:
            raise KeyboardInterrupt
        super().__delitem__(index)


def test_each_inverse_tolerates_its_change_not_having_happened():
    journal = memory._Journal()
    mapping = _Interrupting(kept=1)
    for key in ("kept", "new"):
        with pytest.raises(KeyboardInterrupt):
            journal.put(mapping, key, 2)
    ids = _InterruptingList([1, 3])
    index = {"k": ids}
    with pytest.raises(KeyboardInterrupt):
        journal.insert(index, "k", 2)
    with pytest.raises(KeyboardInterrupt):
        journal.remove(index, "k", 3)
    with pytest.raises(KeyboardInterrupt):
        journal.append(index, "k", 4)
    ARMED["on"] = False
    try:
        journal.undo()
    finally:
        ARMED["on"] = True
    assert mapping == {"kept": 1} and index == {"k": [1, 3]}


def test_an_interrupt_at_the_receipt_undoes_the_batch(monkeypatch):
    store = MemoryStorage()
    commit(store, {"type": "conversation", "value": {"id": 1}})
    before = snapshot(store._state)
    original = memory._Journal.receipt

    def receipt(self: Any, seqs: Any, seq: Any) -> None:
        original(self, seqs, seq)
        raise KeyboardInterrupt

    monkeypatch.setattr(memory._Journal, "receipt", receipt)
    receipts: list[Any] = []
    with pytest.raises(KeyboardInterrupt):
        store.commit(
            ((StorageWrite(entry(2)), StorageWrite(create_document(3))),),
            lambda index, seq: receipts.append(seq),
        )
    assert receipts == [] and snapshot(store._state) == before
    monkeypatch.setattr(memory._Journal, "receipt", original)
    assert commit(store, entry(2)) == 2
    check(store)


CUT: dict[str, Any] = {"at": 0, "after": False, "count": 0, "error": KeyboardInterrupt}


def _cut(step: Any) -> None:
    """Run one inverse, failing before or after it at the ``CUT`` step."""
    CUT["count"] += 1
    hit = CUT["count"] == CUT["at"]
    if hit and not CUT["after"]:
        raise CUT["error"]
    step()
    if hit:
        raise CUT["error"]


class _CutSteps(list):
    def append(self, step: Any) -> None:
        super().append(partial(_cut, step))


def _undo_cut_store() -> MemoryStorage:
    store = MemoryStorage()
    commit(store, {"type": "conversation", "value": {"id": 1}})
    commit(store, entry(50, head=2), task(3), submission(8, "a"), create_document(73))
    return store


# Retires the live document and then creates two at its address, so the
# address check refuses the batch after every other change was applied.
UNDONE = (
    entry(83, head=1),
    task(3, "running"),
    submission(8, "c"),
    {"type": "document.retire", "id": 73},
    create_document(84),
    create_document(85),
)


def test_a_failing_inverse_is_retried_and_the_undo_completes(monkeypatch):
    """An exception from one inverse never leaves a refused batch half undone.

    Every inverse fails once, before and after it ran: the undo is rerun from
    that inverse, finishes, and the exception propagates; the state is exactly
    as before the batch, and a later commit stores normally.
    """

    def init(self: Any) -> None:
        self._undo = _CutSteps()

    monkeypatch.setattr(memory._Journal, "__init__", init)
    probe = _undo_cut_store()
    CUT.update(at=0, count=0)
    with pytest.raises(RuntimeError):
        commit(probe, *UNDONE)
    steps = CUT["count"]
    assert steps > 10
    for at in range(1, steps + 1):
        for after in (False, True):
            store = _undo_cut_store()
            before = snapshot(store._state)
            CUT.update(at=at, after=after, count=0)
            with pytest.raises(KeyboardInterrupt):
                commit(store, *UNDONE)
            assert snapshot(store._state) == before, (at, after)
            check(store)
            CUT.update(at=0)
            assert commit(store, entry(90)) == 3
            check(store)


def test_an_undo_that_cannot_finish_makes_the_store_unusable(monkeypatch):
    """An inverse that keeps failing never leaves a half-undone store in use.

    Restoring a request binding can need an allocation; when it fails every
    time, the commit raises after the earlier receipts and every later call refuses, since
    the store no longer equals any committed state.
    """

    def init(self: Any) -> None:
        self._undo = _FailingSteps()

    monkeypatch.setattr(memory._Journal, "__init__", init)
    store = _undo_cut_store()
    receipts: list[Any] = []
    with pytest.raises(StorageClosedError, match="neither stored nor undone") as raised:
        store.commit(
            (
                (StorageWrite(entry(60)),),
                tuple(StorageWrite(write) for write in UNDONE),
            ),
            lambda index, seq: receipts.append(seq),
        )
    # The earlier batch's receipt is delivered; the refusal is the cause.
    assert receipts == [3]
    assert "current incarnation" in str(raised.value.__cause__)
    assert store._state.unsettled
    with pytest.raises(StorageClosedError, match="neither stored nor undone"):
        store.submission_by_request(1, "a")
    with pytest.raises(StorageClosedError, match="neither stored nor undone"):
        commit(store, entry(90))
    with pytest.raises(StorageClosedError, match="neither stored nor undone"):
        store.scan_tasks(TaskQuery({}), 10)


class _FailingSteps(list):
    """A journal whose request-binding inverses always fail to allocate."""

    def append(self, step: Any) -> None:
        if getattr(step, "args", ()) and step.args[0] == (1, b"\x00a"):

            def failing() -> None:
                raise MemoryError("restoring the request binding")

            step = failing
        super().append(step)


def _in_thread(probe: Any) -> None:
    """Run ``probe`` in a thread of its own and re-raise what it raised.

    An exception a trace function raises inside a handler can leave
    ``sys.exception()`` set in that thread after the probe returns; a fresh
    thread keeps it from the tests that follow. ``sys.settrace`` is per
    thread, so the probe traces only itself.
    """
    raised: list[BaseException] = []

    def run() -> None:
        try:
            probe()
        except BaseException as error:  # noqa: BLE001 - re-raised in the test
            raised.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    if raised:
        raise raised[0]


@cache
def _opnames(code: Any) -> dict[int, str]:
    return {i.offset: i.opname for i in dis.get_instructions(code)}


def _interrupted_commit(  # noqa: C901 - one trace function per CPython event kind
    store: MemoryStorage, writes: Any, at: int
) -> Any:
    """Commit ``writes`` with a ``KeyboardInterrupt`` at the ``at``-th point of
    ``memory.py`` where CPython raises a signal handler's exception.

    Those points are a function's entry, a loop's jump back and the end of a
    call (the eval-breaker checks); the trace raises at the entry, at the jump
    and at the instruction after the call. Returns the receipts, the commit's
    result or the interrupt, the number of points passed and how many of
    them were opcode events (after a call or at a jump back).
    """
    points = 0
    opcode_points = 0
    backedges: set[str] = set()
    after_call: dict[Any, bool] = {}
    # A conditional jump back (CPython 3.11's ``POP_JUMP_BACKWARD_IF_*``)
    # checks for signals only when taken: seen at the frame's next opcode.
    conditional: dict[Any, int] = {}

    def point() -> None:
        nonlocal points
        points += 1
        if points == at:
            raise KeyboardInterrupt

    def local(frame: Any, event: str, arg: Any) -> Any:
        nonlocal opcode_points
        if event == "line":
            # Asked for again at every line: CPython 3.15 can leave a frame
            # that asked only at its call event without opcode events.
            frame.f_trace_opcodes = True
        elif event == "exception":
            # The call raised: no check after it; the frame unwinds.
            after_call.pop(frame, None)
            conditional.pop(frame, None)
        elif event == "opcode":
            name = _opnames(frame.f_code).get(frame.f_lasti, "")
            jumped = conditional.pop(frame, None)
            back = name == "JUMP_BACKWARD" or (
                jumped is not None and frame.f_lasti <= jumped
            )
            if back:
                backedges.add(frame.f_code.co_name)
            if after_call.pop(frame, False) or back:
                opcode_points += 1
                point()
            if "JUMP_BACKWARD_IF" in name:
                conditional[frame] = frame.f_lasti
            after_call[frame] = name.startswith("CALL") and "INTRINSIC" not in name
        return local

    def calls(frame: Any, event: str, arg: Any) -> Any:
        if frame.f_code.co_filename != memory.__file__:
            return None
        frame.f_trace_opcodes = True
        point()
        return local

    receipts: list[Any] = []
    previous = sys.gettrace()
    # Some CPython versions emit opcode events only once a frame asked for
    # them before tracing started; the probe asserts that they arrived.
    caller = sys._getframe()
    caller.f_trace_opcodes = True
    sys.settrace(calls)
    try:
        outcome: Any = store.commit(
            (tuple(StorageWrite(write) for write in writes),),
            lambda index, seq: receipts.append(seq),
        )
    except KeyboardInterrupt as interrupt:
        outcome = interrupt
    finally:
        sys.settrace(previous)
        caller.f_trace_opcodes = False
    return receipts, outcome, points, (opcode_points, backedges)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_an_interrupt_at_any_signal_point_of_a_commit_leaves_a_whole_state():
    """One interrupt at each point a commit can raise one: never half a batch.

    A refused batch is undone completely, also when the interrupt lands in
    its undo; a stored one is stored whole, or not at all.
    The interrupt propagates, except where Python drops it itself.
    """

    def probe() -> None:
        for writes, refused in (
            (UNDONE, True),
            ((entry(90), task(3, "running")), False),
        ):
            clean = _undo_cut_store()
            _, outcome, total, opcodes = _interrupted_commit(clean, writes, 0)
            assert isinstance(outcome.refused, RuntimeError) is refused
            stored = snapshot(clean._state)
            assert total > 50 and opcodes[0] > 20
            # The sweep reaches the jump back of the undo loop (refused) or of
            # the batch's table writes (stored).
            assert ("undo" if refused else "_write_tables") in opcodes[1]
            swallowed = 0
            for at in range(1, total + 1):
                store = _undo_cut_store()
                before = snapshot(store._state)
                receipts, outcome, _, _ = _interrupted_commit(store, writes, at)
                after = snapshot(store._state)
                if not isinstance(outcome, KeyboardInterrupt):
                    # Python itself drops an exception raised while it closes a
                    # finished generator; the batch then ends as without one.
                    swallowed += 1
                    assert after == snapshot(clean._state), at
                elif refused or after == before:
                    assert after == before and receipts == [], at
                else:
                    # Stored whole; an interrupt after the store and before the
                    # receipt callback runs keeps the receipt from the caller, as
                    # on every backend.
                    assert after == stored and receipts in ([], [3]), at
                # Whole is also usable: the snapshot leaves out ``unsettled``.
                assert store._state.unsettled is None, at
                assert store.scan_tasks(TaskQuery({}), 10).items, at
                check(store)
            assert swallowed <= 3

    _in_thread(probe)


def test_the_interrupt_outlives_a_transient_failure_of_the_undo(monkeypatch):
    """A refusal by interrupt stays an interrupt when the undo needed a retry.

    The first process-control exception propagates, the refusal's own or one
    from the undo; a refusal by Durable's checks whose undo hit a transient
    allocation fault stays that refusal. The store is whole and usable after
    each.
    """

    def init(self: Any) -> None:
        self._undo = _CutSteps()

    def interrupted(state: Any, counts: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(memory._Journal, "__init__", init)
    for late, expected in ((interrupted, KeyboardInterrupt), (None, RuntimeError)):
        store = _undo_cut_store()
        before = snapshot(store._state)
        CUT.update(at=1, after=False, count=0, error=MemoryError)
        try:
            with monkeypatch.context() as patch:
                if late is not None:
                    patch.setattr(memory, "_validate_document_candidate", late)
                if expected is KeyboardInterrupt:
                    with pytest.raises(KeyboardInterrupt):
                        commit(store, *UNDONE)
                else:
                    result = store.commit(
                        (tuple(StorageWrite(write) for write in UNDONE),),
                        lambda index, seq: None,
                    )
                    assert isinstance(result.refused, RuntimeError)
                    assert "current incarnation" in str(result.refused)
        finally:
            CUT.update(at=0, error=KeyboardInterrupt)
        assert snapshot(store._state) == before
        assert commit(store, entry(90)) == 3
        check(store)


def _line_interrupted_commit(store: MemoryStorage, writes: Any, at: int) -> Any:
    """Commit with a ``KeyboardInterrupt`` at the ``at``-th line of ``memory.py``.

    A Python trace function (a debugger, coverage) lets a signal's exception
    land at any line, also in front of a ``try``.
    """
    lines = 0

    def local(frame: Any, event: str, arg: Any) -> Any:
        nonlocal lines
        if event == "line":
            lines += 1
            if lines == at:
                raise KeyboardInterrupt
        return local

    def calls(frame: Any, event: str, arg: Any) -> Any:
        return local if frame.f_code.co_filename == memory.__file__ else None

    previous = sys.gettrace()
    sys.settrace(calls)
    try:
        outcome: Any = store.commit(
            (tuple(StorageWrite(write) for write in writes),), lambda index, seq: None
        )
    except KeyboardInterrupt as interrupt:
        outcome = interrupt
    finally:
        sys.settrace(previous)
    return outcome, lines


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_an_interrupt_at_any_line_leaves_a_whole_or_a_refusing_store():
    """Under a trace function, an interrupt at any line of a commit leaves the
    store whole (as before the batch or with it stored) or refusing every
    later call; never open on a state that equals no committed one."""

    def probe() -> None:
        for writes in (UNDONE, (entry(90), task(3, "running"))):
            clean = _undo_cut_store()
            empty = snapshot(clean._state)
            _, total = _line_interrupted_commit(clean, writes, 0)
            stored = snapshot(clean._state)
            assert total > 50
            refusing = 0
            for at in range(1, total + 1):
                store = _undo_cut_store()
                _line_interrupted_commit(store, writes, at)
                if store._state.unsettled:
                    refusing += 1
                    with pytest.raises(StorageClosedError):
                        store.scan_tasks(TaskQuery({}), 10)
                else:
                    assert snapshot(store._state) in (empty, stored), at
                    check(store)
            assert refusing < total // 4

    _in_thread(probe)
    assert sys.exception() is None


def test_an_exception_after_a_stored_batch_is_raised_not_a_refusal(monkeypatch):
    """A batch with its seq is stored: a later exception is no refusal of it.

    The receipt is delivered, then the exception propagates, and the batch
    stays stored.
    """
    original = memory._store

    def store_then_fail(*args: Any) -> None:
        original(*args)
        raise TimeoutError("after the store")

    store = _undo_cut_store()
    monkeypatch.setattr(memory, "_store", store_then_fail)
    receipts: list[Any] = []
    with pytest.raises(TimeoutError):
        store.commit(
            ((StorageWrite(entry(90)),),), lambda index, seq: receipts.append(seq)
        )
    assert receipts == [3] and store.entry(90) is not None
    monkeypatch.setattr(memory, "_store", original)
    assert commit(store, entry(91)) == 4
    check(store)


def _failing_receipt(monkeypatch: Any, error: type[BaseException]) -> None:
    """Batch seq 4 fails past its receipt, and dropping that seq always fails."""
    original = memory._Journal.receipt

    def receipt(self: Any, seqs: Any, seq: Any) -> None:
        if seq != 4:
            original(self, seqs, seq)
            return

        def failing() -> None:
            raise MemoryError("dropping the receipt")

        self._undo.append(failing)
        seqs.append(seq)
        raise error("after the receipt")

    monkeypatch.setattr(memory._Journal, "receipt", receipt)


def _two_batches(store: MemoryStorage, receipts: list[Any]) -> None:
    store.commit(
        ((StorageWrite(entry(90)),), (StorageWrite(entry(91)),)),
        lambda index, seq: receipts.append(seq),
    )


@pytest.mark.parametrize("error", [TimeoutError, KeyboardInterrupt])
def test_a_seq_whose_undo_cannot_finish_is_no_receipt(monkeypatch, error):
    """A seq the undo could not take back is no proof of durability.

    The second batch appends its seq, then fails, and dropping the seq fails
    every time: only the first batch's receipt is delivered, the failure
    propagates (an ordinary exception as ``StorageClosedError``) and the
    store refuses every later call.
    """
    store = _undo_cut_store()
    _failing_receipt(monkeypatch, error)
    receipts: list[Any] = []
    expected = StorageClosedError if error is TimeoutError else error
    with pytest.raises(expected) as raised:
        _two_batches(store, receipts)
    assert receipts == [3]
    if error is TimeoutError:
        assert isinstance(raised.value.__cause__, TimeoutError)
    assert store._state.unsettled == 4
    with pytest.raises(StorageClosedError, match="neither stored nor undone"):
        store.entry(90)


def _line_interrupted_receipts(at: int) -> tuple[list[Any], int]:
    """The receipts of ``_two_batches`` with a ``KeyboardInterrupt`` at the
    ``at``-th line of ``memory.py``, and the number of lines traced."""
    store = _undo_cut_store()
    receipts: list[Any] = []
    lines = 0

    def local(frame: Any, event: str, arg: Any) -> Any:
        nonlocal lines
        if event == "line":
            lines += 1
            if lines == at:
                raise KeyboardInterrupt
        return local

    def calls(frame: Any, event: str, arg: Any) -> Any:
        return local if frame.f_code.co_filename == memory.__file__ else None

    previous = sys.gettrace()
    sys.settrace(calls)
    try:
        _two_batches(store, receipts)
    except BaseException:  # noqa: BLE001, S110 - only the receipts are checked
        pass
    finally:
        sys.settrace(previous)
    return receipts, lines


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_an_interrupt_at_any_line_never_delivers_an_unsettled_seq(monkeypatch):
    """Under a trace function, an interrupt at any line of a commit whose
    second batch fails past its receipt, with an undo that cannot drop that
    seq, delivers at most the first batch's receipt."""
    _failing_receipt(monkeypatch, TimeoutError)

    def probe() -> None:
        receipts, total = _line_interrupted_receipts(0)
        assert receipts == [3] and total > 50
        for at in range(1, total + 1):
            receipts, _ = _line_interrupted_receipts(at)
            assert receipts in ([], [3]), at

    _in_thread(probe)
    assert sys.exception() is None


class _Disguised(BaseException):
    """A process-control exception whose ``__class__`` claims ``RuntimeError``."""

    @property  # type: ignore[misc]
    def __class__(self) -> type:  # type: ignore[override]
        return RuntimeError


@pytest.mark.parametrize("seam", ["_claims", "_validate_document_candidate"])
def test_a_process_control_exception_is_classified_by_its_type(monkeypatch, seam):
    """A ``BaseException`` stays process control even when its ``__class__``
    claims an ``Exception``: it propagates and refuses nothing."""

    def disguised(*args: Any) -> None:
        raise _Disguised

    store = _undo_cut_store()
    before = snapshot(store._state)
    monkeypatch.setattr(memory, seam, disguised)
    with pytest.raises(_Disguised):
        commit(store, entry(90))
    assert snapshot(store._state) == before and not store._state.unsettled


class _SignallingSteps(list):
    """A journal whose ``at``-th inverse fails once; the signal check that
    follows in ``_store``'s handler (its first call) then raises."""

    def __init__(self, at: int, pending: dict[str, bool]) -> None:
        super().__init__()
        self.at = at
        self.runs = 0
        self.pending = pending

    def append(self, step: Any) -> None:
        def run() -> None:
            self.runs += 1
            if self.runs == self.at:
                self.pending["on"] = True
                raise MemoryError("a transient fault with a signal pending")
            step()

        super().append(run)


def test_a_signal_with_a_failing_inverse_leaves_a_whole_or_refusing_store(
    monkeypatch,
):
    """The documented bound: a signal that lands while an inverse fails can
    end the undo early (its exception is raised at the first call in the
    retry handler); the store then refuses every later call and is never
    left open on a state that equals no committed one."""
    at = {"value": 0}
    pending = {"on": False}

    def checked_issubclass(*args: Any) -> bool:
        if pending["on"]:
            pending["on"] = False
            raise KeyboardInterrupt
        return issubclass(*args)

    monkeypatch.setattr(memory, "issubclass", checked_issubclass, raising=False)
    monkeypatch.setattr(
        memory._Journal,
        "__init__",
        lambda self: setattr(self, "_undo", _SignallingSteps(at["value"], pending)),
    )
    probe = _undo_cut_store()
    with pytest.raises(RuntimeError):
        commit(probe, *UNDONE)
    refusing = 0
    for at["value"] in range(1, 12):
        store = _undo_cut_store()
        before = snapshot(store._state)
        with pytest.raises(KeyboardInterrupt):
            commit(store, *UNDONE)
        if store._state.unsettled is None:
            assert snapshot(store._state) == before, at
            check(store)
        else:
            refusing += 1
            with pytest.raises(StorageClosedError):
                store.scan_tasks(TaskQuery({}), 10)
            with pytest.raises(StorageClosedError):
                commit(store, entry(90))
    assert refusing == 11


def test_the_store_block_has_no_jump_outside_its_rollback_handler():
    """Every instruction of ``_store``'s guarded block is under its handler.

    A loop in that block gives the compiler a jump back (a signal check) it
    may place outside the handler's range (CPython 3.12 to 3.14 did for the
    table write loop's ``continue`` edge), where a signal would skip the
    undo. The block holds only calls and stores; the bytecode check covers
    the running interpreter.
    """
    source = Path(memory.__file__).read_text()
    function = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == "_store"
    )
    guarded = next(node for node in function.body if isinstance(node, ast.Try))
    loops = (ast.For, ast.While, ast.comprehension)
    assert not [
        node
        for statement in guarded.body
        for node in ast.walk(statement)
        if isinstance(node, loops)
    ]
    first, last = guarded.body[0].lineno, guarded.body[-1].end_lineno
    bytecode = dis.Bytecode(memory._store)
    outside = [
        (instruction.opname, instruction.positions.lineno)
        for instruction in bytecode
        if instruction.positions.lineno is not None
        and first <= instruction.positions.lineno < last
        and not any(
            entry.start <= instruction.offset < entry.end
            for entry in bytecode.exception_entries
        )
    ]
    assert outside == []
