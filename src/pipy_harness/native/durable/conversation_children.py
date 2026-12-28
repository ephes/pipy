"""Aborts and owned creation from a phase (DE31c2).

Pi durable v1.5.0 (f9a26365): ``boundConversation``'s ``abort`` and a bound
submission's ``abort`` (harness/harness.ts), ``abortConversation``
(harness/scheduler.ts), ``Submissions.abort`` (harness/submissions.ts) and a
task commit's ``createConversation`` with task ownership.

* ``abort_conversation`` marks the live work of a conversation's scope
  (background work too when asked) and withdraws the queued inputs of the
  conversations in scope, in the invocation's gated commit; then it waits on
  the invocation's owned drain (DE31c) for the reached background tasks and
  for the conversation's foreground idle. Only a conversation in the task's
  owned subtree, or below the task's own conversation (DE31f), has work
  the drain can run; a background run that parks has the main drain run
  the work of its own or an ownerless conversation (DE31j). Elsewhere a
  scope with live work refuses ``not_supported`` before any write.
* Reserved work (generations, tool tasks) a conversation abort reaches gets
  its cleanup authority from the plain mark (``plainly_marked``): only a
  conversation abort, a cascade, a nested call's caller or a provider leaf
  abort marks it plainly (DE43c4 extended DE31c2's rule from task-owned
  conversations to every conversation). A phase's handle abort of an
  ownerless conversation from the main drain still refuses
  ``not_supported``: the product aborts its own conversation (DE43c4).
* ``withdraw`` is ``inbox.withdraw`` on an ``AsyncTx``: ``aborted``,
  ``already_placed``, ``settled`` (pinned equal by
  ``tests/durable/test_conversation_children.py``).
* ``TaskConversationTx`` gives ``TaskTx`` ``create_conversation`` (owned by
  the task; the DE30b creation hook runs), ``scan_conversations`` by owner
  task and ``configure`` of a conversation in the owned subtree (DE31e);
  ``create_conversation_task`` (conversation-owned, optionally background)
  and a conversation owned by a task the commit created (DE31f).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

from .records import safe_integer
from .storage import ConversationQuery

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from .agent import AgentChange
    from .conversation_drain import Route
    from .inbox import AbortResult
    from .ordinary_ownership import _AsyncOwnedLive
    from .records import ConversationRecord, EntryRecord
    from .scheduler import TaskScheduler, TaskTx, _Invocation
    from .session_core import AsyncTx

    Tree = dict[str, Any]

Withdrawn = Literal["not_found", "already_placed", "settled", "aborted"]


def in_task_owned(row: Tree, ownership: _AsyncOwnedLive) -> bool:
    """The task's conversation has a task owner (a child conversation)."""
    from .ordinary_ownership import _view

    _tasks, conversations = _view(
        ownership.tx, ownership.tasks, ownership.conversations
    )
    found = conversations.get(row["conversationId"])
    return found is not None and found.owner is not None


def plainly_marked(row: Tree) -> bool:
    """Cleanup authority of a plainly marked task (no ``abortReason``).

    Reserved work (a generation, a tool task) is marked plainly only by a
    conversation abort (the owner's handle, DE31c2, or the host's, DE31h and
    DE43c4, which also reaches an ownerless conversation's generation root),
    an owner's cascade, a nested call's caller (DE25d) or a provider leaf
    abort (an ordinary task while it is marked); each grants its cleanup, so
    the authority is derived from durable state after a restart.
    """
    return bool(row["abortRequested"]) and "abortReason" not in row


def _unauthorized(row: Tree, ownership: _AsyncOwnedLive) -> bool:
    """Reserved work (a generation, a tool task) of an ownerless
    conversation that no ordinary owner's cascade reaches: a phase's handle
    does not abort the product's own run (DE43c4 decision)."""
    from .scheduler import _ordinary

    return (
        not _ordinary(row)
        and not ownership.refuses(row["id"], cascade_only=True)
        and not in_task_owned(row, ownership)
    )


async def _mark(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    tx: AsyncTx,
    cid: int,
    background: bool,
) -> tuple[tuple[int, ...], Route, AbortResult]:
    """Pi ``abortConversation``'s commit, inside the invocation's gate; the
    reached tasks, who runs their cleanup and the withdrawn inputs."""
    from .conversation_drain import route, usable
    from .generation_tasks import generation_migrates
    from .inbox import AbortResult
    from .ordinary_abort import _mark_row, withdraw_inputs
    from .ordinary_ownership import _capture_async
    from .product_values import DurableProductError
    from .records import TaskRecord
    from .scheduler import UnsupportedTaskExecution
    from .task_values import identity

    records: dict[int, TaskRecord] = {}
    ownership = await _capture_async(tx, records=records)
    reached = ownership.conversation_targets(cid, background=background)
    runner = await route(tx, invocation.task_id, cid) if reached else "owned"
    if not usable(scheduler, invocation, runner):
        # Nothing could run that work while the invocation holds the slot.
        raise DurableProductError("not_supported")
    records.update((r.id, r) for r in tx.staged_tasks())
    scheduler._sync_registry()
    with scheduler._guard:
        generation = scheduler._definition_generation
    for id in reached:
        row = cast("Tree", records[id].to_tree())
        if row["state"]["status"] != "completing":
            definition = generation.definitions.get(identity(row["kind"]))
            if (
                definition is not None
                and definition.version != row["version"]
                and not generation_migrates(row, definition)
            ):
                raise UnsupportedTaskExecution(
                    "Conversation abort requires matching task versions"
                )
        _mark_row(tx, row)
    if runner == "main" and any(
        _unauthorized(cast("Tree", records[id].to_tree()), ownership) for id in reached
    ):
        # As the host's abort (DE31h decision 44): the main drain could not
        # clean up reserved work without an ordinary owner's cascade, such
        # as a generation of an ownerless conversation (DE16j). Checked
        # against all staged marks; the refused commit writes nothing.
        raise DurableProductError("not_supported")
    # The mark's commit withdraws the queued inputs of every conversation in
    # scope; queued writes stay.
    withdrawn = await withdraw_inputs(
        tx, ownership.conversations_in_scope(cid, background=background)
    )
    return reached, runner, AbortResult(withdrawn)


async def abort_conversation(
    scheduler: TaskScheduler, invocation: _Invocation, cid: int, background: object
) -> AbortResult:
    """A handle's ``abort`` (Pi ``ConversationHandle.abort``)."""
    from .background_lane import beside
    from .conversation_drain import awaiting, wait_for_idle

    if type(background) is not bool:
        raise TypeError("background must be a bool")
    crossing = background
    scheduler._check(invocation)

    async def change(
        tx: AsyncTx, _current: Tree
    ) -> tuple[tuple[int, ...], Route, AbortResult]:
        return await _mark(scheduler, invocation, tx, cid, crossing)

    marked: tuple[tuple[int, ...], Route, AbortResult] = await scheduler._gated(
        invocation, change
    )
    reached, runner, result = marked
    if crossing and reached:

        def ended() -> bool | None:
            scheduler._check(invocation)
            with scheduler._guard:
                rows = [scheduler._index.get(id) for id in reached]
            return (
                True
                if all(
                    row is None
                    or cast("Tree", row.to_tree())["state"]["status"] == "terminal"
                    for row in rows
                )
                else None
            )

        def until_ended() -> Awaitable[bool]:
            return scheduler._session._wait_for_commit(ended)

        if runner == "main":
            # The main drain runs the reached tasks' cleanup (DE31j).
            await beside(scheduler, invocation, cid, until_ended, background=True)
        else:
            await awaiting(scheduler, invocation, cid, until_ended, background=True)
    await wait_for_idle(scheduler, invocation, cid)
    return result


async def withdraw(tx: AsyncTx, sid: int, cid: int | None = None) -> Withdrawn:
    """``inbox.withdraw`` on an ``AsyncTx`` (Pi ``Submissions.abort``): a
    queued submission settles ``unanswered`` (``aborted``) and leaves the
    inbox; a placed one is ``already_placed``, a settled one ``settled``."""
    from .inbox import INBOX
    from .product_values import DurableProductError

    record = await tx.submission(sid)
    tree = None if record is None else cast("Tree", record.to_tree())
    if tree is None or (cid is not None and tree["conversationId"] != cid):
        return "not_found"
    status = tree["status"]
    if status == "placed":
        return "already_placed"
    if status != "queued":
        return "settled"
    items = (await tx.doc(INBOX, conversation_id=tree["conversationId"]))["items"]
    for index, item in enumerate(items):
        if item["id"] == sid:
            del items[index]
            tx.settle_submission(sid, {"status": "unanswered", "reason": "aborted"})
            return "aborted"
    raise DurableProductError("incompatible")


def _created_here(tx: AsyncTx, task_id: int, conversation_id: int) -> bool:
    """Whether this commit created the task, in the conversation."""
    from .records import TaskId
    from .storage import Storage

    if cast("Storage", tx._core._storage).task(TaskId(task_id)) is not None:
        return False
    return any(
        record.id == task_id
        and cast("Tree", record.to_tree())["conversationId"] == conversation_id
        for record in tx.staged_tasks()
    )


class TaskConversationTx:
    """``TaskTx`` base: conversations the task owns (DE31c2)."""

    __slots__ = ()

    def create_conversation(self, owner_task_id: object = None) -> Any:
        """Pi ``tx.createConversation({ownership: {kind: "task", taskId}})``:
        a conversation this task owns, or (DE31f) one a task this commit
        created in the task's conversation owns, such as example 22's
        anchor; the DE30b creation hook runs (a task-owned conversation
        copies its owner conversation's agent). The commit that ends its
        owner refuses it."""
        from .scheduler import UnsupportedTaskExecution

        tx = cast("TaskTx", self)
        owner = tx._task_id
        if owner_task_id is not None:
            if type(owner_task_id) is not int:
                raise TypeError("owner_task_id must be an int")
            owner = safe_integer(owner_task_id)
            if owner != tx._task_id and not _created_here(
                tx._tx, owner, tx._conversation_id
            ):
                raise UnsupportedTaskExecution(
                    "A conversation owner is this task or a task its commit created"
                )
        return tx._tx.create_conversation({"kind": "task", "taskId": owner})

    def create_conversation_task(
        self, task: object, input: object, *, background: object = False
    ) -> Any:
        """Pi ``tx.createTask(def, input, {ownership: {kind: "conversation"},
        background})`` (DE31f): a task the task's conversation owns, not
        this task, so it outlives the task's own work; with ``background``
        an ordinary abort and idle wait of the conversation stop at it."""
        tx = cast("TaskTx", self)
        if type(background) is not bool:
            raise TypeError("background must be a bool")
        return tx._tx.create_task(
            cast("Any", task),
            input,
            ownership={"kind": "conversation"},
            conversation_id=tx._conversation_id,
            background=background,
        )

    async def entry(self, id: int) -> EntryRecord | None:
        """An entry of the task's conversation or of a conversation in its
        owned subtree, such as a child's answer (DE31d; Pi's ``tx.entry``
        reads any)."""
        from .conversation_drain import reaches
        from .scheduler import UnsupportedTaskExecution

        tx = cast("TaskTx", self)
        record = await tx._tx.entry(id)
        if record is None:
            return None
        cid = cast("Tree", record.to_tree())["conversationId"]
        if cid != tx._conversation_id and not await reaches(tx._tx, tx._task_id, cid):
            raise UnsupportedTaskExecution("Entry is outside the task conversation")
        return record

    async def configure(self, conversation_id: object, change: AgentChange) -> None:
        """Pi ``configure(tx, id, change)`` in a task commit, for the task's
        conversation or one in its owned subtree, such as a child it just
        created (DE31e)."""
        from .agent import aconfigure
        from .conversation_drain import owns
        from .scheduler import UnsupportedTaskExecution

        tx = cast("TaskTx", self)
        if type(conversation_id) is not int:
            raise TypeError("conversation_id must be an int")
        cid = safe_integer(conversation_id)
        # A child this commit created is owned by the task or by a task the
        # commit created (DE31f); only an older one needs the ownership walk
        # (a table read).
        created = any(c.id == cid for c in tx._tx.staged_conversations())
        if (
            cid != tx._conversation_id
            and not created
            and not await owns(tx._tx, tx._task_id, cid)
        ):
            raise UnsupportedTaskExecution(
                "Conversation is outside the task's owned subtree"
            )
        await aconfigure(tx._tx, cid, change)

    async def scan_conversations(
        self, owner_task_id: object = None
    ) -> tuple[ConversationRecord, ...]:
        """Pi ``scanConversations({ownerTaskId})``: the conversations a task
        (by default this one) owns, in ID order."""
        tx = cast("TaskTx", self)
        if owner_task_id is None:
            owner_task_id = tx._task_id
        if type(owner_task_id) is not int:
            raise TypeError("owner_task_id must be an int")
        query = ConversationQuery({"ownerTaskId": safe_integer(owner_task_id)})
        found: list[ConversationRecord] = []
        cursor = None
        while True:
            page = await tx._tx.scan_conversations(query, 128, cursor)
            found.extend(page.items)
            cursor = page.next
            if cursor is None:
                return tuple(found)
