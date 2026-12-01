"""Raw-history entry reads for tasks (DE20d, Pi 1.5 bridge U48).

``TaskRuntime.entries`` pages the raw entries visible from the task's
conversation, fork ancestry included. It is history, not context: head
markers and edits shape only the derived context (``context.py``), so a
compaction summary or a reset never changes what these reads return.
"""

from __future__ import annotations

from .records import SAFE_INTEGER
from .storage import Cursor, EntryQuery

QUERY_KEYS = frozenset({"order", "minEntryId", "maxEntryId"})


# Storage takes any positive safe-integer page size (SQLite clamps its row
# count internally).
MAX_PAGE = SAFE_INTEGER


def task_entry_query(
    conversation_id: int, query: object, limit: object, cursor: object
) -> EntryQuery:
    """The Storage query for one task read; the conversation is the task's.

    ``query`` may set ``order``, ``minEntryId`` and ``maxEntryId``. Head markers
    and edits do not apply, so compaction never changes a page.

    Arguments are checked here, before the guarded Storage read: a Storage
    error inside it fails the whole Session.
    """

    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise ValueError(f"Task entry reads take a page size from 1 to {MAX_PAGE}")
    if cursor is not None and type(cursor) is not Cursor:
        raise TypeError("Expected a cursor from an earlier task entry read")

    fields = {} if query is None else query
    if (
        type(fields) is not dict
        or any(type(key) is not str for key in fields)
        or not set(fields) <= QUERY_KEYS
    ):
        raise TypeError("Task entry reads take only order, minEntryId and maxEntryId")
    return EntryQuery({"conversationId": conversation_id, **fields})
