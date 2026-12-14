"""The scheduler's record mirror as its transactions' task graph (DE45g2).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/``
``scheduler.ts`` (the in-memory task maps its passes read, and the
forgotten task chains of ``harness-scheduler-retention``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

Two DE45g findings, one structure (decisions in the DE45 work order,
section DE45g2):

* **F2, no Storage scans per scheduler transaction.** ``scheduler._index``
  is installed in the scheduler's own publication step on the Session line,
  before the next transaction starts, so once the scheduler is open it is
  the committed task table of every later transaction on that line (a held
  commit never writes a table). Scheduler transactions (apply, change,
  candidate selection, drains, nested calls) and DE15's ownership capture
  take their committed graph from it instead of paging every task and
  conversation; the read phase rule of a scan still applies
  (``ReadAfterWrite``) and staged candidates still come from the
  transaction itself, so DE15's coherent line-owned view, its staged
  overlay and its lifecycle checks are unchanged.
* **F1, a bounded mirror.** A task belongs to the chain of its root (walk
  up the owner task, else the owner task of its conversation). When every
  task of a chain is terminal the chain has ended and its records leave
  the mirror, as Pi forgets them. An ended task that owns a conversation,
  and its ancestors, stay as a four-field edge (:class:`_Task`) so that
  every conversation still reaches its root: the graph never misses an
  owner and new work created below an ended chain counts in the right
  scopes. Edges grow with task-owned conversations, as the conversation
  scopes grow with conversations, never with ended tasks. New work below
  an ended chain loads the chain's path back from Storage on the
  publishing line, before any transaction sees it (Pi loads the chain
  before admitting it).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, cast

from .ordinary_ownership import _Conversation, _Task, _task, _wait_facts, _WaitFacts
from .records import ConversationRecord, TaskId, TaskRecord
from .storage import ConversationQuery, TaskQuery

if TYPE_CHECKING:
    from .scheduler import TaskScheduler
    from .session_core import AsyncTx

__all__ = (
    "ChainMirror",
    "graph_conversations",
    "graph_tasks",
    "installed",
    "mirror_of",
    "with_ended",
)

Tree = dict[str, Any]
RECENT = 64  # ended records kept after their chain left the mirror


class ChainMirror:
    """Chain bookkeeping for the scheduler's record mirror; every method
    runs under the scheduler's guard."""

    __slots__ = (
        "edges",
        "facts",
        "owned",
        "projections",
        "ready",
        "recent",
        "seen",
        "_anchors",
        "_kids",
        "_live",
        "_members",
        "_owns",
        "_pins",
        "_reloaded",
        "_root",
        "_waits",
    )

    def __init__(self) -> None:
        # Retained and ended-but-connecting tasks: (conversation, owner,
        # background, terminal), the DE15 graph projection.
        self.edges: dict[int, _Task] = {}
        # Each edge's anchor (owner task, else its conversation's owner task)
        # and how many edges hang on each task: an ended task stays an edge
        # while any edge hangs on it or it owns a conversation.
        self._anchors: dict[int, int | None] = {}
        self._kids: dict[int, int] = {}
        # Wait facts of ended connecting tasks (DE15 capture needs one per node).
        self.facts: dict[int, _WaitFacts] = {}
        # Every task-owned conversation, and the conversations each task owns.
        self.owned: dict[int, ConversationRecord] = {}
        self._owns: dict[int, set[int]] = {}
        self._root: dict[int, int] = {}
        self._members: dict[int, set[int]] = {}  # root -> ids with records
        self._live: dict[int, int] = {}  # root -> non-terminal members
        # A waiting task may wait on any task (an ordinary wait names its
        # targets): the chains it waits on stay while it waits.
        self._waits: dict[int, tuple[int, ...]] = {}  # waiter -> target roots
        self._pins: dict[int, int] = {}  # root -> waits on its tasks
        # DE15's per-record projections of the retained records, keyed by
        # the record they came from; the line's captures refresh them.
        self.projections: dict[int, tuple[Any, ...]] = {}
        self.ready = False
        self.seen = 0  # highest task ID the mirror has installed
        # The records that left the mirror last, in that order, for a wait
        # or a telemetry sample right after the end (bounded). A record
        # loaded back from Storage does not move up when it leaves again.
        self.recent: OrderedDict[int, TaskRecord] = OrderedDict()
        self._reloaded: set[int] = set()

    def rebuild(
        self,
        records: dict[int, TaskRecord],
        conversations: Iterable[ConversationRecord],
        scopes: Mapping[int, _Conversation],
    ) -> None:
        """Open: chain every committed task, then drop the ended chains."""
        for record in conversations:
            self.conversation(record)
        pending = sorted(records)
        while pending:
            # An owner normally precedes its tasks, but ``set_task`` may
            # move a task below a later one: add anchors first.
            later = []
            for id in pending:
                anchor = self._anchor(_task(records[id]), scopes)
                if anchor is None or anchor in self._root:
                    self._add(id, records[id], scopes)
                else:
                    later.append(id)
            if len(later) == len(pending):
                raise RuntimeError(f"Task {later[0]} is below a task the store lacks")
            pending = later
        for id in sorted(records):
            self._wait(records[id], records, scopes, lambda _id: None)
        for root in list(self._live):
            self._settle(root, records, scopes)
        self.ready = True

    def conversation(self, record: ConversationRecord) -> None:
        owner = cast(Tree, record.to_tree()).get("owner")
        if owner is not None:
            self.owned[record.id] = record
            self._owns.setdefault(owner["taskId"], set()).add(record.id)

    def apply(
        self,
        updates: Iterable[TaskRecord],
        conversations: Iterable[ConversationRecord],
        records: dict[int, TaskRecord],
        scopes: Mapping[int, _Conversation],
        load: Callable[[int], TaskRecord | None],
    ) -> None:
        """One publication's rows, after ``records`` and ``scopes`` installed
        them; ``load`` reads an ended task back from Storage."""
        for conversation in conversations:
            self.conversation(conversation)
        touched = set()
        updates = sorted(updates, key=lambda r: r.id)
        for record in updates:
            id = record.id
            edge = _task(record)
            anchor = self._anchor(edge, scopes)
            if anchor is not None and anchor not in records:
                self._restore(anchor, records, scopes, load)
            known = self._root.get(id)
            if known is None:
                touched.add(self._add(id, record, scopes))
                continue
            if id not in self._members.get(known, ()):
                # A connecting edge's record changed: it rejoins its chain
                # until the chain settles again.
                self._members.setdefault(known, set()).add(id)
                self._live.setdefault(known, 0)
                self.facts.pop(id, None)
            if anchor != self._anchors[id]:
                # ``set_task`` moved the task below another owner: relink it
                # and keep both chains as one (a superset never drops work).
                self._unlink(id)
                self._link(id, edge, anchor)
                if anchor is not None and self._root[anchor] != known:
                    known = self._merge(known, self._root[anchor])
            was = not self.edges[id].terminal
            self.edges[id] = edge
            self._live[known] += int(not edge.terminal) - int(was)
            touched.add(known)
        for record in updates:  # after every new task of the publication
            touched.update(self._wait(record, records, scopes, load))
        for root in touched:
            self._settle(self._root.get(root, root), records, scopes)

    def _wait(
        self,
        record: TaskRecord,
        records: dict[int, TaskRecord],
        scopes: Mapping[int, _Conversation],
        load: Callable[[int], TaskRecord | None],
    ) -> tuple[int, ...]:
        """Pin the chains a waiting task waits on; returns the unpinned roots."""
        state = cast(Tree, record.to_tree())["state"]
        on = tuple(state["on"]) if state["status"] == "waiting" else ()
        old = self._waits.pop(record.id, ())
        roots = []
        for target in on:
            root = (
                self._root[target]
                if target in records
                else self._restore(target, records, scopes, load)
            )
            if root is not None:
                roots.append(root)
                self._pins[root] = self._pins.get(root, 0) + 1
        if roots:
            self._waits[record.id] = tuple(roots)
        for root in old:
            left = self._pins[root] - 1
            if left:
                self._pins[root] = left
            else:
                del self._pins[root]
        return old

    def _anchor(self, edge: _Task, scopes: Mapping[int, _Conversation]) -> int | None:
        if edge.owner is not None:
            return edge.owner
        scope = scopes.get(edge.conversation)
        return None if scope is None else scope.owner

    def _link(self, id: int, edge: _Task, anchor: int | None) -> None:
        self.edges[id] = edge
        self._anchors[id] = anchor
        if anchor is not None:
            self._kids[anchor] = self._kids.get(anchor, 0) + 1

    def _unlink(self, id: int) -> None:
        anchor = self._anchors.pop(id)
        if anchor is not None:
            left = self._kids[anchor] - 1
            if left:
                self._kids[anchor] = left
            else:
                del self._kids[anchor]

    def _add(
        self, id: int, record: TaskRecord, scopes: Mapping[int, _Conversation]
    ) -> int:
        edge = _task(record)
        anchor = self._anchor(edge, scopes)
        if anchor is None:
            root = id
        elif anchor in self._root:
            root = self._root[anchor]
        else:
            raise RuntimeError(f"Task {id} is below task {anchor} the mirror lost")
        self._link(id, edge, anchor)
        self._root[id] = root
        self._members.setdefault(root, set()).add(id)
        self._live[root] = self._live.get(root, 0) + int(not edge.terminal)
        self.seen = max(self.seen, id)
        return root

    def _merge(self, source: int, into: int) -> int:
        """Two chains became one (a task moved below another owner)."""
        for id, root in self._root.items():
            if root == source:
                self._root[id] = into
        members = self._members.pop(source, set())
        self._members.setdefault(into, set()).update(members)
        self._live[into] = self._live.get(into, 0) + self._live.pop(source, 0)
        pins = self._pins.pop(source, 0)
        if pins:
            self._pins[into] = self._pins.get(into, 0) + pins
            for waiter, roots in self._waits.items():
                self._waits[waiter] = tuple(into if r == source else r for r in roots)
        return into

    def _restore(
        self,
        id: int,
        records: dict[int, TaskRecord],
        scopes: Mapping[int, _Conversation],
        load: Callable[[int], TaskRecord | None],
    ) -> int | None:
        """Load an ended task's record path back from Storage (new work is
        created below it, or a wait names it); its root, or ``None`` for a
        task Storage does not have."""
        path: list[TaskRecord] = []
        node: int | None = id
        while node is not None and node not in records:
            found = load(node)
            if found is None:
                if node == id and id not in self.edges:
                    return None
                raise RuntimeError(f"Ended task {node} is missing from Storage")
            path.append(found)
            node = self._anchor(_task(found), scopes)
        for found in reversed(path):
            edge = _task(found)
            anchor = self._anchor(edge, scopes)
            root = self._root.get(found.id)
            if root is None:
                root = found.id if anchor is None else self._root[anchor]
                self._root[found.id] = root
                self._link(found.id, edge, anchor)
            records[found.id] = found
            self._reloaded.add(found.id)
            self._members.setdefault(root, set()).add(found.id)
            self._live.setdefault(root, 0)
            self.facts.pop(found.id, None)
        return self._root[id]

    def _settle(
        self,
        root: int,
        records: dict[int, TaskRecord],
        scopes: Mapping[int, _Conversation],
    ) -> None:
        """Drop an ended chain no wait names; keep the edges that connect
        conversations or that another edge hangs on."""
        if self._live.get(root, 0) or root in self._pins:
            return
        self._live.pop(root, None)
        members = self._members.pop(root, set())
        # Peel the leaves: a member that owns no conversation and has no
        # edge below it leaves, which may free its anchor in turn.
        free = [id for id in members if id not in self._owns and id not in self._kids]
        dropped: set[int] = set()
        while free:
            id = free.pop()
            anchor = self._anchors.get(id)
            self._unlink(id)
            del self.edges[id], self._root[id]
            dropped.add(id)
            if (
                anchor in members
                and anchor not in dropped
                and anchor not in self._owns
                and anchor not in self._kids
            ):
                free.append(anchor)
        for id in sorted(members):
            record = records.pop(id)
            self.projections.pop(id, None)
            if id in self._reloaded:
                self._reloaded.discard(id)
            else:
                self.recent[id] = record
                if len(self.recent) > RECENT:
                    self.recent.popitem(last=False)
            if id not in dropped:
                self.facts[id] = _wait_facts(record)

    def conversations_of(self, records: Mapping[int, TaskRecord]) -> list[Tree]:
        """The task-owned conversations a retained task owns or runs in."""
        ids: set[int] = set()
        for id in records:
            ids.update(self._owns.get(id, ()))
            cid = self.edges[id].conversation
            if cid in self.owned:
                ids.add(cid)
        return [cast(Tree, self.owned[cid].to_tree()) for cid in sorted(ids)]

    def sizes(self, records: Mapping[int, TaskRecord]) -> dict[str, int]:
        """What the mirror holds (a diagnostic): records, connecting edges
        of ended tasks, task-owned conversations, live chains and cached
        DE15 projections."""
        return {
            "records": len(records),
            "edges": len(self.edges) - len(records),
            "owned": len(self.owned),
            "chains": len(self._live),
            "projections": len(self.projections),
        }


def mirror_of(tx: AsyncTx) -> TaskScheduler | None:
    """The open scheduler whose mirror is this transaction's committed graph."""
    scheduler = cast("TaskScheduler | None", tx._core._storage._owner._graph)
    if scheduler is None:
        return None
    with scheduler._guard:
        return scheduler if scheduler._chains.ready else None


async def graph_tasks(tx: AsyncTx) -> list[Tree]:
    """Every committed task a scheduler transaction can act on, ascending."""
    scheduler = mirror_of(tx)
    if scheduler is None:
        return [row.to_tree() for row in await _scan(tx.scan_tasks, TaskQuery({}))]
    tx._core._reading("scan_tasks")
    with scheduler._guard:
        index = scheduler._index
        rows = [index[id] for id in sorted(index)]
    return [cast(Tree, row.to_tree()) for row in rows]


async def graph_conversations(tx: AsyncTx) -> list[Tree]:
    """The committed conversations whose ownership a scheduler transaction
    reads: with the mirror, the task-owned ones of retained work (an
    ownerless conversation never names an owner)."""
    scheduler = mirror_of(tx)
    if scheduler is None:
        scan = await _scan(tx.scan_conversations, ConversationQuery({}))
        return [row.to_tree() for row in scan]
    tx._core._reading("scan_conversations")
    with scheduler._guard:
        return scheduler._chains.conversations_of(scheduler._index)


async def _scan(read: Any, query: Any) -> list[Any]:
    result: list[Any] = []
    cursor = None
    while True:
        page = await read(query, 128, cursor)
        result.extend(page.items)
        cursor = page.next
        if cursor is None:
            return result


def committed_graph(
    tx: AsyncTx,
) -> (
    tuple[
        dict[int, TaskRecord],
        dict[int, _Task],
        dict[int, _WaitFacts],
        dict[int, _Conversation],
        dict[int, tuple[Any, ...]],
    ]
    | None
):
    """DE15's committed graph from the mirror, or ``None`` without one:
    retained records, edges of ended connecting tasks with their wait
    facts, every conversation scope, and the projection cache that only
    the Session line's captures use."""
    scheduler = mirror_of(tx)
    if scheduler is None:
        return None
    tx._core._reading("scan_tasks")
    with scheduler._guard:
        chains = scheduler._chains
        records = dict(scheduler._index)
        ended = {id: e for id, e in chains.edges.items() if id not in records}
        scopes = dict(scheduler._conversation_scopes)
        return records, ended, dict(chains.facts), scopes, chains.projections


def installed(
    scheduler: TaskScheduler,
    seq: int,
    updates: list[TaskRecord],
    conversations: list[ConversationRecord],
) -> None:
    """The publication step after the mirror installed ``updates``, under
    the scheduler's guard: chains first (ended ones leave, new work below
    an ended chain loads its path), then the idle scopes over the edges.
    Before open the mirror is not the committed graph yet; open rebuilds
    both."""
    chains = scheduler._chains
    if not chains.ready:
        return
    backend = scheduler._owner._backend
    chains.apply(
        updates,
        conversations,
        scheduler._index,
        scheduler._conversation_scopes,
        lambda id: backend.task(TaskId(id)),
    )
    scheduler._scopes.apply(seq, updates, chains.edges, scheduler._conversation_scopes)


def with_ended(scheduler: TaskScheduler) -> tuple[TaskRecord, ...]:
    """``inspect()``: the mirror's revision plus the ended tasks that left it,
    read from Storage while the Session is usable (a terminal record never
    changes). A task the mirror has not installed yet is newer than that
    revision and stays out. After close the mirror and the ``RECENT`` most
    recently ended tasks remain."""
    with scheduler._guard:
        records = dict(scheduler._index)
        seen = scheduler._chains.seen if scheduler._chains.ready else None
        for id, row in scheduler._chains.recent.items():
            records.setdefault(id, row)
    if seen is not None:
        for row in _ended_rows(scheduler):
            if row.id <= seen:
                records.setdefault(row.id, row)
    return tuple(records[id] for id in sorted(records))


def _ended_rows(scheduler: TaskScheduler) -> list[TaskRecord]:
    """Every terminal task in Storage: through the Session guard, or after a
    failure straight from the still open backend; none after close."""
    from .session import SessionClosedError, SessionFailed
    from .storage import StorageClosedError

    query = TaskQuery({"status": "terminal"})

    def scan(read: Callable[..., Any]) -> list[TaskRecord]:
        rows: list[TaskRecord] = []
        cursor = None
        while True:
            page = read(query, 128, cursor)
            rows.extend(page.items)
            cursor = page.next
            if cursor is None:
                return rows

    try:
        return scan(scheduler._owner._storage.scan_tasks)
    except SessionClosedError:
        return []
    except SessionFailed:
        try:
            return scan(scheduler._owner._backend.scan_tasks)
        except StorageClosedError:
            return []
