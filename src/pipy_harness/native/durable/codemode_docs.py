"""The documents of a durable codemode call (DE35b; Pi durable 1.5.0
``codemode/codemode.ts``: ``CODEMODE_MODULE_VERSION``, ``Start``,
``CodemodeRunDoc``, ``CodemodeJournalDoc``).

Both are scoped to the codemode call's tool task and retire with it when it
settles (``checkpoint_when`` never checkpoints; terminal tasks retire their
documents):

- ``pi.codemode.run``: ``start``, written once in the call's first commit
  (the module version, ``startedAt``, ``seed``, ``deadline``, the tools and
  namespaces of the DE34c discovery record, the globals,
  ``maxOutputTokens``, the pinned script ``limits`` and the store's values;
  ``fingerprint`` once the sandbox reported it, before any call is
  admitted), and ``result``, the
  outcome the call decided, written once, so a rerun returns it without a
  worker.
- ``pi.codemode.journal``: ``entries``, one per delivered result in
  delivery order (``id``, ``at``, ``issuedAfter`` once acknowledged, a
  global's ``global``: name, arguments and outcome, and a tool call the
  attempt refused by its arguments alone, ``refusal``: the tool's name and
  the refusal's text), and ``firstIssued``, the count after the script's
  first run.

``deadline`` is the effective deadline, always present: ``startedAt`` plus
``timeout_ms`` when the script set it, else plus the configured
``wall_seconds``, else ``null`` (no time limit). ``limits`` holds every
``ScriptLimits`` field but ``wall_seconds``; a rerun runs with those values
and the time left until ``deadline``, whatever is configured now (DE36
decision 9). A start without either field was written before DE36a and is
refused on a rerun.

See ``docs/specs/2026-12-08-durable-de35-slices.md`` (DE35b) and
``docs/specs/2026-12-08-durable-de36-slices.md`` (DE36a).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from typing import Any

from pipy_harness.native.codemode.outcome import ScriptLimits
from pipy_harness.native.codemode.prelude import DISCOVERY_NAMES

from .documents import Doc, define_doc

Tree = dict[str, Any]

# pipy's own counter of what turns stored results into what a script sees
# (result mapping, globals, start data); Pi's is 2 (decision 13).
CODEMODE_MODULE_VERSION = 1

RUN_DOC: Doc[Tree] = define_doc(
    "pi.codemode.run",
    1,
    "task",
    dict,
    # The document retires with its task.
    checkpoint_when=lambda _value, _ops, _info: False,
)

JOURNAL_DOC: Doc[Tree] = define_doc(
    "pi.codemode.journal",
    1,
    "task",
    lambda: {"entries": []},
    # The document retires with its task.
    checkpoint_when=lambda _value, _ops, _info: False,
)

# The run's globals: the discovery helpers, keyword arguments kept
# (decision 6); DE38 adds the ``models`` globals.
GLOBALS: tuple[str, ...] = tuple(DISCOVERY_NAMES)

# The ``ScriptLimits`` fields a start pins; the time limit is its deadline.
LIMIT_FIELDS: tuple[str, ...] = tuple(
    limit.name for limit in fields(ScriptLimits) if limit.name != "wall_seconds"
)


def start_value(
    *,
    started_at: int,
    seed: int,
    record: Mapping[str, Any],
    timeout_ms: int | None,
    max_output_tokens: int,
    store: Mapping[str, Any],
    limits: ScriptLimits,
) -> Tree:
    """The ``start`` a first attempt pins (Pi ``Start``): ``record`` is the
    DE34c discovery record of the call's agent; ``limits`` the configured
    script limits, pinned with the effective ``deadline`` (DE36 decision 9)."""

    if timeout_ms is not None:
        deadline: int | None = started_at + timeout_ms
    elif limits.wall_seconds is not None:
        deadline = started_at + math.ceil(limits.wall_seconds * 1000)
    else:
        deadline = None
    start: Tree = {
        "version": CODEMODE_MODULE_VERSION,
        "startedAt": started_at,
        "seed": seed,
        "deadline": deadline,
    }
    start["tools"] = list(record["tools"])
    start["namespaces"] = list(record["namespaces"])
    start["globals"] = [{"name": name} for name in GLOBALS]
    start["maxOutputTokens"] = max_output_tokens
    start["limits"] = {name: _durable(getattr(limits, name)) for name in LIMIT_FIELDS}
    start["store"] = dict(store)
    return start


# The largest integer durable JSON holds exactly (2^53 - 1).
_MAX_SAFE = 2**53 - 1


def _durable(value: float) -> float:
    """A limit as the start can store it: an integer above 2^53 - 1 is
    pinned as 2^53 - 1, which no run can reach differently (review round
    1); every attempt, the first included, runs with the pinned value.
    Numeric subclasses (an ``IntEnum``) are stored as plain numbers."""

    if isinstance(value, int):
        return min(int(value), _MAX_SAFE)
    return float(value)


def pinned_limits(start: Mapping[str, Any]) -> ScriptLimits | None:
    """The limits a start pinned, without a time limit, or ``None`` for a
    start written before DE36a (no ``deadline`` or no valid ``limits``)."""

    value = start.get("limits")
    if "deadline" not in start or type(value) is not dict:
        return None
    if set(value) != set(LIMIT_FIELDS):
        return None
    try:
        return replace(ScriptLimits(), **value)
    except (TypeError, ValueError):
        return None


def stored_result(text: str, is_error: bool) -> Tree:
    """A decided outcome as ``pi.codemode.run`` stores it (Pi's
    ``ToolExecutionResult`` shape; DE37 adds ``details`` and images)."""

    return {"output": [{"type": "text", "text": text}], "isError": is_error}


def result_text(stored: Mapping[str, Any]) -> str:
    """The text of a stored outcome."""

    output: Sequence[Mapping[str, Any]] = stored["output"]
    return "\n".join(
        str(block["text"]) for block in output if block.get("type") == "text"
    )


__all__ = [
    "CODEMODE_MODULE_VERSION",
    "GLOBALS",
    "JOURNAL_DOC",
    "LIMIT_FIELDS",
    "RUN_DOC",
    "pinned_limits",
    "result_text",
    "start_value",
    "stored_result",
]
