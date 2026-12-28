"""Whether a product session may drive a run it finds in its store.

Read on the Session line before the scheduler opens or resumes, so a refusal
(``foreign_live_task``, ``incompatible``) precedes every task start, restart
count and provider request.
"""

from __future__ import annotations

from typing import Any

from .durable_product_configuration import ProductConfiguration
from .durable_product_store import ProductStore
from .native.durable.changed_frontier import changed_frontier
from .native.durable.generation_run_end import waited_tasks
from .native.durable.inspection_read import peek_document, round_facts, tasks
from .native.durable.product_compaction import admitted_compaction, waited_compaction
from .native.durable.product_values import DurableProductError
from .native.durable.recovery_catalog import RecoveryCatalog
from .native.durable.restart_policy import RestartPolicy
from .native.durable.tool_execution import RECEIPT_DOC
from .native.durable.tool_recovery import committed, counter

Tree = dict[str, Any]


def check_ownership(
    store: ProductStore, config: ProductConfiguration, root: Tree
) -> list[Tree]:
    """The live tasks ``root`` owns; ``foreign_live_task`` when any other
    task is live that the run does not account for."""
    storage = store.session._owner.storage
    rows = tasks(storage)
    allowed = {root["id"]}
    live_children = [
        row
        for row in rows
        if row.get("owner") == root["id"] and row["state"]["status"] != "terminal"
    ]
    checkpoint = root["state"].get("checkpoint", {})
    # DE29h: a generation waiting for its blocking or overflow
    # compaction has no round to read.
    waited = waited_compaction(root)
    # DE25c: a drained generation waits on its run-end tasks, which the
    # agent's afterRun hooks asked for; they are of any extension kind.
    # The same holds for onYield and afterTools tasks (B33).
    run_end = set(waited_tasks(checkpoint))
    if run_end:
        allowed.update(run_end)
    elif waited is None and (
        live_children
        or root["state"]["status"] == "waiting"
        or checkpoint.get("phase") in ("tools", "blocked")
    ):
        doc, _, _, _ = round_facts(storage, root, rows)
        allowed.update(doc["value"]["tools"])
    for row in rows:
        if row["state"]["status"] == "terminal" or admitted_compaction(row, root):
            # DE29h: a compaction of this conversation, or the one the
            # generation waits for, runs on the product's scheduler.
            continue
        if row["conversationId"] != root["conversationId"] or row["id"] not in allowed:
            raise DurableProductError("foreign_live_task")
        if row["id"] != root["id"] and (
            row.get("owner") != root["id"]
            or row["kind"] != config.tool.name
            and row["id"] not in run_end
        ):
            raise DurableProductError("foreign_live_task")

    return live_children


def preflight(
    store: ProductStore,
    config: ProductConfiguration,
    policy: RestartPolicy,
    root: Tree,
    value: Tree,
) -> RecoveryCatalog:
    """The catalog ``root``'s run recovers with under the header ``value``,
    or the refusal of a run this session cannot take over."""
    live_children = check_ownership(store, config, root)
    storage = store.session._owner.storage
    try:
        catalog = config.catalog(value)
        for row in live_children:
            if row["state"].get("checkpoint", {}).get("phase") != "execute":
                continue
            saved = peek_document(
                storage, RECEIPT_DOC, row["conversationId"], row["id"]
            )
            raw = {} if saved is None else saved["value"]
            if type(raw) is dict and not raw and "restarts" in row:
                counter(row["restarts"])
        # A run recovers unchanged when this catalog has every tool of
        # the one it was bound with (it may have more, DE44p).
        if not catalog.covers:
            _recovery_preflight(store, config, policy, root, live_children, catalog)
        return catalog
    except (ValueError, TypeError, KeyError, IndexError):
        raise DurableProductError("incompatible") from None


def _recovery_preflight(
    store: ProductStore,
    config: ProductConfiguration,
    policy: RestartPolicy,
    root: Tree,
    children: list[Tree],
    catalog: RecoveryCatalog,
) -> None:
    # No old provider request, pre-intent child or mixed safe replay can
    # enter the exception. Refusal occurs before the scheduler is opened.
    if (
        config.rebinds
        and root["state"].get("checkpoint", {}).get("phase") != "tools"
        and not children
        and not (
            root["abortRequested"] or root["background"] or root.get("abandonOnRestart")
        )
    ):
        # DE44p: on the ordinary binding a run before its tool round asks
        # with its catalog narrowed to this one (``next_snapshot``).
        return
    if (
        root["state"].get("checkpoint", {}).get("phase") != "tools"
        or root["abortRequested"]
        or root["background"]
        or root.get("abandonOnRestart")
    ):
        raise DurableProductError("incompatible")
    storage = store.session._owner.storage
    rows = tasks(storage)
    _, assistant, snapshot, _ = round_facts(storage, root, rows)
    # The admission's own changed-catalog frontier predicate (DE13e).
    changed_frontier(storage, root, rows, catalog)
    catalog.next_snapshot(store.header(), root["conversationId"], snapshot)
    for row in children:
        frame = row["state"]["checkpoint"]
        if frame["phase"] == "parked":
            # Its wake resolves the tool, or ends the call without it.
            continue
        # At the restart limit a call ends without running again, so it
        # needs no current capability (R15-2b); a pre-intent call too.
        # On the ordinary binding a pre-intent call resolves against
        # this catalog, as Pi's ``resolveTool``: a tool it lacks or
        # changed settles ``tool_unavailable`` (DE44p).
        limited = _limit_ends(policy, row) or (
            config.rebinds and frame["phase"] == "call"
        )
        if not (limited and frame["phase"] == "call"):
            decision = committed(storage, row, config.tools(), catalog.row)
            # A woken call runs again only as the revision it recorded.
            woken = "wake" in frame
            if decision.disposition == "replay" and not limited and not woken:
                raise DurableProductError("incompatible")
        if frame["phase"] == "execute":
            call_id = row["input"]["callId"]
            call = next(
                c for c in assistant.tool_calls if c.provider_correlation_id == call_id
            )
            catalog.validate_intent(
                frame["intent"], call.tool_name, woken="wake" in frame
            )


def _limit_ends(policy: RestartPolicy, row: Tree) -> bool:
    """Whether this owner's restart limit ends the call when it next runs.

    Opening the scheduler first counts the restart of a cold running row.
    Only a count the ending can record qualifies: any other row keeps its
    existing classification, so a valid receipt still settles first.
    """
    restarts = row.get("restarts", 0)
    if row["state"]["status"] == "running" and type(restarts) is int:
        restarts += 1
    try:
        counter(restarts)
    except ValueError:
        return False
    return restarts > 0 and policy.reached({"restarts": restarts})


__all__ = ["check_ownership", "preflight"]
