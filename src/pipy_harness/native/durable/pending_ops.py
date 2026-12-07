"""Chord ``PendingOps``: one slow consumer's pending operations, folded (DE28b).

Semantics adapted from Pi durable 1.5.0 ``packages/chord/src/delta/pending.ts``
at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

Pure: no Session, no lock. A watch (and the DE28d conversation watch) pushes
each commit's operations while its listener is busy or not started and takes
them, folded, for the next call:

* ``r`` drops everything before it; a batch that starts with ``r`` is kept as
  received, also after an overflow.
* A leaf operation (an append ``a``, or a set ``s`` of a primitive) merges into
  the last pending leaf operation on the same path: ``a`` + ``a`` are joined,
  ``s`` replaces ``s`` or ``a``, ``a`` after a string ``s`` appends into it.
  Any other operation (and an ``s`` of an object or array) clears the leaf
  index, so leaf operations on different paths commute only until then.
* Past ``MAX_PENDING_OPS`` pending operations after folding only "replace with
  the current value" stays pending (``REPLACE``), which the owner turns into
  ``[["r", value]]``.
* One batch alone is kept by reference: a consumer that keeps up never pays for
  folding, and its call carries the batch the commit published.
"""

from __future__ import annotations

import json
from typing import Any, Final, final

from ..agent.json_values import OwnedJson

MAX_PENDING_OPS: Final = 10_000

_NO_OPS: Final = OwnedJson([])


@final
class Replace:
    """What ``take()`` hands over after an overflow: replace with the current value."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "REPLACE"


REPLACE: Final = Replace()

PendingTake = OwnedJson | Replace


@final
class PendingOps:
    """Pending operations of one value for one consumer, in order and folded."""

    __slots__ = ("_batch", "_leaves", "_ops", "_replace")

    def __init__(self) -> None:
        # Exactly one of: nothing, one batch kept as received, the folding list
        # with its leaf index, or the overflow.
        self._batch: OwnedJson | None = None
        self._ops: list[Any] | None = None
        self._leaves: dict[str, int] = {}
        self._replace = False

    def push(self, ops: OwnedJson) -> None:
        """Queue the operations of one commit (an ``OwnedJson`` list)."""
        if ops == _NO_OPS:
            return
        if self._batch is None and self._ops is None and not self._replace:
            self._batch = ops
            return
        thawed = ops.thaw()
        assert type(thawed) is list
        if thawed[0][0] == "r":
            # Drops everything pending, also an overflow; kept as received.
            self._clear()
            self._batch = ops
            return
        if self._replace:
            return
        if self._batch is not None:
            first = self._batch.thaw()
            assert type(first) is list
            self._batch = None
            self._ops = []
            if not self._fold(first):
                return
        self._fold(thawed)

    @property
    def size(self) -> int:
        """Pending operations after folding; 1 once overflowed.

        One batch counts as received, so a single commit larger than
        ``MAX_PENDING_OPS`` counts in full until a second one overflows.
        """
        if self._replace:
            return 1
        if self._batch is not None:
            batch = self._batch.thaw()
            assert type(batch) is list
            return len(batch)
        return 0 if self._ops is None else len(self._ops)

    def take(self) -> PendingTake:
        """Hand over everything pending and start empty."""
        batch, ops, replace = self._batch, self._ops, self._replace
        self._clear()
        if replace:
            return REPLACE
        if batch is not None:
            return batch
        return _NO_OPS if ops is None else OwnedJson(ops)

    def _clear(self) -> None:
        self._batch = self._ops = None
        self._leaves = {}
        self._replace = False

    def _fold(self, ops: list[Any]) -> bool:
        """Fold ``ops`` in; False once the queue overflowed into ``REPLACE``."""
        folded, leaves = self._ops, self._leaves
        assert folded is not None
        for op in ops:
            tag = op[0]
            if tag == "r":
                folded.clear()
                leaves.clear()
            elif tag == "a" or (tag == "s" and _primitive(op[2])):
                if _merge_leaf(op, folded, leaves):
                    continue
            elif leaves:
                leaves.clear()
            folded.append(op)
            if len(folded) > MAX_PENDING_OPS:
                self._clear()
                self._replace = True
                return False
        return True


def _primitive(value: object) -> bool:
    return type(value) is not dict and type(value) is not list


def _merge_leaf(op: list[Any], folded: list[Any], leaves: dict[str, int]) -> bool:
    """Merge ``op`` into the last pending leaf on its path, or index it; True when merged."""
    # Injective: ["a.b"] and ["a", "b"] are distinct keys. A key that merges
    # less (1 and 1.0) only keeps both operations, in order.
    key = json.dumps(op[1])
    at = leaves.get(key)
    if at is not None:
        merged = _merged(folded[at], op)
        if merged is not None:
            folded[at] = merged
            return True
    leaves[key] = len(folded)
    return False


def _merged(previous: list[Any], following: list[Any]) -> list[Any] | None:
    """``following`` folded into ``previous`` (same path), or None."""
    if following[0] == "s":
        return following
    if previous[0] == "a":
        return ["a", previous[1], previous[2] + following[2]]
    # Only a string set takes an append; the tracker never appends to another primitive.
    if type(previous[2]) is str:
        return ["s", previous[1], previous[2] + following[2]]
    return None
