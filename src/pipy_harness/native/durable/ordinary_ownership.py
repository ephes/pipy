"""Private transaction-local ordinary-owned-live graph queries.

Capture committed projections before writes, then join actual staged authority on
that same SyncTx. The delivered query is neither execution admission nor
assembly validation. A private awaited scheduler consumer now shares these pure
algorithms; strict orphan and built-in model authority remain separate.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Literal, Never, TypeVar, cast, final

from .records import ConversationRecord, Record, TaskRecord
from .session_core import AsyncTx, SyncTx
from .storage import ConversationQuery, Cursor, Page, TaskQuery
from .tx import _id

Node = tuple[str, int]
R = TypeVar("R", bound=Record)
P = TypeVar("P")


def _invalid() -> Never:
    raise ValueError("Invalid ordinary ownership graph")


@dataclass(frozen=True, slots=True)
class _Task:
    conversation: int
    owner: int | None
    background: bool
    terminal: bool


@dataclass(frozen=True, slots=True)
class _WaitFacts:
    failed: bool
    fail_fast: tuple[int, ...] | None
    requested_background_member: bool


@dataclass(frozen=True, slots=True)
class _Conversation:
    owner: int | None
    owner_conversation: int | None


def _failed_outcome(state: dict[str, Any]) -> bool:
    return bool(
        state["status"] in ("completing", "terminal")
        and state["outcome"]["status"] != "completed"
    )


def _fail_fast_wait(row: dict[str, Any]) -> bool:
    from .generation_tasks import GENERATION_NAME, TOOL_NAME

    state = row["state"]
    return bool(
        state["status"] == "waiting"
        and state["policy"] == "failFast"
        and row["kind"] not in (GENERATION_NAME, TOOL_NAME)
    )


def _task(record: TaskRecord) -> _Task:
    row = cast(dict[str, Any], record.to_tree())
    return _Task(
        row["conversationId"],
        row.get("owner"),
        row["background"],
        row["state"]["status"] == "terminal",
    )


def _wait_facts(record: TaskRecord) -> _WaitFacts:
    row = cast(dict[str, Any], record.to_tree())
    return _WaitFacts(
        _failed_outcome(row["state"]),
        tuple(row["state"]["on"]) if _fail_fast_wait(row) else None,
        row["background"]
        and "owner" in row
        and row["abortRequested"]
        and "abortReason" not in row,
    )


def _fail_fast_targets(
    tasks: Mapping[int, _Task], facts: Mapping[int, _WaitFacts]
) -> set[int]:
    targets: set[int] = set()
    for id, member in facts.items():
        # A native directly owned background member can outlive its
        # cancelled waiter. Its durable mark still owns its cleanup.
        if member.requested_background_member and not tasks[id].terminal:
            targets.add(id)
        on = member.fail_fast
        if on and _direct_members(tasks, id, on) and any(facts[t].failed for t in on):
            targets.update(
                t for t in on if not tasks[t].terminal and not facts[t].failed
            )
    return targets


def _conversation(record: ConversationRecord) -> _Conversation:
    row = cast(dict[str, Any], record.to_tree())
    owner = row.get("owner")
    return _Conversation(
        None if owner is None else owner["taskId"],
        None if owner is None else owner["conversationId"],
    )


def _page(
    result: dict[int, P],
    page: Page[R],
    expected: type[R],
    project: Callable[[R], P],
    last: int,
    cursor: Cursor | None,
) -> tuple[int, Cursor | None]:
    """The same strict protocol for synchronous and awaited storage reads."""
    if type(page) is not Page:
        _invalid()
    for record in page.items:
        if type(record) is not expected or record.id <= last:
            _invalid()
        last = record.id
        result[last] = project(record)
    following = page.next
    if following is not None and (
        type(following) is not Cursor
        or not page.items
        or following.order not in (None, "ascending")
        or following.after != last
        or (cursor is not None and following.after <= cursor.after)
    ):
        _invalid()
    return last, following


def _scan(
    fetch: Callable[[Cursor | None], Page[R]],
    expected: type[R],
    project: Callable[[R], P],
) -> dict[int, P]:
    result: dict[int, P] = {}
    cursor = None
    last = 0
    while True:
        last, cursor = _page(result, fetch(cursor), expected, project, last, cursor)
        if cursor is None:
            return result


async def _ascan(
    fetch: Callable[[Cursor | None], Awaitable[Page[R]]],
    expected: type[R],
    project: Callable[[R], P],
) -> dict[int, P]:
    result: dict[int, P] = {}
    cursor = None
    last = 0
    while True:
        page = await fetch(cursor)
        last, cursor = _page(result, page, expected, project, last, cursor)
        if cursor is None:
            return result


def _parents(
    tasks: Mapping[int, _Task], conversations: Mapping[int, _Conversation]
) -> dict[Node, Node | None]:
    if tasks.keys() & conversations.keys():
        _invalid()
    parents: dict[Node, Node | None] = {}
    for id, task in tasks.items():
        if task.conversation not in conversations:
            _invalid()
        if task.owner is None:
            parents[("task", id)] = ("conversation", task.conversation)
        else:
            owner = tasks.get(task.owner)
            if owner is None or owner.conversation != task.conversation:
                _invalid()
            parents[("task", id)] = ("task", task.owner)
    for id, conversation in conversations.items():
        parents[("conversation", id)] = _conversation_parent(conversation, tasks)
    _acyclic(parents)
    return parents


def _graph(
    tasks: Mapping[int, _Task], conversations: Mapping[int, _Conversation]
) -> dict[Node, list[Node]]:
    parents = _parents(tasks, conversations)
    children: dict[Node, list[Node]] = {}
    for node, parent in parents.items():
        if parent is not None:
            children.setdefault(parent, []).append(node)
    return children


def _conversation_parent(
    conversation: _Conversation, tasks: Mapping[int, _Task]
) -> Node | None:
    if conversation.owner is None:
        return None
    owner = tasks.get(conversation.owner)
    if owner is None or owner.conversation != conversation.owner_conversation:
        _invalid()
    return ("task", conversation.owner)


def _acyclic(parents: Mapping[Node, Node | None]) -> None:
    settled: set[Node] = set()
    for node in parents:
        path: set[Node] = set()
        current: Node | None = node
        while current is not None and current not in settled:
            if current in path:
                _invalid()
            path.add(current)
            current = parents[current]
        settled.update(path)


def _candidates(
    tx: SyncTx | AsyncTx, committed: Mapping[int, _Task]
) -> dict[int, _Task]:
    staged = tx.staged_tasks()
    if any(type(record) is not TaskRecord for record in staged):
        _invalid()
    records = {record.id: record for record in staged}
    if len(records) != len(staged):
        _invalid()
    result: dict[int, _Task] = {}
    for id, entry in tx._core._tasks.items():
        if entry.write is None:
            continue
        kind, record = entry.write
        if kind not in ("create", "replace") or records.get(id) is not record:
            _invalid()
        projection = _task(record)
        previous = committed.get(id)
        if kind == "create":
            if previous is not None:
                _invalid()
        elif (
            previous is None
            or previous.terminal
            or (previous.conversation, previous.owner, previous.background)
            != (projection.conversation, projection.owner, projection.background)
        ):
            _invalid()
        result[id] = projection
    if result.keys() != records.keys():
        _invalid()
    return result


@final
class OwnedLiveQuery:
    """Read a complete graph in one genuine synchronous Session transaction."""

    __slots__ = ("_tx", "_tasks", "_conversations")
    _tx: SyncTx
    _tasks: Mapping[int, _Task]
    _conversations: Mapping[int, _Conversation]

    def __init__(self) -> None:
        raise TypeError("Use OwnedLiveQuery.capture(tx)")

    @classmethod
    def capture(cls, tx: SyncTx) -> OwnedLiveQuery:
        if type(tx) is not SyncTx:
            raise TypeError("Expected a SyncTx")
        tx._core._enter()
        tasks = _scan(
            lambda cursor: tx.scan_tasks(
                TaskQuery({"order": "ascending"}), 128, cursor
            ),
            TaskRecord,
            _task,
        )
        conversations = _scan(
            lambda cursor: tx.scan_conversations(
                ConversationQuery({"order": "ascending"}), 128, cursor
            ),
            ConversationRecord,
            _conversation,
        )
        _graph(tasks, conversations)
        query = object.__new__(cls)
        query._tx = tx
        query._tasks = MappingProxyType(tasks)
        query._conversations = MappingProxyType(conversations)
        return query

    def has(self, task_id: int) -> bool:
        self._tx._core._enter()
        id = _id(task_id, "task")
        tasks, conversations = _view(self._tx, self._tasks, self._conversations)
        return _has(tasks, conversations, id)


def _view(
    tx: SyncTx | AsyncTx,
    committed: Mapping[int, _Task],
    conversations: Mapping[int, _Conversation],
) -> tuple[dict[int, _Task], dict[int, _Conversation]]:
    tx._core._enter()
    tasks = {**committed, **_candidates(tx, committed)}
    combined = dict(conversations)
    for record in tx.staged_conversations():
        if type(record) is not ConversationRecord or record.id in combined:
            _invalid()
        combined[record.id] = _conversation(record)
    return tasks, combined


def _has(
    tasks: Mapping[int, _Task], conversations: Mapping[int, _Conversation], id: int
) -> bool:
    children = _graph(tasks, conversations)
    if id not in tasks:
        raise ValueError("Unknown task")
    return _live_below(tasks, children, [("task", id)])


def ordinary_idle(
    records: tuple[TaskRecord, ...],
    conversations: Mapping[int, _Conversation],
    conversation_id: int | None,
    edges: Mapping[int, _Task] | None = None,
) -> bool:
    """``edges``: the scheduler graph's projections, which also connect the
    conversations of ended chains (DE45g2)."""
    tasks = {**(edges or {}), **{row.id: _task(row) for row in records}}
    children = _graph(tasks, conversations)
    roots: list[Node] = [
        ("conversation", id)
        for id, conv in conversations.items()
        if (conv.owner is None if conversation_id is None else id == conversation_id)
    ]
    return not _live_below(tasks, children, roots)


def _live_below(
    tasks: Mapping[int, _Task], children: Mapping[Node, list[Node]], roots: list[Node]
) -> bool:
    pending = [child for root in roots for child in children.get(root, ())]
    while pending:
        node = pending.pop()
        if node[0] == "task":
            task = tasks[node[1]]
            if task.background:
                continue
            if not task.terminal:
                return True
        pending.extend(children.get(node, ()))
    return False


Intent = Literal["cascade", "restart", "hold"]


def _cancellation_intent(record: TaskRecord) -> Intent | None:
    from .generation_tasks import GENERATION_NAME

    # Literal release 1.4 scheduler.ts2399–2407: decided non-completed
    # outcomes and explicit marks are intent; terminal ancestors never cascade.
    row = cast(dict[str, Any], record.to_tree())
    state = row["state"]
    failed = _failed_outcome(state)
    if state["status"] == "terminal" or not (row["abortRequested"] or failed):
        return None
    if row.get("abortReason") == "restart":
        return "cascade" if failed else "restart"
    # A tool task's mark or failed ending cancels what its call owns: its
    # nested calls and the work of the conversations it created (Pi
    # ``failed`` records cancellation intent, DE31d).
    if row["kind"] == GENERATION_NAME:
        return "hold"
    return "cascade"


def _all_wait_on(record: TaskRecord) -> tuple[int, ...]:
    state = cast(dict[str, Any], record.to_tree())["state"]
    return tuple(state["on"]) if state["status"] == "waiting" else ()


def _wait_on(record: TaskRecord) -> tuple[int, ...]:
    row = cast(dict[str, Any], record.to_tree())
    state = row["state"]
    # A marked task waits only for owned work, even for historical failFast.
    return (
        tuple(state["on"])
        if state["status"] == "waiting" and not row["abortRequested"]
        else ()
    )


def _owned_targets(
    children: Mapping[Node, list[Node]],
    tasks: Mapping[int, _Task],
    root: Node,
    walked: set[Node],
    *,
    background: bool = False,
) -> Iterator[int]:
    pending = list(children.get(root, ()))
    while pending:
        node = pending.pop()
        if node in walked:
            continue
        walked.add(node)
        if node[0] == "task":
            task = tasks[node[1]]
            if task.background and not background:
                continue
            if not task.terminal:
                yield node[1]
        # Terminal ownership intermediates and owned conversations remain edges.
        pending.extend(children.get(node, ()))


def _direct_members(
    tasks: Mapping[int, _Task], owner: int, on: tuple[int, ...]
) -> bool:
    return all(id in tasks and tasks[id].owner == owner for id in on)


def _wait_cycle(
    tasks: Mapping[int, _Task],
    children: Mapping[Node, list[Node]],
    waits: Mapping[int, tuple[int, ...]],
    waiter: int,
    targets: list[int],
) -> bool:
    pending = list(targets)
    seen: set[int] = set()
    walked: set[Node] = set()
    while pending:
        id = pending.pop()
        if id == waiter:
            return True
        if id in seen:
            continue
        seen.add(id)
        task = tasks.get(id)
        if task is None or task.terminal:
            continue
        pending.extend(waits[id])
        pending.extend(_owned_targets(children, tasks, ("task", id), walked))
    return False


@dataclass(frozen=True, slots=True)
class _AsyncOwnedLive:
    """Private scheduler consumer of the same graph, tied to one real AsyncTx."""

    tx: AsyncTx
    tasks: Mapping[int, _Task]
    conversations: Mapping[int, _Conversation]
    intentions: Mapping[int, Intent | None]
    waits: Mapping[int, tuple[int, ...]]
    all_waits: Mapping[int, tuple[int, ...]]
    wait_facts: Mapping[int, _WaitFacts]

    def owned_targets(self, task_id: int) -> tuple[int, ...] | None:
        """None for a leaf; an owner may have no live foreground descendants."""
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        children = _graph(tasks, conversations)
        if task_id not in tasks:
            raise ValueError("Unknown task")
        if ("task", task_id) not in children:
            return None
        return tuple(_owned_targets(children, tasks, ("task", task_id), set()))

    def conversation_targets(self, scope: int, *, background: bool) -> tuple[int, ...]:
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        if scope not in conversations:
            raise ValueError(f"Conversation {scope} does not exist")
        return tuple(
            _owned_targets(
                _graph(tasks, conversations),
                tasks,
                ("conversation", scope),
                set(),
                background=background,
            )
        )

    def conversations_in_scope(self, scope: int, *, background: bool) -> list[int]:
        """Pi ``#inScope``: walking up reaches ``scope`` without crossing a
        background task, unless ``background``. The scope itself included."""
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        parents = _parents(tasks, conversations)
        found = []
        for id in conversations:
            node: Node | None = ("conversation", id)
            while node is not None:
                if node == ("conversation", scope):
                    found.append(id)
                    break
                if node[0] == "task" and tasks[node[1]].background and not background:
                    break
                node = parents[node]
        return found

    def conversations_below_cancelled(self) -> list[int]:
        """Pi ``#belowCancelled``: walking up from a conversation finds a live
        owner with cancellation intent before a background owner without it.

        Intent staged in this transaction counts, so a cascade's marks reach
        the conversations below them in the same commit.
        """
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        intentions = dict(self.intentions)
        intentions.update(
            (record.id, _cancellation_intent(record))
            for record in self.tx.staged_tasks()
        )
        if not any(intent is not None for intent in intentions.values()):
            return []
        parents = _parents(tasks, conversations)
        found = []
        for id in conversations:
            node = parents[("conversation", id)]
            while node is not None:
                if node[0] == "task":
                    if intentions.get(node[1]) is not None:
                        found.append(id)
                        break
                    if tasks[node[1]].background:
                        break
                node = parents[node]
        return found

    def cascade_targets(self, owners: list[int]) -> Iterator[int]:
        """Walk overlapping foreground subtrees once on this transaction's overlay."""
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        children = _graph(tasks, conversations)
        walked: set[Node] = set()
        for owner in owners:
            yield from _owned_targets(children, tasks, ("task", owner), walked)

    def root_leaf(self, task_id: int) -> bool:
        """Strict topology only, including terminal children and marked waits.

        The abort consumer separately owns real record/mode/version admission.
        This never weakens the existing unmarked orphan-control predicate.
        """
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        children = _graph(tasks, conversations)
        id = _id(task_id, "task")
        if id not in tasks:
            raise ValueError("Unknown task")
        task = tasks[id]
        waits = dict(self.all_waits)
        waits.update(
            (record.id, _all_wait_on(record)) for record in self.tx.staged_tasks()
        )
        return (
            task.owner is None
            and conversations[task.conversation].owner is None
            and not children.get(("task", id))
            and not any(other != id and id in on for other, on in waits.items())
        )

    def has(self, task_id: int) -> bool:
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        return _has(tasks, conversations, _id(task_id, "task"))

    def _wait_view(
        self,
    ) -> tuple[dict[int, _Task], dict[Node, list[Node]], dict[int, tuple[int, ...]]]:
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        children = _graph(tasks, conversations)
        waits = dict(self.waits)
        waits.update((record.id, _wait_on(record)) for record in self.tx.staged_tasks())
        return tasks, children, waits

    def _wait_facts_view(self) -> Mapping[int, _WaitFacts]:
        staged = self.tx.staged_tasks()
        if not staged:
            return self.wait_facts
        return {**self.wait_facts, **{r.id: _wait_facts(r) for r in staged}}

    def fail_fast_targets(self, tasks: Mapping[int, _Task] | None = None) -> set[int]:
        if tasks is None:
            tasks, _ = _view(self.tx, self.tasks, self.conversations)
        return _fail_fast_targets(tasks, self._wait_facts_view())

    def wait_refusal(
        self, task_id: int, on: tuple[int, ...], *, fail_fast: bool
    ) -> str | None:
        tasks, children, waits = self._wait_view()
        id = _id(task_id, "task")
        if id not in tasks:
            raise ValueError("Unknown task")
        if any(target not in tasks for target in on):
            return "Task wait target does not exist"
        if fail_fast and not _direct_members(tasks, id, on):
            return "A failFast wait requires directly owned tasks"
        # Direct foreground children already hold their owner. Native typed
        # records can also represent owned background tasks; an explicit on
        # edge must not disappear merely because ownership cuts that subtree.
        targets = [
            target
            for target in on
            if not tasks[target].terminal
            and (tasks[target].owner != id or tasks[target].background)
        ]
        if _wait_cycle(tasks, children, waits, id, targets):
            return "Task wait would create a cycle"
        return None

    def waiting_ready(self, task_id: int) -> bool:
        tasks, _, waits = self._wait_view()
        id = _id(task_id, "task")
        if id not in tasks:
            raise ValueError("Unknown task")
        on = self._wait_facts_view()[id].fail_fast
        if on is not None and not _direct_members(tasks, id, on):
            return False
        return all(target in tasks and tasks[target].terminal for target in waits[id])

    def refuses(self, task_id: int, *, cascade_only: bool = False) -> bool:
        tasks, conversations = _view(self.tx, self.tasks, self.conversations)
        parents = _parents(tasks, conversations)
        id = _id(task_id, "task")
        if id not in tasks:
            raise ValueError("Unknown task")
        # A failed wait directly requests its live members, including an
        # explicitly named background task. Their foreground subtrees follow.
        siblings = self.fail_fast_targets(tasks)
        if id in siblings:
            return True
        # An outside intent does not enter a background root's subtree.
        if tasks[id].background:
            return False
        intentions = dict(self.intentions)
        intentions.update(
            (record.id, _cancellation_intent(record))
            for record in self.tx.staged_tasks()
        )
        node = parents[("task", id)]
        while node is not None:
            if node[0] == "task":
                if node[1] in siblings:
                    return True
                intent = intentions[node[1]]
                if (
                    intent in ("cascade", "restart")
                    or intent is not None
                    and not cascade_only
                ):
                    return True
                # Its own intent applies above; only outside intent is cut.
                if tasks[node[1]].background:
                    return False
            node = parents[node]
        return False


def _projections(
    record: TaskRecord,
) -> tuple[_Task, Intent | None, tuple[int, ...], tuple[int, ...], _WaitFacts]:
    """What DE15's capture projects of one record; a committed record never
    changes, so the mirror keeps it until the record is replaced."""
    return (
        _task(record),
        _cancellation_intent(record),
        _wait_on(record),
        _all_wait_on(record),
        _wait_facts(record),
    )


async def _capture_async(
    tx: AsyncTx,
    *,
    records: dict[int, TaskRecord] | None = None,
    targets: tuple[int, ...] = (),
) -> _AsyncOwnedLive:
    """``targets``: tasks the caller asks about that may have ended and left
    the scheduler's mirror (DE45g2); their path is read in the transaction."""
    if type(tx) is not AsyncTx:
        raise TypeError("Expected an AsyncTx")
    tx._core._enter()
    intentions: dict[int, Intent | None] = {}
    waits: dict[int, tuple[int, ...]] = {}
    all_waits: dict[int, tuple[int, ...]] = {}
    wait_facts: dict[int, _WaitFacts] = {}

    def project(record: TaskRecord) -> _Task:
        if records is not None:
            records[record.id] = record
        id = record.id
        task, intentions[id], waits[id], all_waits[id], wait_facts[id] = _projections(
            record
        )
        return task

    from .scheduler_graph import committed_graph

    graph = committed_graph(tx)  # the open scheduler's line mirror (DE45g2)
    if graph is None:
        tasks = await _ascan(
            lambda cursor: tx.scan_tasks(
                TaskQuery({"order": "ascending"}), 128, cursor
            ),
            TaskRecord,
            project,
        )
        conversations = await _ascan(
            lambda cursor: tx.scan_conversations(
                ConversationQuery({"order": "ascending"}), 128, cursor
            ),
            ConversationRecord,
            _conversation,
        )
    else:
        retained, ended, facts, scopes, cache = graph
        tasks = {}
        fresh: dict[int, tuple[Any, ...]] = {}
        for id in sorted({*retained, *ended}):
            if id in retained:
                record = retained[id]
                hit = cache.get(id)
                if hit is None or hit[0] is not record:
                    hit = (record, *_projections(record))
                fresh[id] = hit
                if records is not None:
                    records[id] = record
                _, tasks[id], intentions[id], waits[id], all_waits[id] = hit[:5]
                wait_facts[id] = hit[5]
                continue
            # An ended task only connects: no intent, no wait (DE15 facts).
            tasks[id] = ended[id]
            intentions[id], waits[id], all_waits[id] = None, (), ()
            wait_facts[id] = facts[id]
        cache.clear()  # only retained records keep a projection
        cache.update(fresh)
        conversations = {id: scopes[id] for id in sorted(scopes)}
        await _ended_paths(tx, targets, tasks, conversations, project)
    _graph(tasks, conversations)
    return _AsyncOwnedLive(
        tx,
        MappingProxyType(tasks),
        MappingProxyType(conversations),
        MappingProxyType(intentions),
        MappingProxyType(waits),
        MappingProxyType(all_waits),
        MappingProxyType(wait_facts),
    )


async def with_ended_targets(
    ownership: _AsyncOwnedLive, state: object
) -> _AsyncOwnedLive:
    """A wait may name a task whose chain ended and left the scheduler's
    graph (DE45g2): add each such terminal target and its ended ancestors,
    read from committed state. A terminal record never changes, so after
    the change's writes this read returns what a read before them would."""
    if type(state) is not dict or state.get("status") != "waiting":
        return ownership
    on = state.get("on")
    tasks = dict(ownership.tasks)
    core = ownership.tx._core

    async def committed(id: int) -> TaskRecord | None:
        from .session_core import _op

        return await _op(core._run(core._committed(id)))  # on the tx driver

    for target in on if type(on) is list else ():
        if type(target) is not int or target <= 0 or target in tasks:
            continue
        record = await committed(target)
        if record is None or not _task(record).terminal:
            continue  # unknown, or created by this change: refused as before
        node: int | None = target
        while node is not None and node not in tasks:
            found = await committed(node)
            if found is None:
                break
            task = tasks[node] = _task(found)
            node = task.owner
            if node is None:
                scope = ownership.conversations.get(task.conversation)
                node = None if scope is None else scope.owner
    if len(tasks) == len(ownership.tasks):
        return ownership
    return replace(ownership, tasks=MappingProxyType(dict(sorted(tasks.items()))))


async def _ended_paths(
    tx: AsyncTx,
    targets: tuple[int, ...],
    tasks: dict[int, _Task],
    conversations: Mapping[int, _Conversation],
    project: Callable[[TaskRecord], _Task],
) -> None:
    """Read an asked-about ended task and its ended ancestors (keyed reads
    in the transaction) until the walk meets the mirror's graph, and the
    tasks of the conversations its ended subtree can reach (an owner's leaf
    status decides an abort request)."""
    for target in targets:
        if target not in tasks:
            await _ended_below(tx, target, tasks, conversations, project)
        node: int | None = target
        while node is not None and node not in tasks:
            record = await tx.task(node)
            if record is None:
                break  # an unknown task stays unknown
            task = tasks[node] = project(record)
            node = task.owner
            if node is None:
                scope = conversations.get(task.conversation)
                node = None if scope is None else scope.owner
    ordered = dict(sorted(tasks.items()))
    tasks.clear()
    tasks.update(ordered)


async def _ended_below(
    tx: AsyncTx,
    target: int,
    tasks: dict[int, _Task],
    conversations: Mapping[int, _Conversation],
    project: Callable[[TaskRecord], _Task],
) -> None:
    """An ended task's descendants share its conversation or live in
    conversations owned below it: read the tasks of those conversations
    (over-approximated: every task read may own the next conversation)."""
    record = await tx.task(target)
    if record is None:
        return
    reached, pending, read = {target}, [project(record).conversation], set()
    while pending:
        scope = pending.pop()
        if scope in read:
            continue
        read.add(scope)
        cursor: Cursor | None = None
        while True:
            page = await tx.scan_tasks(
                TaskQuery({"conversationId": scope}), 128, cursor
            )
            for row in page.items:
                tasks.setdefault(row.id, project(row))
                reached.add(row.id)
            cursor = page.next
            if cursor is None:
                break
        pending.extend(
            id
            for id, conversation in conversations.items()
            if conversation.owner in reached and id not in read
        )


def idle_conversations(
    records: tuple[TaskRecord, ...],
    conversations: Mapping[int, _Conversation],
    ids: set[int],
    edges: Mapping[int, _Task] | None = None,
) -> set[int]:
    """The conversations of ``ids`` that :func:`ordinary_idle` finds idle,
    against one task graph (DE27f kept contexts)."""
    tasks = {**(edges or {}), **{row.id: _task(row) for row in records}}
    children = _graph(tasks, conversations)
    return {
        id for id in ids if not _live_below(tasks, children, [("conversation", id)])
    }
