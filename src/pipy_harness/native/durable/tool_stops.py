"""The ordinary loop's tool stops on the durable loop (DE44i).

The ordinary loop (``native/agent/loop_policy.py``) runs at most
``--tool-budget`` direct tool calls per agent run, 50 by default (a call
over the budget gets ``tool budget exhausted (limit N)`` and does not run),
and fails the run on the third malformed call in a row
(``3 consecutive malformed tool calls``). Pi's durable loop has neither,
so the explicit durable SDK keeps none (a declared difference from Pi,
applied by the ordinary binding only).

The ordinary binding (the ordinary SDK under the durable policy, print and
JSON, RPC and the plain TUI) writes one session document,
``pipy.tool-stops``, when it creates a store; nothing else writes it and it
never changes. Every opener of that store, the explicit durable SDK
included, then applies both stops, so a reopened run counts the same way.
The counts come from the store itself, never from process memory:

- *Budget.* A model-issued call is over the budget when its generation
  already owns ``budget`` model-issued tool tasks with lower IDs (every
  call of a round gets a task in call order, so a malformed or unoffered
  call takes a place too). The tool task settles it in its ``call`` phase
  without running it: a Harness result with the code ``budget_exhausted``.
- *Malformed calls.* When a tool round closes, the run's streak is read
  from its generation's tool tasks in call order: a Harness result
  ``invalid_arguments`` or a run of the tool whose stored outcome has
  ``malformed_arguments`` (its own ``ToolArgumentError``, as in the
  ordinary loop) adds one; a Harness result for an unoffered, unresolved,
  blocked or over-budget call (``tool_unavailable``, ``blocked``,
  ``budget_exhausted``) leaves it; every other result resets it. A Harness
  result is one decided in the call phase: its receipt has no intent, so a
  tool that ran cannot pose as one by its diagnostics. When the streak
  reaches ``malformed`` at any call (a later valid call in the same round
  does not undo it), the run ends like a failure (reason
  ``tool_malformed``) without another request.

Both count per generation, as Pi's ``maxTurns`` does: a run a linked retry
generation continues counts again from that generation's first call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from .documents import Doc, define_doc
from .generation_tasks import TOOL_NAME, unoffered
from .product_values import DurableProductError
from .scheduler import _tasks
from .tool_values import entry_tool_output
from .verified_failure import entry_failure

if TYPE_CHECKING:
    from .scheduler import TaskTx
    from .session_core import SyncTx
    from .storage import Storage

Tree = dict[str, Any]

TOOL_STOPS: Doc[Tree] = define_doc(
    "pipy.tool-stops",
    1,
    "session",
    lambda: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)
# The ordinary defaults (``--tool-budget`` and the loop's malformed limit).
ORDINARY_BUDGET = 50
MALFORMED_LIMIT = 3
# The run end reason and the Harness result code (pipy only).
MALFORMED_REASON = "tool_malformed"
BUDGET_CODE = "budget_exhausted"
# Harness results that neither count as malformed nor reset the streak (the
# ordinary loop's unauthorized, blocked and over-budget calls).
_NEUTRAL = frozenset(("tool_unavailable", "blocked", BUDGET_CODE))


def write_ordinary(tx: SyncTx) -> None:
    """Store the ordinary stops in a store's creation transaction."""
    tx.doc(TOOL_STOPS).update({"budget": ORDINARY_BUDGET, "malformed": MALFORMED_LIMIT})


def stored(storage: Storage) -> Tree | None:
    """The committed stops, ``None`` for a store without them (Pi's
    behaviour); a value no binding writes refuses ``incompatible``."""
    from .inspection_read import peek_document

    found = peek_document(storage, TOOL_STOPS, None)  # type: ignore[arg-type]
    return None if found is None else _valid(found["value"])


async def _stops(tx: TaskTx) -> Tree | None:
    """``stored`` read in a task's transaction."""
    found = await tx.peek_doc(TOOL_STOPS)
    return None if found is None else _valid(found.thaw())


def _valid(value: Any) -> Tree:
    if (
        type(value) is not dict
        or set(value) != {"budget", "malformed"}
        or any(type(v) is not int or v < 1 for v in value.values())
    ):
        raise DurableProductError("incompatible")
    return cast(Tree, value)


async def _model_calls(tx: TaskTx, generation: int) -> list[Tree]:
    """The generation's model-issued tool tasks in call order."""
    rows = await _tasks(tx._tx)
    return sorted(
        (
            row
            for row in rows
            if row.get("owner") == generation
            and row["kind"] == TOOL_NAME
            and type(row.get("input")) is dict
            and row["input"].get("kind") == "model"
        ),
        key=lambda row: int(row["id"]),
    )


async def over_budget(tx: TaskTx, current: Tree) -> int | None:
    """The budget when the model-issued call ``current`` is over it."""
    stops = await _stops(tx)
    if stops is None:
        return None
    earlier = [
        row
        for row in await _model_calls(tx, current["owner"])
        if int(row["id"]) < int(current["id"])
    ]
    return stops["budget"] if len(earlier) >= stops["budget"] else None


def budget_text(budget: int) -> str:
    """The ordinary loop's error text."""
    return f"tool budget exhausted (limit {budget})"


async def malformed_stop(tx: TaskTx, generation: int) -> int | None:
    """The malformed limit when the run's streak reached it at any call:
    a valid call later in the same round does not undo the stop (a round
    settles whole, but the ordinary loop stops at the limit)."""
    stops = await _stops(tx)
    if stops is None:
        return None
    streak = 0
    for row in await _model_calls(tx, generation):
        kind = await _kind(tx, row)
        if kind == "malformed":
            streak += 1
            if streak >= stops["malformed"]:
                return cast(int, stops["malformed"])
        elif kind == "reset":
            streak = 0
    return None


def malformed_detail(limit: int) -> str:
    """The ordinary loop's failure text."""
    return f"{limit} consecutive malformed tool calls"


async def _kind(tx: TaskTx, row: Tree) -> str:
    """``malformed``, ``neutral`` or ``reset`` for a settled call.

    A call the tool ran has an intent in its receipt: it is malformed when
    its stored outcome says so (the tool's ``ToolArgumentError``, as the
    ordinary loop counts it), else it resets the streak, whatever
    diagnostics it reported. A result the Harness decided in the call
    phase has none: an unoffered call, or one whose one error diagnostic
    says it was unresolved, blocked or over the budget, is neutral (the
    ordinary loop's unauthorized and blocked calls); otherwise its stored
    ``malformed_arguments`` decides (``invalid_arguments``, also after a
    hook turned it into a success), and anything else (a restart-limit
    cut-off) resets it."""
    outcome = row["state"].get("outcome", {})
    result = outcome.get("result") if type(outcome) is dict else None
    if type(result) is not dict or type(result.get("entryId")) is not int:
        return "reset"
    found = await tx.entry(result["entryId"])
    if found is None:
        return "reset"
    data = found.to_tree().get("data")
    if entry_failure(data) is not None:
        return "reset"
    full, stored, _call, _key = entry_tool_output(data)
    receipt = data.get("nativeToolReceipt") if type(data) is dict else None
    if type(receipt) is not dict or receipt.get("intent") is not None:
        return "malformed" if stored.malformed_arguments else "reset"
    errors = [
        d.get("code")
        for d in full.get("diagnostics") or ()
        if type(d) is dict and d.get("severity") == "error"
    ]
    if (len(errors) == 1 and errors[0] in _NEUTRAL) or unoffered(row["input"]):
        return "neutral"
    # The flag, not the diagnostic: an afterTool hook may turn the refusal
    # into a success, which drops the diagnostic but keeps the flag.
    return "malformed" if stored.malformed_arguments else "reset"
