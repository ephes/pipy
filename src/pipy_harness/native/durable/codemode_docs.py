"""The documents of a durable codemode call (DE35b; Pi durable 1.5.0
``codemode/codemode.ts``: ``CODEMODE_MODULE_VERSION``, ``Start``,
``CodemodeRunDoc``, ``CodemodeJournalDoc``, ``CodemodeStoreDoc``).

The run and the journal are scoped to the codemode call's tool task and
retire with it when it settles (``checkpoint_when`` never checkpoints;
terminal tasks retire their documents):

- ``pi.codemode.run``: ``start``, written once in the call's first commit
  (the module version, ``startedAt``, ``seed``, ``deadline``, the tools and
  namespaces of the DE34c discovery record, the globals (each discovery
  helper's ``{name}``, then each declared host global's ``{name, spread}``,
  DE38a1), ``maxOutputTokens``, the pinned script ``limits`` and the store's values
  as the first commit read them from ``pi.codemode.store``;
  ``fingerprint`` once the sandbox reported it, before any call is
  admitted), ``result``, the
  outcome the call decided, written once, so a rerun returns it without a
  worker, with ``details.calls``, one row per tool call the script made
  (DE37b), and ``details.fullOutputPath`` when its output was cut (DE37c),
  and with a successful script's result its store writes,
  ``pendingWrites`` (``deleted`` keys and ``set`` texts, DE37a).
- ``pi.codemode.journal``: ``entries``, one per delivered result in
  delivery order (``id``, ``at``, ``issuedAfter`` once acknowledged, a
  global's ``global``: name, arguments and outcome, and a tool call the
  attempt refused by its arguments alone, ``refusal``: the tool's name and
  the refusal's text), and ``firstIssued``, the count after the script's
  first run. A discovery helper's ``args`` are its arguments by parameter
  name, a declared global's its positional list (``[]`` when the script
  passed none); a call whose arguments are not durable JSON has no
  ``args``.

``pi.codemode.store`` (DE37a) belongs to the conversation: ``values``
maps each key a script stored to the JSON text ``store()`` wrote, as the
host normalized it (DE37 decision 4). It is rewindable, so a fork at an
entry starts from the values as of that entry, and it is checkpointed
after 64 deltas. Only the receipt of a call whose port completed applies a
call's ``pendingWrites`` (:func:`apply_store_writes`, decision 3).

``deadline`` is the effective deadline, always present: ``startedAt`` plus
``timeout_ms`` when the script set it, else plus the configured
``wall_seconds``, else ``null`` (no time limit). ``limits`` holds every
``ScriptLimits`` field but ``wall_seconds``; a rerun runs with those values
and the time left until ``deadline``, whatever is configured now (DE36
decision 9). A start without either field was written before DE36a and is
refused on a rerun.

See ``docs/specs/2026-12-08-durable-de35-slices.md`` (DE35b),
``docs/specs/2026-12-08-durable-de36-slices.md`` (DE36a) and
``docs/specs/2026-12-08-durable-de37-slices.md`` (DE37a).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from typing import Any

from pipy_harness.native.agent.content import (
    ImageContent,
    TextContent,
    ToolResultBlock,
)
from pipy_harness.native.codemode.host_globals import DeclaredGlobal
from pipy_harness.native.codemode.outcome import ScriptLimits, StoreWrites
from pipy_harness.native.codemode.prelude import DISCOVERY_NAMES

from .documents import Doc, define_doc

Tree = dict[str, Any]

# pipy's own counter of what turns stored results into what a script sees
# (result mapping, globals, start data; DE35 decision 13). 2: DE37b's
# result mapping (error properties, Pi's message order, DE37 decision 5).
# 3: DE38a1's declared host globals (start, guest protocol, journal).
CODEMODE_MODULE_VERSION = 3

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

# Pi ``CodemodeStoreDoc``: what scripts ``store()``, per conversation.
STORE_DOC: Doc[Tree] = define_doc(
    "pi.codemode.store",
    1,
    "conversation",
    lambda: {"values": {}},
    history="rewindable",
    fork="asOf",
    checkpoint_when=lambda _value, _ops, info: info.deltas_since_base >= 64,
)

# The run's discovery helpers, keyword arguments kept (decision 6); the
# host's declared globals follow them in a start (DE38a1).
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
    declared: Sequence[DeclaredGlobal] = (),
) -> Tree:
    """The ``start`` a first attempt pins (Pi ``Start``): ``record`` is the
    DE34c discovery record of the call's agent; ``limits`` the configured
    script limits, pinned with the effective ``deadline`` (DE36 decision 9);
    ``declared`` the host's globals, their declarations only (DE38a1)."""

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
    if "pendingNamespaces" in record:
        # Only a start with some has the field (Pi 1.12).
        start["pendingNamespaces"] = list(record["pendingNamespaces"])
    start["globals"] = [{"name": name} for name in GLOBALS] + [
        {"name": item.name, "spread": item.spread} for item in declared
    ]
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


def declared_globals(start: Mapping[str, Any]) -> list[DeclaredGlobal]:
    """The host globals a start declared: its ``globals`` entries with a
    ``spread`` (a discovery helper's has none)."""

    return [
        DeclaredGlobal(entry["name"], entry["spread"])
        for entry in start.get("globals", [])
        if "spread" in entry
    ]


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
    """An outcome the call decided as ``pi.codemode.run`` stores it (Pi's
    ``errorResult``: the text alone, no header); the call adds ``details``
    when it stores it (``details.calls``, DE37b). The script's own outcome
    is stored in Pi's layout (``codemode_output``, DE37c)."""

    return {"output": [{"type": "text", "text": text}], "isError": is_error}


def pending_writes(writes: StoreWrites) -> Tree | None:
    """A successful script's store writes as ``pendingWrites`` holds them,
    or ``None`` when it changed nothing."""

    if not writes:
        return None
    return {"deleted": list(writes.deleted), "set": dict(writes.texts)}


async def apply_store_writes(tx: Any, completed: bool) -> None:
    """The codemode registration's receipt hook (DE37 decision 3): in the
    commit that saves the call's receipt, apply the call's
    ``pendingWrites`` to ``pi.codemode.store``, deletes then sets, only
    when the port completed. A receipt is saved once, so they apply once."""

    if not completed:
        return
    run = await tx.peek_doc(RUN_DOC)
    pending = None if run is None else run.thaw().get("pendingWrites")
    if not pending:
        return
    values = (await tx.doc(STORE_DOC))["values"]
    for key in pending["deleted"]:
        values.pop(key, None)
    for key, text in pending["set"].items():
        values[key] = text


def result_blocks(stored: Mapping[str, Any]) -> tuple[ToolResultBlock, ...]:
    """A stored outcome's blocks when it has an image (DE37c), else none:
    a text-only outcome is its text."""

    output: Sequence[Mapping[str, Any]] = stored["output"]
    if not any(block.get("type") == "image" for block in output):
        return ()
    return tuple(
        ImageContent(str(block["data"]), str(block["mimeType"]))
        if block.get("type") == "image"
        else TextContent(str(block["text"]))
        for block in output
    )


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
    "STORE_DOC",
    "apply_store_writes",
    "declared_globals",
    "pending_writes",
    "pinned_limits",
    "result_blocks",
    "result_text",
    "start_value",
    "stored_result",
]
