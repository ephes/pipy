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
``pipy.tool-stops``, when it creates a store; a fork or clone child it
creates (DE44a2) copies its parent's value, so parent and child stop the
same way. Nothing else writes it and it never changes. Every opener of that store, the explicit durable SDK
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


def write_stops(tx: SyncTx, value: Tree | None) -> None:
    """Store ``value`` (a parent's ``stored`` stops) in a child's creation
    transaction, the ordinary stops for ``None`` (DE44a2)."""
    if value is None:
        write_ordinary(tx)
    else:
        tx.doc(TOOL_STOPS).update(dict(_valid(value)))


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
    """``malformed``, ``neutral`` or ``reset`` for a settled call, in this
    order: an interrupted ending (a call cut off or killed, also at the
    restart limit before an unoffered call was refused) resets the streak;
    an unoffered call is neutral (the ordinary loop's unauthorized call); a
    result the Harness decided in the call phase (its receipt has no
    intent) whose one error diagnostic is ``tool_unavailable``, ``blocked``
    or ``budget_exhausted`` is neutral; otherwise the stored
    ``malformed_arguments`` decides: the Harness's ``invalid_arguments`` or
    the tool's own ``ToolArgumentError``, also after an ``afterTool`` hook
    turned the result into a success (which drops the diagnostic, and a
    short one also the receipt)."""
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
    if full.get("ending") == "interrupted":
        return "reset"
    if unoffered(row["input"]):
        return "neutral"
    receipt = data.get("nativeToolReceipt") if type(data) is dict else None
    errors = [
        d.get("code")
        for d in full.get("diagnostics") or ()
        if type(d) is dict and d.get("severity") == "error"
    ]
    if (
        type(receipt) is dict
        and receipt.get("intent") is None
        and len(errors) == 1
        and errors[0] in _NEUTRAL
    ):
        return "neutral"
    return "malformed" if stored.malformed_arguments else "reset"
