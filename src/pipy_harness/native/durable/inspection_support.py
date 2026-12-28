"""Finite compatibility checks without execution material or credential access."""

from __future__ import annotations

from typing import Any

from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .canonical_codec import decode_canonical
from .checkpoint_codec import decode_checkpoint
from .codec import OwnedJson
from .generation_run_end import RUN_END_PHASES, read_run_end
from .generation_tasks import (
    GENERATION_NAME,
    TOOL_NAME,
    frame_version,
    is_nested,
    tool_row,
    unoffered,
)
from .inspection_read import round_facts, tasks
from .inspection_values import InspectionSupport
from .resolution_policy import _registration
from .storage import Storage
from .tool_graph import nested_child

Tree = dict[str, Any]


def matches(
    storage: Storage, row: Tree, support: InspectionSupport | None
) -> bool | None:
    """None means no admitted finite descriptor, never proven executable."""
    if support is None:
        return None
    definition = support.definition(row["kind"])
    current = None if definition is None else definition["support"]
    if current is None:
        return None
    if row["kind"] == GENERATION_NAME:
        return _generation(row, current)
    if row["kind"] == TOOL_NAME:
        if row["state"]["checkpoint"]["phase"] in ("execute", "settle"):
            from .tool_recovery import committed

            committed(storage, row, current)
            return True
        rows = tasks(storage, row["conversationId"])
        parent = next((r for r in rows if r["id"] == row.get("owner")), None)
        if parent is None:
            return False
        if is_nested(row):
            # Resolved among the tool task's supported registrations when it
            # runs; a tool it cannot call settles ``tool_unavailable`` (DE25d).
            return nested_child(row, parent["id"]) and tool_row(parent)
        _, assistant, snapshot, _ = round_facts(storage, parent, rows)
        call = next(
            (
                c
                for c in assistant.tool_calls
                if c.provider_correlation_id == row["input"]["callId"]
            ),
            None,
        )
        if call is None:
            return False
        if unoffered(row["input"]):
            # Settles ``tool_unavailable`` without running or resolving a
            # registration (U46), so nothing holds it (DE44i).
            return not snapshot.authorizes(call.tool_name)
        _model_call(storage, row, call, snapshot, support, current)
        return True
    return None


def _model_call(
    storage: Storage,
    row: Tree,
    call: Any,
    snapshot: AgentProviderRequestSnapshot,
    support: InspectionSupport,
    current: Tree,
) -> None:
    """Refuse a model-issued call this support cannot run as offered. The
    wake of a parked call resolves the tool, in any revision, or ends the
    call without it (B31), so nothing holds it."""
    if row["state"]["checkpoint"]["phase"] == "parked":
        return
    if not _narrowed(storage, row, current):
        _registration(row, call, snapshot, support)


def _narrowed(storage: Storage, row: Tree, current: Tree) -> bool:
    """Whether ``row`` is a pre-intent call under a catalog ``current``
    that lacks or changed a tool of the product store's (DE44p): it runs
    its tool as offered or settles ``tool_unavailable``, so nothing holds
    it (``False`` outside an ordinary product store)."""
    if row["state"]["checkpoint"]["phase"] != "call":
        return False
    from .product_binding import stored_header
    from .product_values import DurableProductError
    from .recovery_catalog import RecoveryCatalog
    from .tool_stops import stored

    try:
        header = stored_header(storage)
        # Only the ordinary binding (its stores have tool stops) narrows.
        ordinary = stored(storage) is not None
        catalog = RecoveryCatalog.capture(header, current, ordinary)  # type: ignore[arg-type]
        return ordinary and not catalog.covers
    except (DurableProductError, ValueError, TypeError, KeyError):
        return False


def _generation(row: Tree, current: Tree) -> bool:
    phase = row["state"]["checkpoint"]["phase"]
    if phase in RUN_END_PHASES:
        # An answered run holds no provider material (DE22d2).
        read_run_end(row["state"]["checkpoint"], row["version"])
        seed = decode_canonical(row["input"])
        return type(seed) is AgentProviderRequestSnapshot and (
            seed.request.provider_name,
            seed.request.model_id,
        ) == (current["provider"], current["model"])
    role = {
        "prepare": "prepare",
        "request": "request",
        "retry": "request",
        "poll": "request",
    }.get(phase, "provider_outcome")
    frame = decode_checkpoint(
        row["state"]["checkpoint"],
        name=row["kind"],
        version=frame_version(row["state"]["checkpoint"], row["version"]),
        phase=phase,
        role=role,
    )
    binding = frame.to_tree().get("execution", {}).get("binding")
    if binding is not None and binding != current.get("deferred_binding"):
        return False
    seed = decode_canonical(row["input"])
    if type(seed) is not AgentProviderRequestSnapshot or (
        seed.request.provider_name,
        seed.request.model_id,
    ) != (current["provider"], current["model"]):
        return False
    if frame.settings is None:
        return True
    saved = frame.settings.to_tree()
    return all(
        OwnedJson(saved[key]) == OwnedJson(current[key])
        for key in ("provider", "model", "api")
    )
