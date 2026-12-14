"""Scoped idle checks (DE31g, Pi 1.5 ``harness-idle-scopes``, P29).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/``
``scheduler.ts`` (``#idle``, ``#settleIdle``, ``#resolveIdleWaiters``, the
``#live``/``#below``/``#roots`` index and ``idleState``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A conversation is idle when no live ordinary foreground task is below it:
walking up from the task (owner task, else its conversation, then the
conversation's owner task) reaches the conversation without crossing a
background task. Terminal tasks between stay edges. This is the
``ordinary_idle`` predicate of DE15; this module keeps it incrementally.

Native spelling (DE31g decisions in the DE31 work order):

* ``IdleScopes`` counts, per conversation, the counted tasks (live, not
  background) below it, and how many counted tasks reach a root
  conversation (the Session-wide scope). A query is a dictionary lookup.
* The scheduler applies each publication's task rows in its own
  publication step, under its guard, with the rows the index held before
  (``apply``); ``rebuild`` runs at open over every record (a check of
  every scope, counted in ``full_builds``). A task's conversation and a
  conversation's owner never change, so a task changes the counts only
  when it starts or stops counting, and then only for the conversations
  above it. Its owner and ``background`` flag can change (``set_task``,
  DE45g2): that changes the paths of every task below it, so such a
  publication counts every record again (``recount``, also counted in
  ``full_builds``); it is rare. A task in or below a stored ownership
  cycle counts in no scope.
* Each counted task keeps the conversations above it (``_paths``); a task
  owned by a counted task shares its owner's path, so a chain created in
  one commit costs one step per task and no recursion. An ended chain
  leaves nothing behind: the index holds only counted tasks and the
  conversations with counted work below them (Pi's forgotten chains). The
  walk up an ended chain reads the scheduler's graph edges, which keep
  every task that connects a conversation to its root even after its
  chain left the record mirror (DE45g2, ``scheduler_graph``), so no
  Storage read is needed.
* ``changed`` names, per publication, the conversations whose idleness
  flipped; kept contexts settle only those (``context_retention.py``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final, cast

from .ordinary_ownership import (
    _Conversation,
    _Task,
    idle_conversations,
    ordinary_idle,
)
from .records import TaskRecord

if TYPE_CHECKING:
    from .scheduler import TaskScheduler

__all__ = ("IdleScopes", "idle_state", "index_sizes")

_Path = tuple[tuple[int, ...], bool]
_NOWHERE: Final[_Path] = ((), False)
# A task in or below an ownership cycle that ``set_task`` stored counts in
# no scope (DE15's capture refuses that graph); a distinct object, so a
# cached path passes it on to every task below.
_CYCLE: Final[_Path] = ((), False)


def _counts(row: Mapping[str, Any]) -> bool:
    return row["state"]["status"] != "terminal" and not row["background"]


class IdleScopes:
    """Live ordinary foreground work per conversation; guarded by the
    scheduler's guard (every method runs under it)."""

    __slots__ = ("_busy", "_paths", "_rooted", "changed", "full_builds")

    def __init__(self) -> None:
        # Counted task -> (conversations above it, whether it reaches a root).
        self._paths: dict[int, _Path] = {}
        self._busy: dict[int, int] = {}
        self._rooted = 0
        self.changed: tuple[int, frozenset[int]] = (-1, frozenset())
        self.full_builds = 0

    def idle(self, conversation_id: int | None) -> bool:
        """``ordinary_idle``: ``None`` is every ownerless conversation."""
        if conversation_id is None:
            return self._rooted == 0
        return conversation_id not in self._busy

    def rebuild(
        self,
        records: Mapping[int, TaskRecord],
        edges: Mapping[int, _Task],
        conversations: Mapping[int, _Conversation],
    ) -> None:
        """Count every record again (open): the one check of every scope."""
        self._paths.clear()
        self._busy.clear()
        self._rooted = 0
        self.full_builds += 1
        for id in sorted(records):
            row = cast(dict[str, Any], records[id].to_tree())
            if _counts(row):
                self._add(id, row, edges, conversations)

    def recount(
        self,
        seq: int,
        records: Mapping[int, TaskRecord],
        edges: Mapping[int, _Task],
        conversations: Mapping[int, _Conversation],
    ) -> None:
        """A publication that moved a task below another owner (DE45g2):
        every cached path below it may change, so count every record again;
        the conversations whose idleness flipped are the change."""
        before = set(self._busy)
        self.rebuild(records, edges, conversations)
        self.changed = (seq, frozenset(before.symmetric_difference(self._busy)))

    def apply(
        self,
        seq: int,
        updates: Iterable[TaskRecord],
        edges: Mapping[int, _Task],
        conversations: Mapping[int, _Conversation],
    ) -> None:
        """One publication's task rows, after the mirror installed them."""
        flipped: set[int] = set()
        # Owners first: a chain created in one commit reuses each owner's path.
        rows = sorted(
            (cast(dict[str, Any], record.to_tree()) for record in updates),
            key=lambda row: cast(int, row["id"]),
        )
        for row in rows:
            id = row["id"]
            counted = id in self._paths
            if _counts(row) == counted:
                continue
            if counted:
                above, rooted = self._paths.pop(id)
                for cid in above:
                    left = self._busy[cid] - 1
                    if left:
                        self._busy[cid] = left
                    else:
                        del self._busy[cid]
                        flipped.add(cid)
                self._rooted -= rooted
            else:
                flipped.update(self._add(id, row, edges, conversations))
        self.changed = (seq, frozenset(flipped))

    def _add(
        self,
        id: int,
        row: Mapping[str, Any],
        edges: Mapping[int, _Task],
        conversations: Mapping[int, _Conversation],
    ) -> list[int]:
        above, rooted = path = self._path(row, edges, conversations)
        self._paths[id] = path
        flipped = []
        for cid in above:
            count = self._busy.get(cid, 0)
            if not count:
                flipped.append(cid)
            self._busy[cid] = count + 1
        self._rooted += rooted
        return flipped

    def _path(
        self,
        row: Mapping[str, Any],
        edges: Mapping[int, _Task],
        conversations: Mapping[int, _Conversation],
    ) -> _Path:
        """The conversations above a task, iteratively (an ended chain may be
        deeper than the recursion limit); a counted ancestor's path ends the walk."""
        found: list[int] = []
        base = _NOWHERE
        owner, cid = row.get("owner"), row["conversationId"]
        seen: set[int] = {row["id"]}
        while True:
            if owner is None:
                found.append(cid)
                conversation = conversations.get(cid)
                if conversation is None:
                    break
                if conversation.owner is None:
                    base = ((), True)
                    break
                owner = conversation.owner
            known = self._paths.get(owner)
            if known is _CYCLE or owner in seen:
                return _CYCLE  # the publication never walks a cycle forever
            if known is not None:
                base = known
                break
            edge = edges.get(owner)
            if edge is None:
                break
            if edge.background:
                # Work below a background task is outside every scope, unless
                # the background task is itself in a cycle.
                if _cyclic(owner, edges, conversations, seen):
                    return _CYCLE
                break
            seen.add(owner)
            owner, cid = edge.owner, edge.conversation
        return (*found, *base[0]), base[1]

    def sizes(self) -> dict[str, int]:
        return {
            "live": len(self._paths),
            "busy": len(self._busy),
            "rooted": self._rooted,
        }


def _cyclic(
    owner: int,
    edges: Mapping[int, _Task],
    conversations: Mapping[int, _Conversation],
    seen: set[int],
) -> bool:
    """Whether walking up from ``owner`` revisits a task of ``seen`` or of
    its own walk (a stored ownership cycle)."""
    walked = set(seen)
    node: int | None = owner
    while node is not None:
        if node in walked:
            return True
        walked.add(node)
        edge = edges.get(node)
        if edge is None:
            return False
        node = edge.owner
        if node is None:
            conversation = conversations.get(edge.conversation)
            node = None if conversation is None else conversation.owner
    return False


def index_sizes(scheduler: TaskScheduler) -> dict[str, int]:
    """What the scope index holds (a test diagnostic, Pi ``indexSizes``):
    counted tasks, conversations with counted work, counted tasks reaching a
    root. All 0 once no foreground work is live."""
    with scheduler._guard:
        return scheduler._scopes.sizes()


def idle_state(scheduler: TaskScheduler) -> dict[str, int]:
    """Pi ``idleState`` (a test diagnostic, computed on demand): kept
    contexts, idle ones, disagreements with a full recompute (a kept
    context's idle period, the expiry order, and every conversation's
    scoped idleness), and the index builds over every record."""
    kept = scheduler._kept
    with kept._lock, scheduler._guard:
        records = tuple(scheduler._index.values())
        conversations = scheduler._conversation_scopes.copy()
        edges = scheduler._chains.edges.copy() if scheduler._chains.ready else None
        scopes = scheduler._scopes
        full = idle_conversations(records, conversations, set(conversations), edges)
        mismatches = sum(scopes.idle(cid) != (cid in full) for cid in conversations)
        mismatches += scopes.idle(None) != ordinary_idle(
            records, conversations, None, edges
        )
        idle = 0
        for cid, entry in kept._kept.items():
            if entry.idle_since is not None:
                idle += 1
            if (entry.idle_since is not None) != (cid in full):
                mismatches += 1
            if kept._order.get(cid) != entry.idle_since:
                mismatches += 1
        previous = float("-inf")
        for cid, since in kept._order.items():
            found = kept._kept.get(cid)
            if since < previous or found is None or found.idle_since != since:
                mismatches += 1
            previous = since
        return {
            "contexts": len(kept._kept),
            "idleContexts": idle,
            "idleMismatches": mismatches,
            "fullIdleChecks": scopes.full_builds,
        }
