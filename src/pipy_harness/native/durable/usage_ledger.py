"""The ``pi.usage`` ledger in Pi 1.5's spelling (P19u).

Pi stores each bucket entry of ``pi.usage`` as its pi-ai ``Usage``:
``input``, ``output``, ``cacheRead``, ``cacheWrite``, ``totalTokens``,
``cost`` (``input``, ``output``, ``cacheRead``, ``cacheWrite``, ``total``),
and ``cacheWrite1h``/``reasoning`` once reported; their order follows the
provider's object. ``cost.totalFromProvider`` is kept from a key's first
record (written only when true natively, see ``add_usage``). Native version 2 stores the same keys in a fixed order at a first write
or migration (the counters, ``cost``, then the optional ones; an optional
counter first reported later is appended); the comparisons check
spelling and values, not key order. Version 1 (native before P19u)
spelled them ``cache_read``, ``cache_write``, ``total_tokens`` and
``cache_write_1h``; its documents are migrated through the token's
``migrate`` (DE23c): lazily on read, stored as a version 2 base by the
first commit that opens them (DE23c). ``settlements`` (native's DE18 settlement
keys) is kept as it is; a version 1 ledger that is not exactly what the
version 1 writer stored (its three buckets, every entry complete and
non-negative, every settlement an entry ID, a positive safe integer) refuses the migration.
"""

from __future__ import annotations

import math
import sys
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentMessageUsage

from .documents import Doc, define_doc
from .records import SAFE_INTEGER

Tree = Any
USAGE_VERSION = 2
# Pi ``Usage`` and ``Usage.cost`` key order; reported optionals follow.
FIELDS = ("input", "output", "cacheRead", "cacheWrite", "totalTokens", "cost")
OPTIONAL = ("cacheWrite1h", "reasoning")
COST = ("input", "output", "cacheRead", "cacheWrite", "total")
# Pi ``Usage.cost.totalFromProvider``, stored only when true (DE45c-R2).
FROM_PROVIDER = "totalFromProvider"
_NATIVE = {
    "cacheRead": "cache_read",
    "cacheWrite": "cache_write",
    "totalTokens": "total_tokens",
    "cacheWrite1h": "cache_write_1h",
}
_V1 = {old: new for new, old in _NATIVE.items()}


class UsageMigrationError(ValueError):
    """A version 1 ``pi.usage`` that is not a usage ledger; payload-free."""


def usage_tree(usage: AgentMessageUsage) -> Tree:
    """One message's usage as Pi stores it."""
    value: Tree = {
        key: getattr(usage, _NATIVE.get(key, key)) for key in FIELDS if key != "cost"
    }
    value["cost"] = {key: getattr(usage.cost, _NATIVE.get(key, key)) for key in COST}
    if usage.cost.total_from_provider:
        value["cost"][FROM_PROVIDER] = True
    for key in OPTIONAL:
        if (amount := getattr(usage, _NATIVE.get(key, key))) is not None:
            value[key] = amount
    return value


def add_usage(ledger: Any, key: str, usage: Tree, bucket: str = "models") -> None:
    """Pi ``recordUsage`` into ``pi.usage.<bucket>``, field by field; an
    optional counter is added once either side reports it, a counter
    stopping at ``2**53 - 1`` and a cost at the largest finite float. A
    key's first
    record is copied whole; Pi ``addUsage`` then sums ``cost.total`` and
    leaves ``totalFromProvider`` as that first record set it."""
    entries = ledger[bucket]
    if key not in entries:
        entries[key] = usage
        return
    total = entries[key]
    for field, value in usage.items():
        if field == "cost":
            for component, amount in value.items():
                if component != FROM_PROVIDER:
                    # Any accepted cost is finite; a sum past the float
                    # range stops at the largest finite one, which the
                    # checkpoint stores (Pi's would be ``Infinity``).
                    summed = total["cost"][component] + amount
                    total["cost"][component] = (
                        summed if math.isfinite(summed) else sys.float_info.max
                    )
        else:
            # A counter stops at Pi's ``Number.MAX_SAFE_INTEGER``: past it
            # Pi's sum is no longer exact and the checkpoint cannot store it.
            total[field] = min(total.get(field, 0) + value, SAFE_INTEGER)


def _number(value: object, kinds: tuple[type, ...]) -> bool:
    """A non-negative finite amount, as the version 1 writer stored."""
    return type(value) in kinds and 0 <= cast(float, value) < math.inf


def _row(row: object) -> Tree:
    """One version 1 entry, checked as the version 1 writer stored it
    (every counter, every cost component, non-negative numbers only), in Pi's spelling
    and the writer's order."""
    counters = ("input", "output", "cache_read", "cache_write", "total_tokens")
    optional = ("reasoning", "cache_write_1h")
    if (
        type(row) is not dict
        or not set(counters) | {"cost"} <= row.keys() <= {*counters, "cost", *optional}
        or not all(_number(row[key], (int,)) for key in row if key != "cost")
        or type(row["cost"]) is not dict
        or set(row["cost"]) != {"input", "output", "cache_read", "cache_write", "total"}
        or not all(_number(item, (int, float)) for item in row["cost"].values())
    ):
        raise UsageMigrationError("pi.usage version 1 is not a usage ledger")
    renamed = {_V1.get(key, key): value for key, value in row.items()}
    value: Tree = {key: renamed[key] for key in (*FIELDS, *OPTIONAL) if key in renamed}
    value["cost"] = {key: row["cost"][_NATIVE.get(key, key)] for key in COST}
    return value


def migrate_usage(value: Any, from_version: int) -> Tree:
    """Version 1 -> 2: every bucket entry respelled, nothing else changed.
    The ledger must be what the version 1 writer stored: exactly the
    ``models``, ``tools`` and ``settlements`` objects, each settlement an
    entry ID."""
    if from_version != 1 or type(value) is not dict:
        raise UsageMigrationError("pi.usage has no migration from this version")
    if value.keys() != {"models", "tools", "settlements"} or not all(
        type(value[bucket]) is dict for bucket in value
    ):
        raise UsageMigrationError("pi.usage version 1 is not a usage ledger")
    if not all(
        type(entry) is int and 1 <= entry <= SAFE_INTEGER
        for entry in value["settlements"].values()
    ):
        raise UsageMigrationError("pi.usage version 1 is not a usage ledger")
    return {
        "models": {key: _row(row) for key, row in value["models"].items()},
        "tools": {key: _row(row) for key, row in value["tools"].items()},
        "settlements": dict(value["settlements"]),
    }


USAGE_DOC: Doc[Tree] = define_doc(
    "pi.usage",
    USAGE_VERSION,
    "conversation",
    lambda: {"models": {}, "tools": {}, "settlements": {}},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
    migrate=migrate_usage,
)
