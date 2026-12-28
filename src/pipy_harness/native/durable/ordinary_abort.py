"""Private cooperative ordinary task aborts on the existing Session line.

Literal Pi durable 1.4 scheduler.ts542–573, 1521–1554, 1858–1935 and
2390–2397 supply the mark, interrupted-attempt and callback rules. This bounded
consumer settles marked missing code, holds version drift and refuses
nonterminal cleanup.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, Literal, cast

from .codec import OwnedJson
from .definition_generation import DefinitionGeneration
from .generation_tasks import generation_migrates, migrated_generation
from .inbox import AbortResult, withdraw_aborted_inputs
from .ordinary_ownership import _AsyncOwnedLive, _capture_async, ended_owner
from .records import TaskRecord
from .restart_policy import RestartPolicy
from .session import SessionClosedError, SessionFailed
from .session_core import AsyncTx
from .task_values import identity
from .tasks import Task

if TYPE_CHECKING:
    from ..telemetry import TelemetryContext
    from .scheduler import TaskRuntime, TaskScheduler, TaskTx, _Invocation

Tree = dict[str, Any]


def _restart_marked(row: Tree) -> bool:
    return row["abortRequested"] is True and row.get("abortReason") == "restart"


def _explicit_ordinary(row: Tree) -> bool:
    from .scheduler import _ordinary

    return (
        _ordinary(row)
        and not row.get("abandonOnRestart", False)
        and "abortReason" not in row
    )


def _record(row: Tree, status: str, requested: bool) -> bool:
    return (
        row["state"]["status"] == status
        and row["abortRequested"] is requested
        and _explicit_ordinary(row)
    )


def _waiting(row: Tree, requested: bool) -> bool:
    # A strict root leaf has no directly owned members for a failFast wait.
    state = row["state"]
    return _record(row, "waiting", requested) and (
        state["policy"] == "allSettled" or not state["on"]
    )


def ready(scheduler: TaskScheduler) -> tuple[BaseException | None, bool, bool]:
    """Read only while the caller owns the scheduler/Session condition."""
    return (
        scheduler._owner._failure,
        scheduler._owner._line_sealed or scheduler._host_done,
        scheduler._opened,
    )


def _healthy(scheduler: TaskScheduler) -> None:
    with scheduler._guard:
        failure, closed, _opened = ready(scheduler)
    if failure is not None:
        raise SessionFailed(failure) from failure
    if closed:
        raise SessionClosedError()


def _admission(
    scheduler: TaskScheduler, row: Tree, descendants: tuple[int, ...] | None
) -> _Invocation | None:
    # This final guarded snapshot is the shared admission/capture step. The
    # already-owned Session transaction retains its admitted-commit semantics
    # if close begins after it. No arbitrary callback runs in this condition.
    scheduler._sync_registry()
    with scheduler._guard:
        failure, closed, opened = ready(scheduler)
        invocation = run_slot(scheduler, row["id"], descendants or ())
        run_id = (
            invocation.task_id
            if invocation and invocation.execution.mode == "run"
            else None
        )
        busy = scheduler._enabled or scheduler._draining or invocation is not None
        generation = scheduler._definition_generation
    if failure is not None:
        raise SessionFailed(failure) from failure
    if closed:
        raise SessionClosedError()
    if not opened:
        raise RuntimeError("Open the scheduler before marking an abort")
    same = run_id == row["id"]
    affected = same or (
        run_id is not None and descendants is not None and run_id in descendants
    )
    if (
        busy
        and descendants is None
        and not affected
        and row["state"]["status"] != "sleeping"
    ):
        raise RuntimeError("Pause and retire the scheduler before marking an abort")
    restart = _restart_marked(row)
    if row["state"]["status"] != "terminal" and not restart:
        from .scheduler import UnsupportedTaskExecution

        definition = generation.definitions.get(identity(row["kind"]))
        if definition is None or (
            definition.version != row["version"]
            and not generation_migrates(row, definition)
        ):
            raise UnsupportedTaskExecution(
                "Abort requires the current exact definition"
            )
    cleaning = (
        invocation is not None
        and invocation.task_id == row["id"]
        and invocation.execution.mode == "abort"
    )
    if not (restart and cleaning):
        _check_run_slot(row, same, leaf=descendants is None)
    return invocation if affected else None


def run_slot(
    scheduler: TaskScheduler, task_id: int, descendants: tuple[int, ...] = ()
) -> _Invocation | None:
    """The run an abort of ``task_id`` joins, in whichever slot it runs
    (``run_slots.run_slot``, DE31k). Under the guard."""
    from .run_slots import run_slot as find

    return find(scheduler, task_id, descendants)


def _check_run_slot(row: Tree, same: bool, *, leaf: bool) -> None:
    from .scheduler import UnsupportedTaskExecution

    status = row["state"]["status"]
    if status == "running" and not same:
        raise UnsupportedTaskExecution("Running abort requires its actual run slot")
    if same and leaf:
        if status == "waiting":
            raise RuntimeError("Pause and retire the scheduler before marking an abort")
        if status == "pending" and not row["abortRequested"]:
            raise UnsupportedTaskExecution(
                "Only a marked handoff may join its run slot"
            )


def _affected_slots(
    scheduler: TaskScheduler, task_id: int, descendants: tuple[int, ...]
) -> tuple[_Invocation | None, _Invocation | None]:
    with scheduler._guard:
        run = run_slot(scheduler, task_id, descendants)
        active = scheduler._owned_invocations.get(task_id)
        if run is not None and run.task_id == task_id:
            active = run
        join = (
            run
            if run
            and run.execution.mode == "run"
            and (run.task_id == task_id or run.task_id in descendants)
            else None
        )

    return active, join


async def public_mark(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    task_id: int,
    owner: _Invocation | None = None,
) -> tuple[str, _Invocation | None]:
    from .orphan_control import resolve_abort
    from .scheduler import UnsupportedTaskExecution, _ordinary

    found = await tx.task(task_id)
    row = None if found is None else cast(Tree, found.to_tree())
    if owner is not None and (row is None or row.get("owner") != owner.task_id):
        raise ValueError(f"Task {task_id} is not owned by task {owner.task_id}")
    if row is None:
        raise ValueError(f"Task {task_id} does not exist")
    _healthy(scheduler)
    if row["state"]["status"] == "terminal":
        return "terminal", None
    if owner is not None and _restart_marked(row):
        # Pi's keepRestart: the owner joins cleanup under the existing mark.
        return "marked", None
    if not _ordinary(row):
        raise UnsupportedTaskExecution("Public task abort requires an ordinary target")

    records: dict[int, TaskRecord] = {}
    ownership = await _capture_async(tx, records=records)
    descendants = ownership.owned_targets(task_id) or ()
    records.update((r.id, r) for r in tx.staged_tasks())
    row = cast(Tree, records[task_id].to_tree())
    active, join = _affected_slots(scheduler, task_id, descendants)
    if not descendants and active is None and row["state"]["status"] != "completing":
        resolved, reason = resolve_abort(scheduler, row)
        if reason is not None:
            await _orphan(tx, row, reason)
            return "marked", None
        if resolved is not row:
            tx.set_task(resolved)
            row = resolved

    _mark_row(tx, row)
    for child in descendants:
        _mark_row(tx, cast(Tree, records[child].to_tree()))
    return "marked", join


async def _mark(
    scheduler: TaskScheduler, task_id: int
) -> tuple[str, _Invocation | None]:
    from .scheduler import UnsupportedTaskExecution, _ordinary

    async def change(tx: AsyncTx) -> tuple[str, _Invocation | None]:
        found = await tx.task(task_id)
        if found is None:
            raise ValueError("Unknown task")
        records: dict[int, TaskRecord] = {}
        ownership = await _capture_async(tx, records=records)
        current = cast(Tree, found.to_tree())
        if current["state"]["status"] == "terminal":
            # Nothing to mark. An ended chain left the scheduler's mirror
            # (DE45g2): its tasks are all terminal, so a leaf is told from
            # an owner by one conversation read.
            if task_id in ownership.tasks:
                ended = ownership.owned_targets(task_id)
            else:
                ended = () if await ended_owner(tx, found) else None
            _admission(scheduler, current, ended)
            return "terminal", None
        descendants = ownership.owned_targets(task_id)
        records.update((r.id, r) for r in tx.staged_tasks())
        rows = [
            cast(Tree, records[id].to_tree()) for id in (task_id, *(descendants or ()))
        ]
        row = rows[0]
        if _ordinary(row) and _restart_marked(row):
            # A request upgrades an existing abandonment, including on an
            # owned leaf whose cleanup is waiting for its definition.
            descendants = descendants or ()
        elif descendants is None:
            if not (
                _record(row, "pending", row["abortRequested"])
                or _record(row, "running", row["abortRequested"])
                or _record(row, "sleeping", row["abortRequested"])
                or _waiting(row, row["abortRequested"])
            ) or not ownership.root_leaf(task_id):
                raise UnsupportedTaskExecution(
                    "Abort requires an ordinary strict root leaf"
                )
        elif not _explicit_ordinary(row):
            raise UnsupportedTaskExecution("Abort requires an ordinary owner")

        invocation = _admission(scheduler, row, descendants)
        for current in rows:
            _mark_row(tx, current)
        return "marked", invocation

    return await scheduler._session.acommit(change)


async def mark_conversation(
    scheduler: TaskScheduler, scope: int, background: bool
) -> tuple[tuple[int, ...], AbortResult]:
    """Pi ``abortConversation``'s commit on the scheduler's Session: the tasks
    it reached and the inputs it withdrew."""

    async def change(tx: AsyncTx) -> tuple[tuple[int, ...], AbortResult]:
        scheduler._sync_registry()
        with scheduler._guard:
            generation = scheduler._definition_generation
        reached, result = await mark_scope(
            tx, scope, background, generation.definitions
        )
        _healthy(scheduler)
        if reached:
            # The next reservation queues behind this mark. Cancellation of the
            # caller during storage settlement cannot strand a paused scheduler.
            scheduler.resume()
        return reached, result

    return await scheduler._session.acommit(change)


async def mark_scope(
    tx: AsyncTx,
    scope: int,
    background: bool,
    definitions: Mapping[Any, Task[Any, Any, Any]],
    check: Callable[[tuple[int, ...]], None] | None = None,
) -> tuple[tuple[int, ...], AbortResult]:
    """Mark the live work a conversation abort of ``scope`` reaches and
    withdraw the queued inputs of every conversation in it, validated
    against ``definitions`` (by task identity) before the first write.

    ``check`` sees the reached tasks first and may refuse (the product's
    ``abort``, DE43c4, which marks without a scheduler: a scheduler that is
    open observes the commit and fences the marked runs). Reserved work has
    cleanup authority from its plain mark
    (``conversation_children.plainly_marked``): DE31h for a task-owned
    conversation, DE43c4 for an ownerless one (the product's run).
    """
    from .scheduler import UnsupportedTaskExecution

    records: dict[int, TaskRecord] = {}
    ownership = await _capture_async(tx, records=records)
    reached = ownership.conversation_targets(scope, background=background)
    records.update((r.id, r) for r in tx.staged_tasks())
    if check is not None:
        check(reached)
    rows = [cast(Tree, records[id].to_tree()) for id in reached]
    for row in rows:
        if row["state"]["status"] != "completing":
            definition = definitions.get(identity(row["kind"]))
            if (
                definition is not None
                and definition.version != row["version"]
                and not generation_migrates(row, definition)
            ):
                raise UnsupportedTaskExecution(
                    "Conversation abort requires matching task versions"
                )
    for row in rows:
        _mark_row(tx, row)
    # Pi abortConversation: the mark's commit withdraws the queued inputs of
    # every conversation in scope; queued writes stay.
    withdrawn = await withdraw_inputs(
        tx, ownership.conversations_in_scope(scope, background=background)
    )
    return reached, AbortResult(withdrawn)


def _mark_row(tx: AsyncTx, row: Tree, *, restart: bool = False) -> None:
    if row["abortRequested"] and (restart or "abortReason" not in row):
        return
    marked = {**row, "abortRequested": True}
    marked.pop("restarts", None)
    if restart:
        marked["abortReason"] = "restart"
    else:
        marked.pop("abortReason", None)
    tx.set_task(marked)


def mark_abandoned(tx: AsyncTx, rows: list[Tree], captured: frozenset[int]) -> None:
    for row in rows:
        if row["id"] in captured and row["state"]["status"] != "terminal":
            _mark_row(tx, row, restart=True)


async def withdraw_below_cancelled(
    tx: AsyncTx, ownership: _AsyncOwnedLive | None
) -> None:
    """Pi reconcile: withdraw the queued inputs below cancelled owners.

    Runs after the reconcile marks of the same commit and before it
    finalizes drained owners, while the owner is live (terminal owners never
    cascade). Queued writes stay. A task abort therefore keeps the queue of
    its own conversation, as in Pi.
    """
    if ownership is None:
        return
    await withdraw_inputs(tx, ownership.conversations_below_cancelled())


async def withdraw_inputs(
    tx: AsyncTx, conversations: Iterable[int]
) -> tuple[dict[str, Any], ...]:
    """The queued inputs an abort withdraws from ``conversations``."""
    return tuple(
        [
            item
            for cid in conversations
            for item in await withdraw_aborted_inputs(tx, cid)
        ]
    )


def reconcile(tx: AsyncTx, rows: list[Tree], ownership: _AsyncOwnedLive) -> None:
    """Derive foreground marks before selecting a reservation."""
    intents = ownership.intentions
    restart = [id for id, intent in intents.items() if intent == "restart"]
    owners = [id for id, intent in intents.items() if intent == "cascade"]
    siblings = ownership.fail_fast_targets()
    _mark_nested(tx, rows, intents)
    if not (restart or owners or siblings):
        return
    requested = siblings.union(ownership.cascade_targets([*owners, *siblings]))
    abandoned = set(ownership.cascade_targets(restart)) if restart else set()
    for row in rows:
        if row["id"] in requested:
            _mark_row(tx, row)
        elif row["id"] in abandoned:
            _mark_row(tx, row, restart=True)


async def _retirement(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    closed: concurrent.futures.Future[None],
) -> None:
    from .scheduler import _observed

    physical = asyncio.wrap_future(invocation.retired)
    close_wake = asyncio.wrap_future(closed)
    physical.add_done_callback(_observed)
    observers = (asyncio.shield(physical), asyncio.shield(close_wake))
    try:
        await asyncio.wait(observers, return_when=asyncio.FIRST_COMPLETED)
        _healthy(scheduler)
        await observers[0]
        _healthy(scheduler)
    except asyncio.CancelledError:
        # A genuine escaping run CancelledError is a native failure, not an
        # observer cancellation. C7 requires first-failure priority here.
        _healthy(scheduler)
        raise
    finally:
        for observer in observers:
            observer.cancel()  # shield only: never cancel either owned Future


async def request(
    scheduler: TaskScheduler, task_id: int, *, public: bool = False
) -> Literal["marked", "terminal"]:
    closed: concurrent.futures.Future[None] = concurrent.futures.Future()
    # Atomic usability/registration; close takes each listener only once.
    unsubscribe = scheduler._session.subscribe_close(lambda: closed.set_result(None))
    try:
        if public:

            async def change(tx: AsyncTx) -> tuple[str, _Invocation | None]:
                return await public_mark(scheduler, tx, task_id)

            decision: tuple[str, _Invocation | None] = await scheduler._session.acommit(
                change
            )
            result, invocation = decision
        else:
            result, invocation = await _mark(scheduler, task_id)
        if invocation is not None:
            await _retirement(scheduler, invocation, closed)
        _healthy(scheduler)
        return cast(Literal["marked", "terminal"], result)
    except asyncio.CancelledError:
        _healthy(scheduler)
        raise
    finally:
        unsubscribe()


def _marked_running(row: Tree) -> bool:
    return bool(row["state"]["status"] == "running" and row["abortRequested"])


async def handoff(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """Drain-only physical retirement; logical ended is intentionally allowed."""
    from .scheduler import _state

    if invocation.execution.mode != "run":
        return
    with scheduler._guard:
        failure, closed, _opened = ready(scheduler)
        indexed = scheduler._index.get(invocation.task_id)
    if failure is not None:
        raise SessionFailed(failure) from failure
    if closed:
        return  # Healthy close rewrites stopped rows only after service join.
    if indexed is None or not _marked_running(cast(Tree, indexed.to_tree())):
        return

    async def change(tx: AsyncTx) -> None:
        record = await tx.task(invocation.task_id)
        with scheduler._guard:
            # The main slot, or an owned drain's slot: a child run an owner
            # awaited (DE31c) hands its mark over like a main run.
            same = scheduler._holds(invocation)
        if not same:
            raise RuntimeError("Run handoff lost its physical slot")
        if record is None:
            return
        row = cast(Tree, record.to_tree())
        if not _marked_running(row):
            return
        # Capture validates the whole graph. A late child does not
        # grant cleanup authority: the next reservation checks for live children.
        await _capture_async(tx)
        tx.set_task(
            _state(row, {"status": "pending", "checkpoint": row["state"]["checkpoint"]})
        )

    try:
        settlement: Awaitable[None] = scheduler._session.acommit(change)
        await settlement
    except SessionClosedError:
        _healthy_close(scheduler)


def _healthy_close(scheduler: TaskScheduler) -> None:
    with scheduler._guard:
        failure = scheduler._owner._failure
    if failure is not None:
        raise SessionFailed(failure) from failure


def _mark_nested(
    tx: AsyncTx, rows: list[Tree], intents: Mapping[int, str | None]
) -> None:
    """A tool task with cancellation intent never resumes the nested calls it
    awaited in memory: they are marked with it, deepest last, so they end
    with an ``aborted`` result before it does (Pi's cascade, DE25d)."""
    from .tool_graph import nested_child

    marked = {id for id, intent in intents.items() if intent is not None}
    for row in sorted(rows, key=lambda row: cast(int, row["id"])):
        owner = row.get("owner")
        if owner in marked and nested_child(row, cast(int, owner)):
            marked.add(row["id"])
            if row["state"]["status"] != "terminal" and not row["abortRequested"]:
                _mark_row(tx, row)


def _nested_marked(row: Tree, ownership: _AsyncOwnedLive) -> bool:
    """A marked nested call whose caller has cancellation intent (DE25d)."""
    from .tool_graph import nested_child

    owner = row.get("owner")
    return (
        row["abortRequested"]
        and type(owner) is int
        and nested_child(row, owner)
        and ownership.intentions.get(owner) is not None
    )


def _drained(row: Tree, ownership: _AsyncOwnedLive) -> bool:
    from .conversation_children import plainly_marked
    from .scheduler import _ordinary

    # A conversation can explicitly mark an ordinary task independently of
    # its ancestors and incoming waits. Reserved tasks need DE16j authority,
    # or a conversation abort marked them plainly (DE31c2, DE43c4).
    return not ownership.has(row["id"]) and (
        _ordinary(row)
        or row.get("abortReason") == "restart"
        or row.get("abandonOnRestart")
        or _nested_marked(row, ownership)
        or ownership.refuses(row["id"], cascade_only=True)
        or plainly_marked(row)
    )


def _orphaned(row: Tree, reason: str) -> Tree:
    from .scheduler import _state

    return _state(
        row, {"status": "terminal", "outcome": {"status": "orphaned", "reason": reason}}
    )


async def _orphan(tx: AsyncTx, row: Tree, reason: str) -> None:
    """Orphan ``row``, with a compaction's status cleanup (DE29d)."""
    from .compaction_recovery import settle_compaction_outcome

    orphaned = _orphaned(row, reason)
    tx.set_task(orphaned)
    await settle_compaction_outcome(tx, row, orphaned["state"]["outcome"])


async def _abort_definition(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    row: Tree,
    ownership: _AsyncOwnedLive,
    generation: DefinitionGeneration,
) -> tuple[Task[Any, Any, Any], Tree] | None:
    from .orphan_control import resolve_abort
    from .scheduler import _ordinary

    definition = generation.definitions.get(identity(row["kind"]))
    if definition is None:
        if not _restart_marked(row):
            await _orphan(tx, row, "missing_task")
        return None
    if definition.version == row["version"]:
        return definition, row
    if generation_migrates(row, definition):
        return definition, migrated_generation(row, definition)
    if not _ordinary(row) or (
        ownership.root_leaf(row["id"]) and scheduler._agent is None
    ):
        # The internal standalone leaf mark still holds on subsequent registry
        # drift. A public request resolves that leaf directly on the FIFO.
        # A registry-bound scheduler (DE23) may have replaced the definition
        # while the marked run finished, so it resolves the leaf here (Pi).
        return None
    # Classified, migrated and reserved against one generation.
    resolved, reason = resolve_abort(scheduler, row, generation)
    if reason is not None:
        if not _restart_marked(row):
            await _orphan(tx, row, reason)
        return None
    return definition, resolved


async def candidate(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    row: Tree,
    ownership: _AsyncOwnedLive | None,
    policy: RestartPolicy,
    generation: DefinitionGeneration,
    *,
    owner: _Invocation | None = None,
) -> tuple[Task[Any, Any, Any], Tree] | None:
    from .scheduler import _state

    if (
        ownership is None
        or row["state"]["status"] not in ("pending", "waiting", "sleeping")
        or not _drained(row, ownership)
    ):
        return None
    with scheduler._guard:
        admitted = scheduler._can_dispatch(owner)
    if not admitted:
        return None
    if policy.reached(row):
        # The actual abort-attempt cutoff precedes code resolution. It grants
        # no termination authority while live children still hold this task.
        from .compaction_recovery import settle_compaction_outcome
        from .restart_policy import number_text
        from .scheduler_reports import cut_off

        message = f"Abort handler of task {row['id']} ({row['kind']}) was cut off {number_text(row['restarts'])} times"
        outcome = {
            "status": "faulted",
            "error": {"message": message, "detail": {"reason": "restart_limit"}},
        }
        cut_off(scheduler, tx, row, message)
        tx.set_task(_state(row, {"status": "terminal", "outcome": outcome}))
        await settle_compaction_outcome(tx, row, outcome)
        return None
    return await _abort_definition(scheduler, tx, row, ownership, generation)


def running(
    invocation: _Invocation, row: Tree, ownership: _AsyncOwnedLive | None
) -> bool:
    definition = invocation.execution.definition
    return (
        ownership is not None
        and _marked_running(row)
        and identity(row["kind"]) == identity(definition.name)
        and row["version"] == definition.version
        and _drained(row, ownership)
    )


async def commit(
    runtime: TaskRuntime,
    change: Callable[[TaskTx, Tree], object | Awaitable[object]],
    *,
    telemetry: TelemetryContext | None = None,
) -> None:
    from .scheduler import TaskTx, UnsupportedTaskExecution, _state

    async def apply(tx: AsyncTx, current: Tree) -> None:
        ownership = await _capture_async(tx)
        value = change(
            TaskTx(tx, runtime.conversation_id, runtime.task_id),
            cast(Tree, OwnedJson(current).thaw()),
        )
        while inspect.isawaitable(value):
            value = await value
        # A raw internal replacement cannot remove the mark or rewrite the
        # captured record behind this invocation's state-return contract.
        if any(record.id == runtime.task_id for record in tx.staged_tasks()):
            raise UnsupportedTaskExecution("Abort cannot replace its invocation record")
        if not _drained(current, ownership):
            raise UnsupportedTaskExecution(
                "Abort cleanup requires drained foreground work"
            )
        runtime._scheduler._check(runtime._invocation)
        if value is None:
            return
        state = cast(Tree, OwnedJson(value).thaw())
        if not isinstance(state, dict) or state.get("status") != "terminal":
            raise UnsupportedTaskExecution("Abort cleanup requires a terminal outcome")
        TaskRecord(_state(current, state))
        tx.set_task(_state(current, state))

    ignored: object = await runtime._scheduler._gated(
        runtime._invocation,
        cast(Callable[[AsyncTx, Tree], Awaitable[object]], apply),
        telemetry=telemetry,
    )
    del ignored


async def _step(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    *,
    finished: bool = False,
    failure: Exception | None = None,
) -> Tree | None:
    from .scheduler import _run_ending, _state

    async def change(tx: AsyncTx) -> Tree | None:
        record = await tx.task(invocation.task_id)
        row = None if record is None else cast(Tree, record.to_tree())
        with scheduler._guard:
            stopped = (
                scheduler._owner._line_sealed
                or invocation.ended
                or not scheduler._holds(invocation)
            )
        if stopped or row is None or row["state"]["status"] != "running":
            scheduler._end(invocation)
            return None
        ownership = await _capture_async(tx)
        if not running(invocation, row, ownership):
            scheduler._end(invocation)
            # External graph changes cannot turn a caught refusal into forced
            # termination. Retain intent; only a future eligible pass may run.
            if _marked_running(row):
                tx.set_task(
                    _state(
                        row,
                        {"status": "pending", "checkpoint": row["state"]["checkpoint"]},
                    )
                )
            return None
        if not finished:
            return row
        scheduler._end(invocation)
        message = (
            str(failure)
            if failure is not None
            else f"Abort handler of task {row['id']} returned without a terminal outcome"
        )
        from .scheduler_reports import faulted, when_stored

        # Pi: reported once the fault is durable (DE39b).
        fault = failure if failure is not None else RuntimeError(message)
        when_stored(tx, lambda: faulted(scheduler, invocation, fault))
        ending = await _run_ending(tx, row, message)
        tx.set_task(
            _state(
                row,
                {
                    "status": "terminal",
                    "outcome": {"status": "faulted", "error": {"message": message}},
                },
            )
        )
        from .submissions import end_failed_run

        # Pi settleSchedulerOutcome: the run ends ``faulted``.
        await end_failed_run(tx, ending, "faulted", detail=message)
        return None

    try:
        return await scheduler._session.acommit(change, telemetry=invocation.telemetry)
    except BaseException as error:  # noqa: BLE001 - failed decision cannot retry
        scheduler._end(invocation)
        with scheduler._guard:
            closing = scheduler._owner._line_sealed
        if not closing:
            scheduler._session.fail(error)
        return None


async def run(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    from .scheduler import TaskRuntime

    current = await _step(scheduler, invocation)
    if current is None:
        return
    with scheduler._guard:
        admitted = not scheduler._owner._line_sealed and not invocation.ended
    if not admitted:
        return

    async def phase() -> None:
        failure = None
        try:
            await invocation.execution.definition.abort(
                current, TaskRuntime(scheduler, invocation), invocation.context
            )
        except Exception as error:  # noqa: BLE001 - real callback fault commits on line
            failure = error
        await _step(scheduler, invocation, finished=True, failure=failure)

    await scheduler._phases.run(scheduler, invocation, current, phase)
