"""What an ordinary start stores at its boundary (DE44m).

The ordinary session composes its system prompt at every start (``--system-
prompt``, ``--append-system-prompt``, context files, skills, the settings and
trust of that start) and applies the ``--tool-budget`` of that process. A
durable store keeps both: the request template's system prompt seeds every
run, and ``pipy.tool-stops`` holds the budget. Pi 1.5.0 keeps the
conversation's ``instructions`` and ``maxTurns`` in its stored agent and
changes them with ``configure`` at a run boundary; the ordinary durable
routes do the same: each start configures the store with what it composed,
in one commit before its input is admitted.

* *System prompt.* The header's template takes the new prompt. When a run
  was seeded from the replaced template since the last change, that template
  is kept in ``bindings`` up to the newest task, as a model change keeps it
  (DE43c5), so every run keeps the template it was seeded from (also on
  reopen and recovery); runs seeded later get the new one. With an agent
  (DE44l) the prompt is the agent's section, which renders the template
  its run was seeded from (``PromptInput.seed``). The header is part of
  the recovery catalog's identity, so an open scheduler is rebound to it
  after the commit, as after a model change; while it runs work the
  change refuses ``busy`` before any write.
* *Tool budget.* ``pipy.tool-stops`` takes the new budget; it is read at each
  call decision, so it holds from the next call on, as Pi reads ``maxTurns``.
  A store without stops (the explicit SDK's) is left without them.

An equal value writes nothing, so reopening with the same start changes
nothing.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from .canonical_codec import decode_canonical, encode_canonical
from .product_values import DurableProductError

if TYPE_CHECKING:
    from .session_core import AsyncTx
    from .storage import Storage

Tree = dict[str, Any]


def check_start(system_prompt: object, tool_budget: object) -> None:
    """Refuse a value no ordinary start composes (``invalid_request``)."""
    from pipy_harness.native.agent.loop_policy import MAX_AGENT_TOOL_BUDGET

    if system_prompt is not None and type(system_prompt) is not str:
        raise DurableProductError("invalid_request")
    if tool_budget is not None and (
        type(tool_budget) is not int or not 1 <= tool_budget <= MAX_AGENT_TOOL_BUDGET
    ):
        raise DurableProductError("invalid_request")


def prompt_changes(value: Tree, system_prompt: str | None) -> bool:
    """Whether storing ``system_prompt`` changes the header's template."""
    if system_prompt is None:
        return False
    return bool(_template(value).request.system_prompt != system_prompt)


def start_writes(
    storage: Storage, value: Tree, system_prompt: str | None, tool_budget: int | None
) -> bool:
    """Whether storing the start writes anything (:func:`store_start`)."""
    from .tool_stops import stored

    if prompt_changes(value, system_prompt):
        return True
    stops = None if tool_budget is None else stored(storage)
    return stops is not None and stops["budget"] != tool_budget


def with_prompt(snapshot: Any, system_prompt: str | None) -> Any:
    """``snapshot`` with ``system_prompt`` (``None``: unchanged)."""
    if system_prompt is None:
        return snapshot
    return replace(
        snapshot, request=replace(snapshot.request, system_prompt=system_prompt)
    )


async def store_budget(tx: AsyncTx, storage: Storage, tool_budget: int | None) -> None:
    """The start's tool budget where it differs from the stored one; a store
    without stops (the explicit SDK's) is left without them."""
    from .tool_stops import TOOL_STOPS, stored

    if tool_budget is None:
        return
    stops = stored(storage)
    if stops is not None and stops["budget"] != tool_budget:
        (await tx.doc(TOOL_STOPS)).update(
            {"budget": tool_budget, "malformed": stops["malformed"]}
        )


async def store_start(
    tx: AsyncTx,
    storage: Storage,
    value: Tree,
    system_prompt: str | None,
    tool_budget: int | None,
) -> bool:
    """Write the start's system prompt and tool budget where they differ from
    the committed ones; whether the header (its template) changed."""
    from .inspection_read import tasks
    from .recovery_catalog import HEADER

    changed = prompt_changes(value, system_prompt)
    if changed:
        header = await tx.doc(HEADER)
        kept = list(value.get("bindings", ()))
        newest = max((int(row["id"]) for row in tasks(storage)), default=0)
        if newest > (kept[-1]["through"] if kept else 0):
            # A run was seeded from the template being replaced.
            kept.append(
                {
                    "through": newest,
                    "selection": value["selection"],
                    "template": value["template"],
                }
            )
            header["bindings"] = kept
        header["template"] = encode_canonical(
            with_prompt(_template(value), system_prompt)
        )
    await store_budget(tx, storage, tool_budget)
    return changed


def _template(value: Tree) -> Any:
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

    current = decode_canonical(value["template"])
    if type(current) is not AgentProviderRequestSnapshot:
        raise DurableProductError("incompatible")
    return current


def stored_start(storage: Storage, value: Tree) -> tuple[str, int | None]:
    """The committed system prompt and tool budget (``None``: no stops)."""
    from .tool_stops import stored

    template = cast(Any, decode_canonical(value["template"]))
    stops = stored(storage)
    return template.request.system_prompt, None if stops is None else stops["budget"]


__all__ = [
    "check_start",
    "prompt_changes",
    "start_writes",
    "store_budget",
    "store_start",
    "stored_start",
    "with_prompt",
]
