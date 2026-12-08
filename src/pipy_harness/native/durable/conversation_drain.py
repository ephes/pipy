"""Awaited child work on an invocation's owned drain (DE31c).

Pi runs a conversation's work beside the invocation that waits for it. The
native scheduler runs one main invocation at a time, so a phase that waits
for work in a conversation its task owns (a handle's ``wait_for_idle``, a
bound submission's ``wait``) registers that conversation here; while it
waits, the invocation's owned drain (DE16, DE24b) reserves the live tasks
of the conversation's ordinary scope as it reserves nested calls. A
conversation below the task's own conversation (DE31f, ``reaches``) is
awaited the same way.

A background invocation in the main slot parks when its wait starts
(DE31i, ``background_lane``): it moves to an owned slot and the main drain
goes on beside it, leaving the awaited scopes to its owned drain. A
background run's wait on its own conversation or an ownerless one parks it
too, and the main drain runs that work (DE31j, ``background_lane.beside``).
Waiting for any other conversation, or a foreground run's wait outside its
reach, whose work nothing could run while the invocation holds the slot,
refuses ``not_supported`` unless the wait is already satisfied.

A generation in a conversation a task owns is a child run: it runs like a
generation of an ownerless conversation (the DE15 boundary in ``_owned``
no longer refuses it). Its owner stays ``completing`` until it ends (DE16).
"""

from __future__ import annotations

import weakref
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from .storage import ConversationQuery, StorageWrite

if TYPE_CHECKING:
    from .definition_generation import DefinitionGeneration
    from .ordinary_ownership import _AsyncOwnedLive
    from .restart_policy import RestartPolicy
    from .scheduler import TaskScheduler, _Invocation
    from .scheduler_timers import Disarm
    from .session_core import AsyncTx, CommitPublication
    from .tasks import Task

    Tree = dict[str, Any]

T = TypeVar("T")

_LIVE = ("pending", "running", "waiting", "sleeping", "completing")
_SETTLED = ("done", "unanswered")
# Who runs the work a wait is for: the waiting invocation's owned drain, the
# main drain beside the parked invocation (DE31j), or nothing.
Route = Literal["owned", "main"] | None

# Conversations each invocation currently awaits, and whether the scope
# crosses background tasks (a handle's ``abort(background=True)``, DE31c2),
# with a count per wait. Only the phase host changes it; an entry lives as
# long as one wait.
_AWAITED: dict[_Invocation, Counter[tuple[int, bool]]] = {}
# The timer that wakes an owned drain for a sleeping awaited task.
_TIMERS: dict[_Invocation, Disarm] = {}
# Per scheduler: the tasks awaited drains reserved, whose runs a published
# abort mark signals as the main run's is (``_observe``), and the commit
# subscription that does it.
_CHILDREN: weakref.WeakKeyDictionary[TaskScheduler, set[int]] = (
    weakref.WeakKeyDictionary()
)


def _owned(record: Tree, tasks: Iterable[Tree], conversations: Iterable[Tree]) -> bool:
    """Conservative DE15 boundary, before a handler or terminal transition.

    A task owning live work or a conversation, or an owned task, is refused
    unless its own authority admits it. A generation in a conversation a
    task owns is a child run (DE31c) and is not refused for that.
    """
    from .generation_tasks import GENERATION_NAME

    id = record["id"]
    if "owner" in record:
        return True
    if any(t.get("owner") == id and t["state"]["status"] in _LIVE for t in tasks):
        return True
    child_run = record["kind"] == GENERATION_NAME
    return any(
        c.get("owner", {}).get("taskId") == id
        or (c["id"] == record["conversationId"] and "owner" in c and not child_run)
        for c in conversations
    )


async def _owns_conversation(tx: AsyncTx, task_id: int) -> bool:
    """Whether a conversation names the task as its owner."""
    query = ConversationQuery({"ownerTaskId": task_id})
    return bool((await tx.scan_conversations(query, 1)).items)


async def tool_capture(tx: AsyncTx, current: Tree) -> _AsyncOwnedLive | None:
    """The ownership graph for a commit of a tool task that owns a
    conversation (DE31d), read before the commit's writes."""
    from .generation_tasks import TOOL_NAME
    from .ordinary_ownership import _capture_async

    if current["kind"] != TOOL_NAME or not await _owns_conversation(tx, current["id"]):
        return None
    return await _capture_async(tx)


async def tool_owners(tx: AsyncTx, rows: list[Tree]) -> bool:
    """Whether a tool task holds its outcome for the conversations it owns,
    or has a mark that reaches them (DE31d): a drain then reads the
    ownership graph to cascade and finalize."""
    from .generation_tasks import TOOL_NAME

    for row in rows:
        if row["kind"] != TOOL_NAME or row["state"]["status"] == "terminal":
            continue
        if row["state"]["status"] == "completing" or (
            row["abortRequested"] and await _owns_conversation(tx, row["id"])
        ):
            return True
    return False


def hold_terminal(
    current: Tree, state: Tree, ownership: _AsyncOwnedLive | None
) -> Tree:
    """Pi ``#commitState``: a terminal state holds as ``completing`` while
    the task's ordinary owned work is live, for an ordinary task or a tool
    task whose call created conversations (DE31d)."""
    from .generation_tasks import TOOL_NAME
    from .records import TaskRecord
    from .scheduler import _ordinary, _state

    if (
        state["status"] != "terminal"
        or ownership is None
        or not (_ordinary(current) or current["kind"] == TOOL_NAME)
        or not ownership.has(current["id"])
    ):
        return state
    # Validate the original terminal intent before translating it; holding
    # must not erase malformed/extra state fields.
    TaskRecord(_state(current, state))
    return {"status": "completing", "outcome": state["outcome"]}


def holds_outcome(row: Tree) -> bool:
    """A ``completing`` task whose held outcome becomes terminal once its
    owned foreground work ended: an ordinary task, or a tool task holding
    for the conversations its call created (DE31d)."""
    from .generation_tasks import TOOL_NAME
    from .scheduler import _ordinary

    return _ordinary(row) or row["kind"] == TOOL_NAME


def owned_pending(owner: _Invocation) -> bool:
    """Whether an owned drain still has requested work; under the guard."""
    return bool(owner.owned_requests or owner.nested_requests or _AWAITED.get(owner))


async def owns(tx: AsyncTx, task_id: int, conversation_id: int) -> bool:
    """Whether walking up from the conversation reaches the task: the
    conversation is in the task's owned subtree."""
    cid: int | None = conversation_id
    seen: set[int] = set()
    while cid is not None:
        found = await tx.conversation(cid)
        owner = None if found is None else cast("Tree", found.to_tree()).get("owner")
        if owner is None:
            return False
        tid: int | None = owner["taskId"]
        cid = None
        while tid is not None:
            if tid == task_id:
                return True
            if tid in seen:
                return False
            seen.add(tid)
            row = await tx.task(tid)
            if row is None:
                return False
            tree = cast("Tree", row.to_tree())
            if "owner" in tree:
                tid = tree["owner"]
            else:
                tid, cid = None, tree["conversationId"]
    return False


async def reaches(tx: AsyncTx, task_id: int, conversation_id: int) -> bool:
    """Whether the task's owned drain may run the conversation's work: the
    conversation is in the task's owned subtree (``owns``), or it lies below
    the task's own conversation through a task owner (DE31f): walking up
    its owner edges ends in the task's conversation, as a background
    subagent's child owned by an anchor task there (Pi example 22). The
    task's own conversation and an ownerless one stay outside."""
    if await owns(tx, task_id, conversation_id):
        return True
    me = await tx.task(task_id)
    if me is None:
        return False
    home = cast("Tree", me.to_tree())["conversationId"]
    cid: int | None = conversation_id
    seen: set[int] = set()
    while cid is not None and cid != home:
        found = await tx.conversation(cid)
        owner = None if found is None else cast("Tree", found.to_tree()).get("owner")
        if owner is None:
            return False
        tid: int | None = owner["taskId"]
        cid = None
        while tid is not None:
            if tid in seen:
                return False
            seen.add(tid)
            row = await tx.task(tid)
            if row is None:
                return False
            tree = cast("Tree", row.to_tree())
            if "owner" in tree:
                tid = tree["owner"]
            else:
                tid, cid = None, tree["conversationId"]
    return bool(cid == home and conversation_id != home)


def _start(scheduler: TaskScheduler, owner: _Invocation) -> None:
    """Run the owner's drain (``_start_owned_drain`` without a request)."""
    import asyncio

    with scheduler._guard:
        if (
            owner.ended
            or owner.mark_published
            or not scheduler._holds(owner)
            or scheduler._owner._line_sealed
        ):
            return
    if owner not in scheduler._owned_drains:
        work = scheduler._drive_owned(owner)
        try:
            driver = asyncio.create_task(work)
        except BaseException as error:  # noqa: BLE001 - the wait loses its driver
            work.close()
            scheduler._session.fail(error)
            return
        if not driver.done():
            scheduler._owned_drains[owner] = driver
    owner.owned_wake.set()


async def awaiting(
    scheduler: TaskScheduler,
    owner: _Invocation,
    conversation_id: int,
    wait: Callable[[], Awaitable[T]],
    *,
    background: bool = False,
) -> T:
    """Run ``wait`` while the owner's drain reserves the conversation's work
    (its background work too when ``background``)."""
    key = (conversation_id, background)
    with scheduler._guard:
        _AWAITED.setdefault(owner, Counter())[key] += 1
    try:
        _start(scheduler, owner)
        from .background_lane import park

        park(scheduler, owner)  # a background run leaves the main slot (DE31i)
        return await wait()
    finally:
        with scheduler._guard:
            counts = _AWAITED[owner]
            counts[key] -= 1
            if counts[key] == 0:
                del counts[key]
            if not counts:
                del _AWAITED[owner]
                disarm = _TIMERS.pop(owner, None)
            else:
                disarm = None
        if disarm is not None:
            disarm()
        owner.owned_wake.set()


def _arm(scheduler: TaskScheduler, owner: _Invocation, until: float | None) -> None:
    """Wake the owner's drain when its earliest awaited sleeper is due."""

    def arm() -> None:
        previous = _TIMERS.pop(owner, None)
        if previous is not None:
            previous()
        with scheduler._guard:
            waiting = owner in _AWAITED
        if until is None or not waiting:
            return
        delay = max(0.0, until - scheduler._now())
        _TIMERS[owner] = scheduler._timers.arm(owner.owned_wake.set, delay)

    scheduler._loop.call_soon_threadsafe(arm)


async def awaited_candidate(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    owner: _Invocation,
    rows: list[Tree],
    occupied: set[int],
    policy: RestartPolicy,
    generation: DefinitionGeneration,
    ownership: _AsyncOwnedLive | None,
) -> tuple[Task[Any, Any, Any], Tree] | None:
    """The next live task of an awaited conversation's ordinary scope."""
    from .generation_run_end import reconcile_run_end
    from .ordinary_ownership import _capture_async
    from .scheduler import _conversations, _due_rows
    from .tool_graph import capture_entries, overlay, reconcile

    with scheduler._guard:
        awaited = tuple(_AWAITED.get(owner, ()))
    if not awaited:
        return None
    if ownership is None:
        # A tool task's child: no ordinary task asked for the graph (DE31d).
        ownership = await _capture_async(tx)
    scope: set[int] = set()
    for cid, crossing in awaited:
        scope.update(ownership.conversation_targets(cid, background=crossing))
    scoped = [row for row in rows if row["id"] in scope]
    if not scoped:
        return None
    conversations = await _conversations(tx)
    entries = {}
    # The main drain's reconciliations and owner finalization, limited to
    # the awaited scope: a child's tool rounds, run ends, held owners.
    if scheduler._tool_execution_enabled(generation):
        entries = await capture_entries(tx, scoped)
        scoped = await reconcile(tx, scoped, entries, conversations)
    scoped = reconcile_run_end(tx, scoped)
    scoped = scheduler._finalize_owned(tx, scoped, ownership)
    due, next_sleep = _due_rows(scoped, scheduler._now())
    _arm(scheduler, owner, next_sleep)
    current = overlay(rows, tx)
    for row in due:
        if row["id"] in occupied or row["state"]["status"] == "terminal":
            continue
        selected = await scheduler._candidate(
            tx,
            row,
            current,
            conversations,
            entries,
            policy,
            generation,
            ownership,
            owner=owner,
        )
        if selected is not None:
            _reserved(scheduler, row["id"])
            return selected
    return None


def _reserved(scheduler: TaskScheduler, task_id: int) -> None:
    """Remember an awaited child; the first one subscribes to marks."""
    children = _CHILDREN.get(scheduler)
    if children is None:
        children = _CHILDREN[scheduler] = set()
        ref = weakref.ref(scheduler)
        scheduler._session._follow_commits(lambda publication: _marks(ref, publication))
    with scheduler._guard:
        children.add(task_id)


def _marks(
    ref: weakref.ref[TaskScheduler], publication: CommitPublication
) -> Callable[[], None] | None:
    """Fence and signal an awaited child's run when its mark is published,
    as ``_observe`` does for the main run; forget children that ended."""
    scheduler = ref()
    children = None if scheduler is None else _CHILDREN.get(scheduler)
    if scheduler is None or not children:
        return None
    signals = []
    for change in publication.changes:
        if (
            type(change) is StorageWrite
            and change.head.type == "task"
            and change.head.id in children
        ):
            value = cast("Tree", change.to_tree()["value"])
            fenced = _fence(scheduler, children, value)
            if fenced is not None:
                signals.append(fenced)
    if not signals:
        return None
    loop = scheduler._loop

    def signal() -> None:
        for invocation in signals:
            scheduler._stop_timers(invocation)
            invocation.context.signal._signal()

    def post() -> None:
        loop.call_soon_threadsafe(signal)

    return post


def _fence(
    scheduler: TaskScheduler, children: set[int], value: Tree
) -> _Invocation | None:
    """Mark a marked child's running invocation as fenced; forget an
    ended child. Under the guard, as ``_observe`` fences the main run."""
    with scheduler._guard:
        if value["state"]["status"] == "terminal":
            children.discard(value["id"])
            return None
        invocation = scheduler._owned_invocations.get(value["id"])
        if (
            not value["abortRequested"]
            or invocation is None
            or invocation.execution.mode != "run"
            or invocation.mark_published
        ):
            return None
        invocation.mark_published = True
        return invocation


async def wait_submission(
    scheduler: TaskScheduler, invocation: _Invocation, sid: int
) -> dict[str, Any]:
    """A bound submission's ``wait``: its settled record (Pi
    ``Submission.wait``), running the conversation's work while it waits."""
    from .background_lane import beside
    from .product_values import DurableProductError
    from .submissions import scoped_record

    scheduler._check(invocation)

    async def read(tx: AsyncTx, _current: Tree) -> tuple[Tree, Route]:
        record = await tx.submission(sid)
        assert record is not None, "admitted submissions are never deleted"
        tree = cast("Tree", record.to_tree())
        if tree["status"] in _SETTLED:
            return tree, "owned"
        return tree, await route(tx, invocation.task_id, tree["conversationId"])

    sample: tuple[Tree, Route] = await scheduler._gated(invocation, read)
    tree, runner = sample
    if tree["status"] in _SETTLED:
        return tree
    if not usable(scheduler, invocation, runner):
        raise DurableProductError("not_supported")
    cid = tree["conversationId"]
    session = scheduler._session

    def initial() -> Tree | None:
        scheduler._check(invocation)
        record = scoped_record(session._owner.storage, cid, sid)
        assert record is not None, "admitted submissions are never deleted"
        value = cast("Tree", record.to_tree())
        return value if value["status"] in _SETTLED else None

    def settled(publication: Any) -> Tree | None:
        scheduler._check(invocation)
        return _settled_write(publication, sid)

    async def follow() -> Tree:
        from .generation_transport import owned_call

        return await session._wait_on_line(lambda: owned_call(initial), settled)

    if runner == "main":
        return await beside(scheduler, invocation, cid, follow)
    return await awaiting(scheduler, invocation, cid, follow)


def _settled_write(publication: Any, sid: int) -> Tree | None:
    """The submission's settled record a publication writes, if any."""
    for change in publication.changes:
        if (
            isinstance(change, StorageWrite)
            and change.head.type == "submission"
            and change.head.id == sid
        ):
            write = change.to_tree()
            value = write["value"]
            if (
                write["type"] == "submission"
                and isinstance(value, dict)
                and value["status"] in _SETTLED
            ):
                return cast("Tree", value)
    return None


async def wait_for_idle(
    scheduler: TaskScheduler, invocation: _Invocation, cid: int
) -> None:
    """A handle's ``wait_for_idle`` (Pi ``ConversationHandle.waitForIdle``):
    no live foreground task in the conversation's ordinary scope."""
    from .background_lane import beside
    from .product_values import DurableProductError

    scheduler._check(invocation)

    async def read(tx: AsyncTx, _current: Tree) -> Route:
        return await route(tx, invocation.task_id, cid)

    runner: Route = await scheduler._gated(invocation, read)

    def idle() -> bool | None:
        scheduler._check(invocation)
        with scheduler._guard:
            return True if scheduler._scopes.idle(cid) else None

    def until_idle() -> Awaitable[bool]:
        return scheduler._session._wait_for_commit(idle)

    if runner != "owned":
        if idle():
            return
        if not usable(scheduler, invocation, runner):
            raise DurableProductError("not_supported")
        await beside(scheduler, invocation, cid, until_idle)
        return
    await awaiting(scheduler, invocation, cid, until_idle)


async def route(tx: AsyncTx, task_id: int, conversation_id: int) -> Route:
    """Who runs the conversation's work while the task waits: its owned
    drain (``reaches``), the main drain beside the parked run (its own or an
    ownerless conversation, DE31j), or nothing (``None``)."""
    from .background_lane import served

    if await reaches(tx, task_id, conversation_id):
        return "owned"
    return "main" if await served(tx, task_id, conversation_id) else None


def usable(scheduler: TaskScheduler, invocation: _Invocation, runner: Route) -> bool:
    """Whether a wait with this route can proceed: the owned drain always,
    the main drain only for a run that is or can be parked."""
    from .background_lane import parkable

    return runner == "owned" or (runner == "main" and parkable(scheduler, invocation))
