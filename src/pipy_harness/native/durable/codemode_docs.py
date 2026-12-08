"""The documents of a durable codemode call (DE35b; Pi durable 1.5.0
``codemode/codemode.ts``: ``CODEMODE_MODULE_VERSION``, ``Start``,
``CodemodeRunDoc``, ``CodemodeJournalDoc``).

Both are scoped to the codemode call's tool task and retire with it when it
settles (``checkpoint_when`` never checkpoints; terminal tasks retire their
documents):

- ``pi.codemode.run``: ``start``, written once in the call's first commit
  (the module version, ``startedAt``, ``seed``, ``deadline``, the tools and
  namespaces of the DE34c discovery record, the globals,
  ``maxOutputTokens`` and the store's values; ``fingerprint`` once the
  sandbox reported it, before any call is admitted), and ``result``, the
  outcome the call decided, written once, so a rerun returns it without a
  worker.
- ``pi.codemode.journal``: ``entries``, one per delivered result in
  delivery order (``id``, ``at``, ``issuedAfter`` once acknowledged, and a
  global's ``global``: name, arguments and outcome), and ``firstIssued``,
  the count after the script's first run.

See ``docs/specs/2026-12-08-durable-de35-slices.md`` (DE35b).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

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


def start_value(
    *,
    started_at: int,
    seed: int,
    record: Mapping[str, Any],
    timeout_ms: int | None,
    max_output_tokens: int,
    store: Mapping[str, Any],
) -> Tree:
    """The ``start`` a first attempt pins (Pi ``Start``): ``record`` is the
    DE34c discovery record of the call's agent; ``deadline`` only when the
    script's options set ``timeout_ms``."""

    start: Tree = {
        "version": CODEMODE_MODULE_VERSION,
        "startedAt": started_at,
        "seed": seed,
    }
    if timeout_ms is not None:
        start["deadline"] = started_at + timeout_ms
    start["tools"] = list(record["tools"])
    start["namespaces"] = list(record["namespaces"])
    start["globals"] = [{"name": name} for name in GLOBALS]
    start["maxOutputTokens"] = max_output_tokens
    start["store"] = dict(store)
    return start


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
    "RUN_DOC",
    "result_text",
    "start_value",
    "stored_result",
]
