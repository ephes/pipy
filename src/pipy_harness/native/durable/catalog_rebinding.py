"""A changed tool catalog at a run boundary on the ordinary routes (DE44p).

Pi durable 1.5.0 (``f9a26365``) stores no tool catalog: each generation's
``prepare`` plans the ``pi.system`` entries that make the transcript's tools
equal the agent's current tools (``planTools``), and a tool call resolves
against the current agent (``resolveTool``). A durable store here binds its
catalog (DE44i, DE44l): the header's ``tools`` (each tool's declaration,
implementation and revision) and the request template's offered tools,
which seed every run. The ordinary routes change it as a model change does
(DE43c5), per run instead of per request:

* *At a run boundary.* An ordinary open whose catalog differs from the
  store's rebinds the header in one commit when no task is live: the
  header's ``tools`` and the template's offered tools become the open's.
  With a live task (a run a kill left unfinished) the rebind waits for the
  boundary after that run (the next admission or the queued input's start);
  on an imported store not yet seeded it commits with the seeding
  admission, whose write must come first (DE41).
* *Earlier runs keep theirs.* When a run was seeded from the replaced
  template, the template is kept in ``bindings`` up to the newest task, now
  with the catalog it was bound with (``tools``); a binding a model or
  prompt change kept shared the header's catalog and takes it along.

An equal catalog writes nothing.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, cast

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .execution_support import ExecutionSupport
from .product_values import DurableProductError

Tree = dict[str, Any]


def catalog_differs(value: Tree, current: Tree) -> bool:
    """Whether the header ``value`` binds another catalog than ``current``
    (the open's ``ExecutionSupport`` tree)."""
    saved = ExecutionSupport(value["tools"]).to_tree()
    return OwnedJson(saved) != OwnedJson(ExecutionSupport(current).to_tree())


def rebind_catalog(header: Any, value: Tree, current: Tree, newest: int) -> None:
    """Write ``current`` as the catalog of the header draft ``header``
    (committed value ``value``); ``newest`` is the newest task's ID."""
    from pipy_harness.native.agent.request import (
        AgentProviderRequestSnapshot,
        snapshot_provider_request,
    )
    from pipy_harness.native.tools.base import ToolDefinition

    template = decode_canonical(value["template"])
    if type(template) is not AgentProviderRequestSnapshot:
        raise DurableProductError("incompatible")
    advertised = tuple(
        cast(ToolDefinition, decode_canonical(row["advertised"]))
        for row in ExecutionSupport(current).to_tree()["tools"].values()
    )
    kept = [
        {**row, "tools": row.get("tools", value["tools"])}
        for row in value.get("bindings", ())
    ]
    if newest > (kept[-1]["through"] if kept else 0):
        # A run was seeded from the template being replaced.
        kept.append(
            {
                "through": newest,
                "selection": value["selection"],
                "template": value["template"],
                "tools": value["tools"],
            }
        )
    if kept:
        header["bindings"] = kept
    header["tools"] = current
    header["template"] = encode_canonical(
        snapshot_provider_request(replace(template.request, available_tools=advertised))
    )


__all__ = ["catalog_differs", "rebind_catalog"]
