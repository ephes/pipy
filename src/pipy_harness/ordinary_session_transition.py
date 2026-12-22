"""Outer-file transitions shared by ordinary SDK, terminal and RPC lifetimes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from .durable_product_api import DurableProductSession, _open_session
from .durable_product_store import MEMORY_PATH, SessionModelRefused
from .native.agent.request import AgentProviderRequestSnapshot
from .native.durable.canonical_codec import decode_canonical
from .native.durable.generation_transport import host_thread
from .native.durable.inbox import INBOX
from .native.durable.inspection_read import peek_document, tasks
from .native.durable.product_forks import newest_entry
from .native.durable.product_values import DurableProductError
from .native.durable.recovery_catalog import HEADER
from .native.durable.reports import OnReport
from .native.durable.session_core import AsyncTx
from .native.durable.tool_execution import ToolRegistration
from .native.repl.session_transition import (
    ProductSessionTarget,
    ProductSessionTransitionResult,
)
from .native.session_children import (
    Branch,
    child_selection,
    publish,
    read_branch,
    set_name,
)
from .native.session_discovery import _named_id

if TYPE_CHECKING:
    from .durable_tui_tree import ForkChoice
    from .native.durable.product_values import DurableProviderProfile
    from .ordinary_events import OrdinaryEvents
    from .ordinary_start import OrdinaryStart

Operation = Literal["fork", "clone", "switch", "new"]
Refusal = Literal["missing_leaf", "unknown_entry", "extension_refusal"]
# The route's profile for a provider and model, ``None`` when it has none.
Models = Callable[[str, str], "DurableProviderProfile | None"]


CLOSE_FAILED = "the previous session did not close cleanly"


async def release_source(source: DurableProductSession) -> bool:
    """Close a transition's source after the lifetime is bound to its
    replacement; ``False`` when that close failed. The transition has
    completed by then, so each surface reports a failed close as one
    diagnostic (:data:`CLOSE_FAILED`) and still reports the transition as
    completed (DE44a2 rebase review 2)."""
    try:
        await source.close()
    except Exception:  # noqa: BLE001 - private backend payloads stay private
        return False
    return True


async def name_product(product: DurableProductSession, name: str) -> None:
    async def rename(tx: AsyncTx) -> None:
        if "legacy_import" in product._header():
            raise DurableProductError("not_supported")
        set_name(await tx.doc(HEADER), name)

    await product._owned(lambda: product._paused_commit(rename))


def target(
    product: DurableProductSession, *, idle: bool = False
) -> ProductSessionTarget:
    header = product._header()
    storage = product._session._owner.storage
    cid = header["conversation"]
    if idle:
        inbox = peek_document(storage, INBOX, cid)
        if (inbox and inbox["value"]["items"]) or any(
            t["state"]["status"] != "terminal" for t in tasks(storage)
        ):
            raise DurableProductError("busy")
    leaf = newest_entry(storage, cid)
    return ProductSessionTarget(
        header.get("session_id") or header.get("legacy_import") or str(cid),
        None if product._path == MEMORY_PATH else product._path,
        None if leaf is None else str(leaf),
    )


async def prepare_transition(
    product: DurableProductSession,
    operation: Operation,
    *,
    tools: Mapping[str, ToolRegistration] | None,
    entry_id: str | None = None,
    path: Path | None = None,
    on_report: OnReport | None = None,
    start: OrdinaryStart | None = None,
    events: OrdinaryEvents | None = None,
    models: Models | None = None,
) -> tuple[DurableProductSession, ProductSessionTransitionResult]:
    """Open and validate the replacement before the caller releases its source.

    ``models`` lets a switch go to a session of another model, which opens
    with its own; without it, or when the route has no such model, the
    switch refuses ``incompatible``.

    ``tools`` are the lifetime's registrations (``None``: the built-in
    tools, DE44i): a child binds them, with the source's extension and MCP
    tools (its agent, DE44l), and the replacement opens with them under
    the ordinary binding's check, so a switch to a store bound with other
    tools, or with tools but without the ordinary stops, refuses
    ``incompatible`` before the source is released.

    ``events`` (DE44z): the ``session_before_switch`` or
    ``session_before_fork`` hooks are asked before a child or replacement
    exists (a refusal is ``extension_refusal`` and writes nothing); once the
    replacement opened, ``session_shutdown`` and ``session_start`` run with
    the ordinary reasons."""
    previous = await product._read(lambda: target(product, idle=True))
    if previous.session_path is None:
        return product, ProductSessionTransitionResult(
            operation, "refused", previous, None, "ephemeral_source"
        )
    if operation == "switch" and path == previous.session_path:
        return product, ProductSessionTransitionResult(
            operation, "completed", previous, previous, None
        )
    profile = product._config.profile
    if profile is None:
        raise DurableProductError("profile_required")
    if operation == "switch":
        if path is None or not (sid := _named_id(path.name)):
            raise DurableProductError("not_supported")
        profile = await _target_profile(product, path, profile, models)
        if not await _allowed(events, operation, str(path)):
            return product, _refused(operation, previous, "extension_refusal")
    else:
        child = await _child(product, operation, entry_id, previous, tools, events)
        if isinstance(child, str):
            return product, _refused(operation, previous, child)
        path, sid = child
    opened, active = await _replacement(
        product, path, sid, profile, tools=tools, on_report=on_report, start=start
    )
    if events is not None:
        try:
            await host_thread(
                events.transition, operation, previous.session_path, active.session_path
            )
        except BaseException:
            await opened.close()
            raise
    return opened, ProductSessionTransitionResult(
        operation, "completed", active, previous, None
    )


async def _target_profile(
    product: DurableProductSession,
    path: Path,
    profile: DurableProviderProfile,
    models: Models | None,
) -> DurableProviderProfile:
    """The profile a switch opens ``path`` with: the source's, or the one
    for the model stored there when that is another. A store whose model
    cannot be read keeps the source's: the open then reports it."""
    from .ordinary_startup import stored_model

    if models is None:
        return profile
    stored = await asyncio.to_thread(stored_model, path, product._workspace)
    if stored is None or stored == profile._selection[:2]:
        return profile
    found = await asyncio.to_thread(models, *stored)
    if found is None:
        raise SessionModelRefused(stored, "cannot run that session's model")
    return found


async def _child(
    product: DurableProductSession,
    operation: Operation,
    entry_id: str | None,
    previous: ProductSessionTarget,
    tools: Mapping[str, ToolRegistration] | None,
    events: OrdinaryEvents | None,
) -> tuple[Path, str] | Refusal:
    """Publish a new, fork or clone child; its path and session ID, or the
    reason the transition is refused before anything is written."""
    assert previous.session_path is not None and product._config.profile is not None
    # A migrated store holds its imported branch before its first entry
    # (DE44q): a clone copies it.
    if (
        operation != "new"
        and previous.leaf_id is None
        and "legacy_import" not in product._header()
    ):
        return "missing_leaf"
    try:
        branch, template = await _child_context(
            product, entry_id, empty=operation == "new"
        )
    except DurableProductError as failed:
        if failed.code != "invalid_request":
            raise
        return "unknown_entry"
    assert isinstance(template, AgentProviderRequestSnapshot)
    gate = "new" if operation == "new" else entry_id or previous.leaf_id
    if not await _allowed(events, operation, gate):
        return "extension_refusal"
    child = child_selection(previous.session_path.parent, product._workspace)
    profile = product._config.profile
    # A child goes on with what was set in its source (say, automatic
    # compaction switched off); a switched-to session has its own.
    settings = dict(product._config.stored)
    await asyncio.to_thread(
        lambda: publish(
            child,
            profile,
            tools=tools,
            template=template,
            branch=branch,
            agent=product._config.agents[0],
            settings=settings,
        )
    )
    assert child.path is not None and child.session_id
    return child.path, child.session_id


async def _allowed(
    events: OrdinaryEvents | None, operation: Operation, target: str | None
) -> bool:
    """The session gate, off the product's loop (extension code may block)."""
    if events is None:
        return True
    return await host_thread(events.allows, operation, target)


def _refused(
    operation: Operation, previous: ProductSessionTarget, reason: Refusal
) -> ProductSessionTransitionResult:
    return ProductSessionTransitionResult(operation, "refused", previous, None, reason)


async def _replacement(
    product: DurableProductSession,
    path: Path,
    sid: str,
    profile: DurableProviderProfile,
    *,
    tools: Mapping[str, ToolRegistration] | None,
    on_report: OnReport | None,
    start: OrdinaryStart | None,
) -> tuple[DurableProductSession, ProductSessionTarget]:
    """The opened replacement and its idle target. The lifetime's start
    (DE44m) is stored once the target proved idle: an ordinary transition
    runs the new session under the process's prompt and tool budget, and a
    refused one writes nothing."""
    opened = await _open_session(
        path,
        workspace=product._workspace,
        profile=profile,
        tools=tools,
        agent=product._config.agents[0],
        settings=product._config.host_settings,
        on_report=on_report,
        require_bound_tools=True,
        history_agent=product._config.agents[1],
        require_projection=True,
        expected_binding=(sid, None),
    )
    try:
        active = await opened._read(lambda: target(opened, idle=True))
    except BaseException:
        await opened.close()
        raise
    if start is not None:
        opened = await configured(opened, start)
    return opened, active


async def _child_context(
    product: DurableProductSession, entry_id: str | None, *, empty: bool
) -> tuple[Branch | None, object]:
    if entry_id is not None and (
        len(entry_id) > 16 or not entry_id.isascii() or not entry_id.isdecimal()
    ):
        raise DurableProductError("invalid_request")
    at = None if entry_id is None else int(entry_id)

    def snapshot() -> tuple[Branch | None, object]:
        value = product._header()
        branch = (
            None
            if empty
            else read_branch(
                product._session._owner.storage,
                value,
                at,
                agent=product._config.agent is not None,
            )
        )
        return branch, decode_canonical(value["template"])

    return await product._read(snapshot)


async def named(
    product: DurableProductSession, name: str | None
) -> DurableProductSession:
    if name is not None:
        try:
            await name_product(product, name)
        except BaseException:
            await product.close()
            raise
    return product


async def configured(
    product: DurableProductSession, start: OrdinaryStart
) -> DurableProductSession:
    """Store an ordinary start's system prompt and tool budget before any
    admission (DE44m) and bind its ``before_agent_start`` hooks (DE44zc); a
    refusal closes the product."""
    try:
        await product.configure(**start.options())
    except BaseException:
        await product.close()
        raise
    return product


async def fork_points(product: DurableProductSession) -> list[ForkChoice]:
    """Every user message a fork can start at (DE44q: a child copies its
    parent's context at any entry, tool calls and compaction included)."""
    from .durable_tui_tree import ForkChoice
    from .native.session_children import fork_points as points

    def read() -> list[ForkChoice]:
        return [
            ForkChoice(key, previous, text)
            for key, previous, text in points(
                product._session._owner.storage, product._conversation_id
            )
        ]

    return await product._read(read)
