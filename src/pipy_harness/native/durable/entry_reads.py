"""Raw-history entry reads for tasks (DE20d, Pi 1.5 bridge U48).

``TaskRuntime.entries`` pages the raw entries visible from the task's
conversation, fork ancestry included. It is history, not context: head
markers and edits shape only the derived context (``context.py``), so a
compaction summary or a reset never changes what these reads return.
"""

from __future__ import annotations

from .storage import EntryQuery

QUERY_KEYS = frozenset({"order", "minEntryId", "maxEntryId"})


def task_entry_query(conversation_id: int, query: object) -> EntryQuery:
    """The Storage query for one task read; the conversation is the task's."""

    fields = {} if query is None else query
    if (
        type(fields) is not dict
        or any(type(key) is not str for key in fields)
        or not set(fields) <= QUERY_KEYS
    ):
        raise TypeError("Task entry reads take only order, minEntryId and maxEntryId")
    return EntryQuery({"conversationId": conversation_id, **fields})
