"""Context at a fork entry (DE30c, Pi 1.5 storage visibility).

A fork sees its parent's entries through the fork entry, and its parent's
ancestry through each earlier fork point; context reads, entry pages and
generation already follow that visibility (DE20, DE27). The inbox's numeric
head rule is native (DE19b): a head write starts the range at a committed
``pi.user`` input, so the next request opens with a user message. In a fork
that input may be inherited: the rule asks for an input *visible* from the
conversation, as Pi's context derivation does, instead of one the
conversation itself appended.
"""

from __future__ import annotations

from typing import Any

from .session_core import AsyncTx, SyncTx, _op, _value

INPUT_KIND = "pi.user"


def visible_input(tx: SyncTx, target: int, cid: int) -> bool:
    """Whether ``target`` is a committed input visible from conversation
    ``cid``: its own, or inherited through a fork point at or after it.

    A table read like ``tx.entry`` (read phase, ID checks). Commits on the
    Session line read the latest committed state, as the inbox's other
    admission reads do; a head never names an entry staged in the same
    commit.
    """
    return _input(_value(tx._core.visible_entry(target, cid)))


async def avisible_input(tx: AsyncTx, target: int, cid: int) -> bool:
    """:func:`visible_input` in an ``acommit()`` transaction, through the
    transaction's backend driver."""
    return _input(await _op(tx._core.visible_entry(target, cid)))


async def avisible_entry(tx: AsyncTx, target: int, cid: int) -> bool:
    """Whether ``target`` is a committed entry visible from conversation
    ``cid`` (any kind), read like :func:`avisible_input` (DE30d: a queued
    compaction summary's head)."""
    return await _op(tx._core.visible_entry(target, cid)) is not None


def _input(found: Any) -> bool:
    return found is not None and found.to_tree()["kind"] == INPUT_KIND
