"""The ``pi.usage`` ledger in Pi 1.5's spelling (P19u).

Pi stores each bucket entry of ``pi.usage`` as its pi-ai ``Usage``:
``input``, ``output``, ``cacheRead``, ``cacheWrite``, ``totalTokens``,
``cost`` (``input``, ``output``, ``cacheRead``, ``cacheWrite``, ``total``),
then ``cacheWrite1h`` and ``reasoning`` once reported. Native version 2
stores the same keys in the same order. Version 1 (native before P19u)
spelled them ``cache_read``, ``cache_write``, ``total_tokens`` and
``cache_write_1h``; its documents are migrated through the token's
``migrate`` (DE23c): lazily on read, stored as a version 2 base by the
first commit that writes them. ``settlements`` (native's DE18 settlement
keys) is kept as it is.
"""

from __future__ import annotations

from typing import Any

from pipy_harness.native.agent.messages import AgentMessageUsage

from .documents import Doc, define_doc

Tree = Any
USAGE_VERSION = 2
# Pi ``Usage`` and ``Usage.cost`` key order; reported optionals follow.
FIELDS = ("input", "output", "cacheRead", "cacheWrite", "totalTokens", "cost")
OPTIONAL = ("cacheWrite1h", "reasoning")
COST = ("input", "output", "cacheRead", "cacheWrite", "total")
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
    for key in OPTIONAL:
        if (amount := getattr(usage, _NATIVE.get(key, key))) is not None:
            value[key] = amount
    return value


def add_usage(ledger: Any, key: str, usage: Tree) -> None:
    """Pi ``recordUsage`` into ``pi.usage.models``, field by field; an
    optional counter is added once either side reports it."""
    models = ledger["models"]
    if key not in models:
        models[key] = usage
        return
    total = models[key]
    for field, value in usage.items():
        if field == "cost":
            for component, amount in value.items():
                total["cost"][component] += amount
        else:
            total[field] = total.get(field, 0) + value


def _row(row: object) -> Tree:
    if type(row) is not dict or type(row.get("cost")) is not dict:
        raise UsageMigrationError("pi.usage version 1 is not a usage ledger")
    renamed = {_V1.get(key, key): value for key, value in row.items()}
    cost = {_V1.get(key, key): value for key, value in row["cost"].items()}
    known = (*FIELDS, *OPTIONAL)
    value: Tree = {key: renamed[key] for key in known if key in renamed}
    value.update((key, item) for key, item in renamed.items() if key not in known)
    value["cost"] = {key: cost[key] for key in COST if key in cost}
    value["cost"].update((key, item) for key, item in cost.items() if key not in COST)
    return value


def migrate_usage(value: Any, from_version: int) -> Tree:
    """Version 1 -> 2: every bucket entry respelled, nothing else changed."""
    if from_version != 1 or type(value) is not dict:
        raise UsageMigrationError("pi.usage has no migration from this version")
    migrated = dict(value)
    for bucket in ("models", "tools"):
        rows = value.get(bucket, {})
        if type(rows) is not dict:
            raise UsageMigrationError("pi.usage version 1 is not a usage ledger")
        migrated[bucket] = {key: _row(row) for key, row in rows.items()}
    return migrated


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
