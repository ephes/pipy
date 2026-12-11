"""Build an ordinary session's child from a single, idle branch.

Only standalone user and assistant messages are copied. The child's entries
get fresh local IDs. Task identities, receipts and usage belong to the parent.

Tools (DE44i with DE44a2): a child binds the tools of the binding that
creates it, which for a fork or clone are its parent's (the same
registrations, so the same catalog and template), and always stores the
ordinary tool stops (``pipy.tool-stops``): a fork or clone copies its
parent's document value unchanged, a store without one (only a store with
no tools can be opened without it) gives the ordinary value, as every store
the ordinary binding creates has.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agent.messages import AgentAssistantMessage, AgentUserMessage
from .agent.request import AgentProviderRequestSnapshot
from .durable.canonical_codec import decode_canonical, encode_canonical
from .durable.generation_agent import AgentSource
from .durable.inbox import INBOX
from .durable.inspection_read import entries, peek_document, tasks
from .durable.legacy_import import CHILD_KIND
from .durable.product_activity import require_binding
from .durable.product_binding import header
from .durable.product_values import DurableProductError, DurableProviderProfile
from .durable.recovery_catalog import HEADER
from .durable.session_core import SyncTx
from .durable.storage import Storage
from .durable.tool_execution import ToolRegistration
from .durable.tool_stops import stored, write_stops
from .session_discovery import SessionCandidate, create_session_store, new_store_path
from .session_selection import Selection


@dataclass(frozen=True)
class Branch:
    parent: Path
    name: str | None
    messages: tuple[Any, ...]
    # The parent's ``pipy.tool-stops`` value (``None``: it has none).
    stops: dict[str, Any] | None = None

    def write(self, tx: SyncTx) -> None:
        binding = tx.doc(HEADER)
        binding["parent_session"] = str(self.parent)
        if self.name:
            binding["session_name"] = self.name
        cid = binding["conversation"]
        for message in self.messages:
            tx.append_entry(cid, {"kind": CHILD_KIND, "model": [message]})


def check_message(message: object) -> None:
    if type(message) is AgentUserMessage:
        return
    if type(message) is AgentAssistantMessage and not message.tool_calls:
        return
    raise DurableProductError("not_supported")


def read_branch(storage: Storage, value: dict[str, Any], at: int | None) -> Branch:
    cid = value["conversation"]
    inbox = peek_document(storage, INBOX, cid)
    if (inbox and inbox["value"]["items"]) or any(
        task["state"]["status"] != "terminal" for task in tasks(storage)
    ):
        raise DurableProductError("busy")
    if "legacy_import" in value:
        raise DurableProductError("not_supported")
    messages = branch_messages(storage, cid, at)
    return Branch(
        Path(value["path"]),
        value.get("session_name"),
        tuple(messages.values()),
        stored(storage),
    )


def branch_messages(
    storage: Storage, cid: int, at: int | None = None, *, prefix: bool = False
) -> dict[int, Any]:
    """The copyable messages up to ``at``; ``prefix`` stops at the first
    entry a child cannot copy instead of refusing (the fork points before
    it stay usable)."""
    records = entries(storage, cid)
    if at is not None and at not in records:
        raise DurableProductError("invalid_request")
    messages = {}
    for key, record in sorted(records.items()):
        if at is not None and key > at:
            break
        try:
            messages[key] = _copyable(record.to_tree())
        except DurableProductError:
            if prefix:
                break
            raise
    return messages


def _copyable(row: dict[str, Any]) -> Any:
    if row["kind"] not in ("pi.user", "pi.assistant", CHILD_KIND) or "head" in row:
        raise DurableProductError("not_supported")
    models = row.get("model")
    if not isinstance(models, list) or len(models) != 1:
        raise DurableProductError("not_supported")
    model = models[0]
    check_message(decode_canonical(model))
    return model


def _snapshot(source: SessionCandidate) -> Branch:
    if source.kind == "sqlite":
        from pipy_harness.durable_viewer import open_durable_viewer

        workspace = Path(source.cwd)
        with open_durable_viewer(source.path, workspace=workspace) as viewer:

            def read() -> Branch:
                value = header(viewer._storage, viewer.path, workspace)
                require_binding(
                    value, viewer.path, (source.session_id or None, source.generation)
                )
                return read_branch(viewer._storage, value, None)

            return viewer._stable(read)  # type: ignore[no-any-return]
    from .legacy_seed import _strict_tree
    from .session_migration import read_locked_source
    from .session_routes import admit_legacy_writer
    from .session_tree import (
        MessageEntry,
        ModelChangeEntry,
        SessionInfoEntry,
        ThinkingLevelChangeEntry,
    )
    from .session_writer_fence import claim_identity

    with claim_identity(source.session_id, exclusive=True):
        admit_legacy_writer(source.session_id, source.path.resolve())
        snapshot = read_locked_source(source.path)
        if snapshot.identity != source.session_id or snapshot.cwd != source.cwd:
            raise DurableProductError("stale")
        tree = _strict_tree(snapshot.raw)
        models = []
        for entry in tree.get_branch():
            if isinstance(
                entry, (ModelChangeEntry, SessionInfoEntry, ThinkingLevelChangeEntry)
            ):
                continue
            if not isinstance(entry, MessageEntry):
                raise DurableProductError("not_supported")
            check_message(entry.message)
            models.append(encode_canonical(entry.message))
        return Branch(source.path.resolve(), tree.name, tuple(models))


def child_selection(bucket: Path, workspace: Path) -> Selection:
    sid = uuid.uuid4().hex
    return Selection(
        "fork", "sqlite", bucket, workspace, sid, new_store_path(bucket, sid)
    )


def publish(
    selection: Selection,
    profile: DurableProviderProfile,
    *,
    tools: Mapping[str, ToolRegistration] | None,
    template: AgentProviderRequestSnapshot | None = None,
    system_prompt: str = "",
    name: str | None = None,
    branch: Branch | None = None,
    agent: AgentSource | None = None,
) -> None:
    """Snapshot an unopened fork source or use a branch from its writer.

    The child binds ``tools`` (``None``: the built-in tools) and the
    extension and MCP tools of ``agent`` (DE44l), and stores
    the branch's tool stops, or the ordinary ones without a branch or when
    the branch's parent has none (see the module docstring)."""
    if selection.source is not None:
        branch = _snapshot(selection.source)
    assert selection.session_id is not None and selection.path is not None
    stops = None if branch is None else branch.stops

    def initialize(tx: SyncTx) -> None:
        write_stops(tx, stops)
        if branch is not None:
            branch.write(tx)
        if name is not None:
            set_name(tx.doc(HEADER), name)

    create_session_store(
        selection.bucket,
        selection.session_id,
        workspace=selection.workspace,
        profile=profile,
        tools=tools,
        path=selection.path,
        request_template=template,
        system_prompt=system_prompt,
        initialize=initialize,
        agent=agent,
    )


def set_name(binding: Any, name: str) -> None:
    from .session_tree import NativeSessionTree

    binding["session_name"] = name.strip()[: NativeSessionTree.MAX_NAME_LENGTH]


def publish_startup(
    selection: Selection,
    profile: DurableProviderProfile,
    prompt: str,
    name: str | None,
    tools: Mapping[str, ToolRegistration] | None,
    agent: AgentSource | None = None,
) -> None:
    """A startup ``new`` or ``--fork`` store: the CLI's tools and system
    prompt (the template advertises the tools, DE44i), with the extension
    and MCP tools of ``agent`` (DE44l)."""
    publish(
        selection, profile, tools=tools, system_prompt=prompt, name=name, agent=agent
    )
