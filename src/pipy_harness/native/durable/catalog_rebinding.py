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

from pipy_harness.native.agent.messages import AgentToolDeclaration
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.agent.system_messages import tool_declaration

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .execution_support import ExecutionSupport
from .recovery_catalog import RecoveryCatalog
from .tool_values import refuse

Tree = dict[str, Any]


def catalog_differs(value: Tree, current: Tree) -> bool:
    """Whether the header ``value`` binds another catalog than ``current``
    (the open's ``ExecutionSupport`` tree)."""
    saved = ExecutionSupport(value["tools"]).to_tree()
    return OwnedJson(saved) != OwnedJson(ExecutionSupport(current).to_tree())


def rebind_catalog(header: Any, value: Tree, current: Tree, newest: int) -> None:
    """Write ``current`` as the catalog of the header draft ``header``
    (committed value ``value``); ``newest`` is the newest task's ID."""
    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.tools.base import ToolDefinition

    from .product_values import DurableProductError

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


__all__ = ["catalog_differs", "earlier_declarations", "rebind_catalog"]


def under(
    catalog: RecoveryCatalog,
    header: Tree,
    cid: int,
    seeds: tuple[AgentProviderRequestSnapshot, AgentProviderRequestSnapshot],
    agent: bool,
) -> tuple[
    AgentProviderRequestSnapshot,
    AgentProviderRequestSnapshot,
    tuple[AgentToolDeclaration, ...],
]:
    """A run's seeds under the current recovery catalog, and what earlier
    bindings authorized.

    ``seeds`` are the run's initial seed and the round's. An agent may offer
    the initial seed's tools narrowed to what the catalog still has as the
    run's (DE25c), so it never offers a withdrawn tool; without an agent the
    round's seed is the request and is narrowed the same way when the
    catalog does not cover the run's (DE44p). The declarations are those of
    every template kept in ``bindings``: a ``pi.system`` row may still
    declare one of them until a later row removes it (Pi ``planTools``).
    """
    initial, seed = seeds
    authority = catalog.next_snapshot(header, cid, initial) if agent else initial
    if not agent and not catalog.covers:
        seed = catalog.next_snapshot(header, cid, seed)
    return authority, seed, earlier_declarations(header)


def earlier_declarations(header: Tree) -> tuple[AgentToolDeclaration, ...]:
    """The declarations of every template kept in the header's
    ``bindings``: what earlier bindings authorized (generation, and the
    reverse export's proof, DE44r)."""
    earlier: list[AgentToolDeclaration] = []
    for row in header.get("bindings", ()):
        template = decode_canonical(row["template"])
        if type(template) is not AgentProviderRequestSnapshot:
            refuse()
        earlier.extend(map(tool_declaration, template.request.available_tools))
    return tuple(earlier)
