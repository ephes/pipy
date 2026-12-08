"""The conversation tree (DE30e): ancestry, fork children and active ranges.

Native; Pi durable 1.5.0 (f9a26365568127461c47a07a37dcb42c140a3ac5) has no
tree read. It stores what the tree is made of: a fork's ``parent``
(``{conversationId, at}``, the inclusive entry through which history is
inherited) and a task-owned conversation's ``owner`` on the conversation
record (types.ts ``ConversationRecord``), and it reads a conversation's
visible history through that ancestry (``latestHeadMarker``,
``latestEntryId``). Its ``ConversationQuery`` filters by owner only, so
the children of a conversation are found here by a scan of the
conversation records.

One read on the Session line returns, for a conversation:

- ``path``: the chain from its root (the first ancestor without a parent)
  down to the conversation itself, each with its fork point;
- ``children``: one page of its forks (conversations whose ``parent`` names
  it) with their fork entries and ownership, in ID order;
- for every branch its :class:`ActiveRange`: the newest visible head
  marker (own or inherited), the entry its head names (where the model
  context starts) and the newest visible entry.

A task-owned conversation without a parent is not a child here: the tree
follows history (forks), not ownership (subagents, DE31).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeVar, cast

from .records import ConversationId, ConversationRecord
from .session_core import Session
from .storage import ConversationQuery, Cursor, EntryQuery, Storage

__all__ = [
    "MAX_CHILDREN_PAGE",
    "ActiveRange",
    "Branch",
    "ChildCursor",
    "Children",
    "ConversationTree",
    "ForkPoint",
    "Owner",
    "achildren",
    "atree",
    "children",
    "tree",
]

T = TypeVar("T")
Order = Literal["ascending", "descending"]
# A children page reads two visibility lookups per child, so it is bounded
# like the Storage scans the native readers use.
MAX_CHILDREN_PAGE = 256
_SCAN_PAGE = 128


@dataclass(frozen=True, slots=True)
class ForkPoint:
    """Pi ``ConversationRecord.parent``: the parent and its inclusive entry."""

    conversation_id: int
    at: int


@dataclass(frozen=True, slots=True)
class Owner:
    """Pi ``ConversationRecord.owner``: the creating task and its conversation."""

    conversation_id: int
    task_id: int


@dataclass(frozen=True, slots=True)
class ActiveRange:
    """Where a branch's model context runs.

    ``marker`` is the newest head marker visible from the conversation (a
    reset, a head write or a compaction summary; its own or inherited
    through a fork point), ``start`` the entry its ``head`` names, where the
    context starts; both ``None`` without a marker, when the context runs
    from the first visible entry. ``latest`` is the newest visible entry,
    ``None`` when the conversation sees none.
    """

    start: int | None
    marker: int | None
    latest: int | None


@dataclass(frozen=True, slots=True)
class Branch:
    """One conversation of the tree."""

    id: int
    parent: ForkPoint | None
    owner: Owner | None
    active: ActiveRange


@dataclass(frozen=True, slots=True)
class ChildCursor:
    """Continues a children scan of ``conversation_id`` after the child
    ``after`` in ``order``."""

    conversation_id: int
    after: int
    order: Order

    def __post_init__(self) -> None:
        _positive(self.conversation_id, "conversation ID")
        _positive(self.after, "cursor position")
        _order(self.order)


@dataclass(frozen=True, slots=True)
class Children:
    """One page of fork children; ``next`` is ``None`` on the last page."""

    items: tuple[Branch, ...]
    next: ChildCursor | None


@dataclass(frozen=True, slots=True)
class ConversationTree:
    """A conversation's place in its tree, read at one point of the line."""

    path: tuple[Branch, ...]
    children: Children

    @property
    def root(self) -> Branch:
        return self.path[0]

    @property
    def branch(self) -> Branch:
        return self.path[-1]


# -- public reads ---------------------------------------------------------


def tree(
    session: Session,
    conversation_id: int,
    limit: int,
    *,
    order: Order = "ascending",
) -> ConversationTree | None:
    """The tree read of ``conversation_id`` with the first ``limit``
    children in ``order``; ``None`` when the conversation does not exist."""
    job = _tree_job(session, conversation_id, limit, order)
    return session.read_on_line(job)


async def atree(
    session: Session,
    conversation_id: int,
    limit: int,
    *,
    order: Order = "ascending",
) -> ConversationTree | None:
    """:func:`tree` from a task."""
    job = _tree_job(session, conversation_id, limit, order)
    return await session.aread_on_line(job)


def children(
    session: Session,
    conversation_id: int,
    limit: int,
    cursor: ChildCursor | None = None,
    *,
    order: Order | None = None,
) -> Children | None:
    """One page of ``conversation_id``'s fork children; ``None`` when the
    conversation does not exist. ``order`` defaults to ``ascending``; with
    a cursor, the cursor's order."""
    job = _children_job(session, conversation_id, limit, cursor, order)
    return session.read_on_line(job)


async def achildren(
    session: Session,
    conversation_id: int,
    limit: int,
    cursor: ChildCursor | None = None,
    *,
    order: Order | None = None,
) -> Children | None:
    """:func:`children` from a task."""
    job = _children_job(session, conversation_id, limit, cursor, order)
    return await session.aread_on_line(job)


# -- jobs (checked before the line, run on it) ----------------------------


def _tree_job(
    session: Session, conversation_id: object, limit: object, order: object
) -> Callable[[], ConversationTree | None]:
    cid = _conversation(conversation_id)
    size = _limit(limit)
    scan = _order(order)
    storage = _storage(session)

    def read() -> ConversationTree | None:
        record = storage.conversation(cid)
        if record is None:
            return None
        path = _path(storage, record)
        return ConversationTree(path, _page(storage, cid, size, scan, None))

    return read


def _children_job(
    session: Session,
    conversation_id: object,
    limit: object,
    cursor: object,
    order: object,
) -> Callable[[], Children | None]:
    cid = _conversation(conversation_id)
    size = _limit(limit)
    after: int | None = None
    if cursor is None:
        scan = _order("ascending" if order is None else order)
    else:
        if type(cursor) is not ChildCursor:
            raise TypeError("Expected a ChildCursor")
        if cursor.conversation_id != cid:
            raise ValueError(
                "The cursor continues the children of another conversation"
            )
        if order is not None and _order(order) != cursor.order:
            raise ValueError(
                f"The cursor continues a {cursor.order} scan; the request asks for {order}"
            )
        scan, after = cursor.order, cursor.after
    storage = _storage(session)

    def read() -> Children | None:
        if storage.conversation(cid) is None:
            return None
        return _page(storage, cid, size, scan, after)

    return read


# -- derivation -----------------------------------------------------------


def _path(storage: Storage, record: ConversationRecord) -> tuple[Branch, ...]:
    chain = [record]
    seen = {record.id}
    while (parent := _parent(record)) is not None:
        found = storage.conversation(ConversationId(parent.conversation_id))
        if found is None or found.id in seen:
            # Storage refuses a fork of an unknown parent; raw Storage writes
            # are not checked as a Session graph.
            raise RuntimeError(f"Conversation {record.id} has a broken ancestry")
        seen.add(found.id)
        chain.append(found)
        record = found
    return tuple(_branch(storage, each) for each in reversed(chain))


def _page(
    storage: Storage, cid: int, limit: int, order: Order, after: int | None
) -> Children:
    """Scan the conversation records for forks of ``cid``.

    A fork's ID is minted after its parent exists and the root's reserved
    ID 1 has no parent, so every child's ID is greater than its parent's:
    an ascending scan starts after ``cid`` and a descending one stops at
    it. ``limit + 1`` matches decide whether a next page exists.
    """
    found: list[ConversationRecord] = []
    position = after
    if position is None and order == "ascending":
        position = cid
    query = ConversationQuery({"order": order})
    done = False
    while not done:
        cursor = None if position is None else Cursor(position, order)
        scanned = storage.scan_conversations(query, _SCAN_PAGE, cursor)
        done = scanned.next is None
        for record in scanned.items:
            if order == "descending" and record.id <= cid:
                done = True
                break
            parent = _parent(record)
            if parent is not None and parent.conversation_id == cid:
                found.append(record)
                if len(found) > limit:
                    done = True
                    break
            position = record.id
    kept = found[:limit]
    items = tuple(_branch(storage, record) for record in kept)
    more = len(found) > limit
    return Children(items, ChildCursor(cid, kept[-1].id, order) if more else None)


def _branch(storage: Storage, record: ConversationRecord) -> Branch:
    cid = record.id
    owner = cast(dict[str, int] | None, record.to_tree().get("owner"))
    marker = storage.find_latest_head_marker(ConversationId(cid))
    newest = storage.scan_entries(
        EntryQuery({"conversationId": cid, "order": "descending"}), 1
    )
    active = ActiveRange(
        start=None if marker is None else cast(int, marker.to_tree()["head"]),
        marker=None if marker is None else marker.id,
        latest=newest.items[0].id if newest.items else None,
    )
    return Branch(
        id=cid,
        parent=_parent(record),
        owner=None
        if owner is None
        else Owner(owner["conversationId"], owner["taskId"]),
        active=active,
    )


def _parent(record: ConversationRecord) -> ForkPoint | None:
    parent = record.to_tree().get("parent")
    if parent is None:
        return None
    value = cast(dict[str, int], parent)
    return ForkPoint(value["conversationId"], value["at"])


# -- checks ---------------------------------------------------------------


def _storage(session: Session) -> Storage:
    if not isinstance(session, Session):
        raise TypeError("Expected a Session")
    return session._owner.storage


def _positive(value: object, what: str) -> int:
    if type(value) is not int or value < 1:
        raise TypeError(f"Expected a positive integer {what}")
    return value


def _conversation(value: object) -> ConversationId:
    return ConversationId(_positive(value, "conversation ID"))


def _limit(value: object) -> int:
    if type(value) is not int:
        raise TypeError("Expected an integer limit")
    if not 1 <= value <= MAX_CHILDREN_PAGE:
        raise ValueError(f"The limit must be between 1 and {MAX_CHILDREN_PAGE}")
    return value


def _order(value: object) -> Order:
    if type(value) is not str or value not in ("ascending", "descending"):
        raise ValueError("The order must be 'ascending' or 'descending'")
    return cast(Order, value)
