"""Pi-style native product session tree for pipy-native.

This module implements the durable, append-only conversation tree described in
``docs/session-tree.md``. It is the product session source of truth for
pipy-native: full-history resume, ``/tree`` navigation, ``/fork``/``/clone``,
``/resume``, ``/new``, branch summaries, and durable compaction all read and
write this store. The existing ``pipy-session`` metadata archive is a separate
summary-safe catalog surface and is *not* the product session state.

Storage layout (analogous to Pi's ``~/.pi/agent/sessions/...``)::

    ~/.local/state/pipy/native-sessions/--<encoded-cwd>--/<timestamp>_<uuid>.jsonl

Each file is append-only JSONL: a ``session`` header line followed by tree
entries. Every non-header entry carries ``type``, ``id`` (unique within the
file), ``parentId`` (parent entry id or ``null``), and ``timestamp``. The
in-memory manager keeps all entries in append order, an id->entry map, resolved
labels, and a current ``leafId`` that defaults to the latest entry on load.

The file intentionally contains raw conversation content (user prompts,
assistant text, tool results, compaction/branch summaries, labels, names)
because ``/tree`` and product resume require them. It lives outside git, uses
owner-only permissions where practical, and is never synced by the metadata
archive recipes.
"""

from __future__ import annotations

import errno
import json
import os
import re
import tempfile
import threading
import uuid
import weakref
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, ExitStack, nullcontext, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from typing import (
    Any,
    ClassVar,
    Concatenate,
    ParamSpec,
    TextIO,
    TypeVar,
    cast,
)

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentMessage,
    AgentStopReason,
    AgentSystemMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.content import (
    ToolResultBlock,
    normalized_tool_result_blocks,
)
from pipy_harness.native.agent.history import compact_agent_history_tool_cycles
from pipy_harness.native.agent.nested_record import (
    NestedCallEvidence,
    validate_nested_evidence,
)
from pipy_harness.native.agent.system_messages import (
    current_system_message,
    system_message_from_json,
    system_message_to_json,
)
from pipy_harness.native.agent.tool_details import (
    NO_TOOL_DETAILS,
    copy_tool_details,
    has_tool_details,
)
from pipy_harness.native.agent.usage_json import usage_from_json, usage_to_json
from pipy_harness.native.assistant_blocks_json import (
    assistant_blocks_from_json,
    assistant_blocks_to_json,
    tool_result_blocks_from_json,
    tool_result_blocks_to_json,
)
from pipy_harness.native.session_writer_fence import (
    claim_directory,
    claim_identity,
    hold_backing_file,
    rename_no_replace,
    stored_identity,
)

CURRENT_SESSION_VERSION = 1

# Raised like "replaced": the admitted writer no longer has a backing file,
# and an append must not recreate a headerless file at that path.
_BACKING_FILE_REMOVED = "native session file was removed"

# A no-replace rename reports a platform or filesystem without it like this.
_NO_EXCLUSIVE_RENAME = frozenset(
    {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS}
)


# ---------------------------------------------------------------------------
# Storage path helpers
# ---------------------------------------------------------------------------


def encode_cwd_dir_name(cwd: Path) -> str:
    """Encode ``cwd`` into a safe directory name, matching Pi's shape.

    Pi uses ``--<cwd with separators replaced by '-'>--``. We resolve the path
    and replace path separators and colons with ``-`` so the encoded name is a
    single filesystem-safe component.
    """

    resolved = str(cwd)
    # Drop a single leading separator, then replace separators / colons.
    trimmed = resolved.lstrip("/\\")
    safe = trimmed.replace("/", "-").replace("\\", "-").replace(":", "-")
    return f"--{safe}--"


def default_state_root() -> Path:
    configured = os.environ.get("PIPY_NATIVE_SESSIONS_ROOT")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".local" / "state" / "pipy"


def native_sessions_root(
    *, state_root: Path | None = None, session_dir: Path | None = None
) -> Path:
    """Resolve the root under which per-project session dirs live.

    This is pipy's equivalent of Pi's ``--session-dir`` root: an explicit
    ``session_dir`` overrides everything (Pi ``--session-dir``/``$PI_SESSION_DIR``),
    otherwise it is ``<state_root>/native-sessions`` (with ``state_root``
    defaulting through ``PIPY_NATIVE_SESSIONS_ROOT`` and the XDG state home).
    """

    if session_dir is not None:
        return Path(session_dir).expanduser()
    root = state_root or default_state_root()
    return root / "native-sessions"


def default_native_session_dir(
    cwd: Path,
    *,
    state_root: Path | None = None,
    sessions_root: Path | None = None,
) -> Path:
    root = sessions_root or native_sessions_root(state_root=state_root)
    return root / encode_cwd_dir_name(cwd)


def list_session_dirs(sessions_root: Path) -> list[Path]:
    """List per-project session directories under a sessions root.

    Project dirs are the ``--<encoded-cwd>--`` directories written by
    :func:`encode_cwd_dir_name`. Missing roots yield an empty list.
    """

    root = Path(sessions_root).expanduser()
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("--*--") if p.is_dir())


# ---------------------------------------------------------------------------
# Header + entry value objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SessionHeader:
    """First line of a native session file."""

    id: str
    timestamp: str
    cwd: str
    version: int = CURRENT_SESSION_VERSION
    parent_session: str | None = None
    type: str = "session"

    def to_json_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "type": "session",
            "version": self.version,
            "id": self.id,
            "timestamp": self.timestamp,
            "cwd": self.cwd,
        }
        if self.parent_session:
            body["parentSession"] = self.parent_session
        return body


@dataclass(frozen=True, slots=True)
class _UnresolvedToolResultMessage:
    """Legacy stored result whose canonical tool identity is unavailable.

    This value is private to the native product-session store. It preserves
    append-only ancestry and the existing JSON schema, but is never projected
    into provider-visible agent context.
    """

    tool_request_id: str
    content: str
    provider_correlation_id: str | None
    is_error: bool = False
    details: Any = NO_TOOL_DETAILS
    blocks: tuple[ToolResultBlock, ...] = ()
    nested_call_evidence: NestedCallEvidence | None = None


_StoredMessage = AgentTranscriptMessage | _UnresolvedToolResultMessage


@dataclass(frozen=True, slots=True)
class MessageEntry:
    """A stored conversation message entry in the tree."""

    id: str
    parent_id: str | None
    timestamp: str
    message: _StoredMessage
    type: str = "message"


@dataclass(frozen=True, slots=True)
class ModelChangeEntry:
    id: str
    parent_id: str | None
    timestamp: str
    provider: str
    model_id: str
    type: str = "model_change"


@dataclass(frozen=True, slots=True)
class ThinkingLevelChangeEntry:
    id: str
    parent_id: str | None
    timestamp: str
    thinking_level: str
    type: str = "thinking_level_change"


@dataclass(frozen=True, slots=True)
class CompactionEntry:
    id: str
    parent_id: str | None
    timestamp: str
    summary: str
    first_kept_entry_id: str
    tokens_before: int
    retained_user_entry_id: str | None = None
    # Pi ``CompactionEntry.systemMessage``: the replayed prompt and tool
    # state at the boundary; absent on entries written before SYS1.
    system_message: AgentSystemMessage | None = None
    type: str = "compaction"


@dataclass(frozen=True, slots=True)
class BranchSummaryEntry:
    id: str
    parent_id: str | None
    timestamp: str
    from_id: str
    summary: str
    type: str = "branch_summary"


@dataclass(frozen=True, slots=True)
class LabelEntry:
    id: str
    parent_id: str | None
    timestamp: str
    target_id: str
    label: str | None
    type: str = "label"


@dataclass(frozen=True, slots=True)
class SessionInfoEntry:
    id: str
    parent_id: str | None
    timestamp: str
    name: str | None
    type: str = "session_info"


@dataclass(frozen=True, slots=True)
class CustomEntry:
    id: str
    parent_id: str | None
    timestamp: str
    custom_type: str
    data: Any = None
    type: str = "custom"


@dataclass(frozen=True, slots=True)
class CustomMessageEntry:
    id: str
    parent_id: str | None
    timestamp: str
    custom_type: str
    content: str
    display: bool = True
    details: Any = None
    type: str = "custom_message"


SessionEntry = (
    MessageEntry
    | ModelChangeEntry
    | ThinkingLevelChangeEntry
    | CompactionEntry
    | BranchSummaryEntry
    | LabelEntry
    | SessionInfoEntry
    | CustomEntry
    | CustomMessageEntry
)

_SessionEntryT = TypeVar("_SessionEntryT", bound=SessionEntry)


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _message_to_json(message: _StoredMessage) -> dict[str, Any]:
    if isinstance(message, AgentSystemMessage):
        # Pi field names (``sections``, ``toolsAdded``, ``toolsRemoved``).
        return system_message_to_json(message)
    if isinstance(message, AgentUserMessage):
        return {"role": "user", "content": message.content.value}
    if isinstance(message, AgentAssistantMessage):
        assistant: dict[str, Any] = {
            "role": "assistant",
            "content": message.content.value,
            "tool_calls": [_tool_call_to_json(call) for call in message.tool_calls],
        }
        if message.blocks:
            assistant["blocks"] = assistant_blocks_to_json(message)
        # Pi ``stopReason``/``errorMessage``, written only for a stopped turn.
        if message.stop_reason is not None:
            assistant["stop_reason"] = message.stop_reason.value
        if message.error_message is not None:
            assistant["error_message"] = message.error_message
        return _with_turn_metadata(assistant, message)
    if isinstance(message, AgentToolResultMessage | _UnresolvedToolResultMessage):
        return _tool_result_to_json(message)
    raise TypeError(f"unsupported message type: {type(message)!r}")


def _tool_call_to_json(call: AgentToolCall) -> dict[str, Any]:
    body: dict[str, Any] = {
        "provider_correlation_id": call.provider_correlation_id,
        "tool_name": call.tool_name,
        "arguments_json": call.arguments_json.value,
    }
    if call.thought_signature is not None:
        body["thoughtSignature"] = call.thought_signature
    return body


def _tool_result_to_json(
    message: AgentToolResultMessage | _UnresolvedToolResultMessage,
) -> dict[str, Any]:
    content = message.content
    body: dict[str, Any] = {
        "role": "tool",
        "tool_request_id": message.tool_request_id,
        "output_text": content if isinstance(content, str) else content.value,
        "is_error": message.is_error,
        "provider_correlation_id": message.provider_correlation_id,
    }
    # Pi ``ToolResultMessage.details``; omitted when the tool gave none.
    if has_tool_details(message.details):
        body["details"] = copy_tool_details(message.details)
    if message.nested_call_evidence is not None:
        body["nestedCallEvidence"] = message.nested_call_evidence.to_json()
    # Pi ``ToolResultMessage.content`` of a result that has an image.
    if message.blocks:
        body["blocks"] = tool_result_blocks_to_json(message.blocks)
    return body


def _with_turn_metadata(
    body: dict[str, Any], message: AgentAssistantMessage
) -> dict[str, Any]:
    """Pi ``usage`` (in Pi's shape), ``provider``, ``api``, ``model`` and
    ``providerThinkingLevel`` when recorded."""

    if message.usage is not None:
        body["usage"] = usage_to_json(message.usage)
    if message.provider is not None:
        body["provider"] = message.provider
    if message.api is not None:
        body["api"] = message.api
    if message.model is not None:
        body["model"] = message.model
    if message.provider_thinking_level is not None:
        body["providerThinkingLevel"] = message.provider_thinking_level
    return body


def _turn_metadata_from_json(body: dict[str, Any]) -> dict[str, Any]:
    """Read back ``usage``/``provider``/``api``/``model``; older entries lack them."""

    metadata: dict[str, Any] = {}
    for key, name in (
        ("provider", "provider"),
        ("api", "api"),
        ("model", "model"),
        ("providerThinkingLevel", "provider_thinking_level"),
    ):
        value = body.get(key)
        if value is not None and (not isinstance(value, str) or not value):
            raise ValueError(f"assistant {key} must be a non-empty string")
        metadata[name] = value
    raw_usage = body.get("usage")
    metadata["usage"] = None if raw_usage is None else usage_from_json(raw_usage)
    return metadata


def _ancestor_tool_name(
    provider_correlation_id: str,
    parent_id: str | None,
    by_id: dict[str, SessionEntry],
) -> str | None:
    """Resolve a persisted result's tool name from its own branch ancestry."""

    visited: set[str] = set()
    current_id = parent_id
    while current_id is not None and current_id not in visited:
        visited.add(current_id)
        entry = by_id.get(current_id)
        if entry is None:
            return None
        if isinstance(entry, MessageEntry) and isinstance(
            entry.message, AgentAssistantMessage
        ):
            for call in reversed(entry.message.tool_calls):
                if call.provider_correlation_id == provider_correlation_id:
                    return call.tool_name
        current_id = entry.parent_id
    return None


def _message_from_json(
    body: dict[str, Any],
    *,
    parent_id: str | None,
    by_id: dict[str, SessionEntry],
) -> _StoredMessage:
    role = body.get("role")
    if role == "system":
        return system_message_from_json(body)
    if role == "user":
        return AgentUserMessage(content=ProductContent(str(body.get("content", ""))))
    if role == "assistant":
        raw_calls = body.get("tool_calls") or []
        tool_calls = tuple(
            AgentToolCall(
                provider_correlation_id=str(call["provider_correlation_id"]),
                tool_name=str(call["tool_name"]),
                arguments_json=ProductContent(str(call["arguments_json"])),
                thought_signature=call.get("thoughtSignature"),
            )
            for call in raw_calls
        )
        raw_stop_reason = body.get("stop_reason")
        raw_error_message = body.get("error_message")
        if raw_error_message is not None and not isinstance(raw_error_message, str):
            raise ValueError("assistant error_message must be a string")
        return AgentAssistantMessage(
            content=ProductContent(str(body.get("content", ""))),
            tool_calls=tool_calls,
            stop_reason=(
                None if raw_stop_reason is None else AgentStopReason(raw_stop_reason)
            ),
            error_message=raw_error_message,
            blocks=assistant_blocks_from_json(body.get("blocks"), tool_calls),
            **_turn_metadata_from_json(body),
        )
    if role == "tool":
        tool_request_id = str(body["tool_request_id"])
        output_text = str(body.get("output_text", ""))
        is_error = bool(body.get("is_error", False))
        raw_correlation_id = body.get("provider_correlation_id")
        provider_correlation_id = (
            raw_correlation_id if isinstance(raw_correlation_id, str) else None
        )
        tool_name = (
            _ancestor_tool_name(provider_correlation_id, parent_id, by_id)
            if provider_correlation_id
            else None
        )
        raw_details = copy_tool_details(body.get("details", NO_TOOL_DETAILS))
        evidence = (
            NestedCallEvidence.from_json(body["nestedCallEvidence"])
            if "nestedCallEvidence" in body
            else None
        )
        validate_nested_evidence(raw_details, evidence)
        blocks = normalized_tool_result_blocks(
            tool_result_blocks_from_json(body.get("blocks")),
            output_text,
            "stored tool result",
        )
        if provider_correlation_id and tool_name is not None:
            return AgentToolResultMessage(
                tool_request_id=tool_request_id,
                tool_name=tool_name,
                content=ProductContent(output_text),
                is_error=is_error,
                provider_correlation_id=provider_correlation_id,
                details=raw_details,
                nested_call_evidence=evidence,
                blocks=blocks,
            )
        return _UnresolvedToolResultMessage(
            tool_request_id=tool_request_id,
            content=output_text,
            provider_correlation_id=provider_correlation_id,
            is_error=is_error,
            details=raw_details,
            nested_call_evidence=evidence,
            blocks=blocks,
        )
    raise ValueError(f"unsupported message role: {role!r}")


def _entry_to_json(entry: SessionEntry) -> dict[str, Any]:
    base: dict[str, Any] = {
        "type": entry.type,
        "id": entry.id,
        "parentId": entry.parent_id,
        "timestamp": entry.timestamp,
    }
    if isinstance(entry, MessageEntry):
        base["message"] = _message_to_json(entry.message)
    elif isinstance(entry, ModelChangeEntry):
        base["provider"] = entry.provider
        base["modelId"] = entry.model_id
    elif isinstance(entry, ThinkingLevelChangeEntry):
        base["thinkingLevel"] = entry.thinking_level
    elif isinstance(entry, CompactionEntry):
        base.update(_compaction_json_fields(entry))
    elif isinstance(entry, BranchSummaryEntry):
        base["fromId"] = entry.from_id
        base["summary"] = entry.summary
    elif isinstance(entry, LabelEntry):
        base["targetId"] = entry.target_id
        base["label"] = entry.label
    elif isinstance(entry, SessionInfoEntry):
        base["name"] = entry.name
    elif isinstance(entry, CustomEntry):
        base["customType"] = entry.custom_type
        base["data"] = entry.data
    elif isinstance(entry, CustomMessageEntry):
        base["customType"] = entry.custom_type
        base["content"] = entry.content
        base["display"] = entry.display
        base["details"] = entry.details
    return base


def _compaction_json_fields(entry: CompactionEntry) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "summary": entry.summary,
        "firstKeptEntryId": entry.first_kept_entry_id,
        "tokensBefore": entry.tokens_before,
    }
    if entry.retained_user_entry_id is not None:
        fields["retainedUserEntryId"] = entry.retained_user_entry_id
    if entry.system_message is not None:
        fields["systemMessage"] = system_message_to_json(entry.system_message)
    return fields


def _entry_from_json(
    body: dict[str, Any], by_id: dict[str, SessionEntry]
) -> SessionEntry | None:
    anchored = body.get("type") == "compaction" and "retainedUserEntryId" in body
    identity = _entry_identity_from_json(body)
    if identity is None:
        if anchored:
            raise ValueError("anchored compaction has invalid entry identity")
        return None
    entry_id, parent_id, timestamp = identity
    if anchored:
        try:
            retained_user_entry_id = body["retainedUserEntryId"]
            first_kept_entry_id = body.get("firstKeptEntryId")
            _require_exact_entry_id(retained_user_entry_id, "retainedUserEntryId")
            _require_exact_entry_id(first_kept_entry_id, "firstKeptEntryId")
            return _decode_entry_from_json(body, by_id, entry_id, parent_id, timestamp)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("malformed anchored compaction entry") from error
    try:
        return _decode_entry_from_json(body, by_id, entry_id, parent_id, timestamp)
    except (KeyError, ValueError, TypeError):
        return None


def _entry_identity_from_json(
    body: dict[str, Any],
) -> tuple[str, str | None, str] | None:
    entry_id = body.get("id")
    if not isinstance(entry_id, str) or not entry_id:
        return None
    parent_id = body.get("parentId")
    if parent_id is not None and not isinstance(parent_id, str):
        return None
    return entry_id, parent_id, str(body.get("timestamp", ""))


def _decode_entry_from_json(
    body: dict[str, Any],
    by_id: dict[str, SessionEntry],
    entry_id: str,
    parent_id: str | None,
    timestamp: str,
) -> SessionEntry | None:
    entry_type = body.get("type")
    if entry_type == "message":
        return MessageEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            message=_message_from_json(
                dict(body.get("message", {})), parent_id=parent_id, by_id=by_id
            ),
        )
    if entry_type == "model_change":
        return ModelChangeEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            provider=str(body["provider"]),
            model_id=str(body["modelId"]),
        )
    if entry_type == "thinking_level_change":
        return ThinkingLevelChangeEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            thinking_level=str(body["thinkingLevel"]),
        )
    if entry_type == "compaction":
        return CompactionEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            summary=str(body.get("summary", "")),
            first_kept_entry_id=str(body["firstKeptEntryId"]),
            tokens_before=int(body.get("tokensBefore", 0)),
            retained_user_entry_id=body.get("retainedUserEntryId"),
            system_message=_compaction_checkpoint_from_json(body.get("systemMessage")),
        )
    if entry_type == "branch_summary":
        return BranchSummaryEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            from_id=str(body.get("fromId", "root")),
            summary=str(body.get("summary", "")),
        )
    if entry_type == "label":
        label = body.get("label")
        return LabelEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            target_id=str(body["targetId"]),
            label=None if label is None else str(label),
        )
    if entry_type == "session_info":
        name = body.get("name")
        return SessionInfoEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            name=None if name is None else str(name),
        )
    if entry_type == "custom":
        return CustomEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            custom_type=str(body.get("customType", "")),
            data=body.get("data"),
        )
    if entry_type == "custom_message":
        return CustomMessageEntry(
            id=entry_id,
            parent_id=parent_id,
            timestamp=timestamp,
            custom_type=str(body.get("customType", "")),
            content=str(body.get("content", "")),
            display=bool(body.get("display", True)),
            details=body.get("details"),
        )
    return None


def _compaction_checkpoint_from_json(value: object) -> AgentSystemMessage | None:
    """Lenient load: an unreadable checkpoint is dropped, not the compaction."""

    if not isinstance(value, dict):
        return None
    try:
        return system_message_from_json(value)
    except ValueError:
        return None


def _require_exact_entry_id(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be an exact string")
    if not value:
        raise ValueError(f"{field_name} must not be empty")
    return value


# ---------------------------------------------------------------------------
# Context reconstruction
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SessionContext:
    """Transcript context rebuilt from the active branch (Pi ``buildSessionContext``).

    Includes system messages; provider history is ``build_coding_context``.
    """

    messages: tuple[AgentTranscriptMessage, ...]
    thinking_level: str
    model: tuple[str, str] | None  # (provider, model_id)


@dataclass(frozen=True, slots=True)
class CodingSessionTreeContext:
    """Coding history with structural origins and a separate compaction summary."""

    messages: tuple[AgentMessage, ...]
    entry_ids: tuple[str, ...]
    prior_summary: str | None
    # Transcript system messages anchored before ``messages[position]`` (Pi's
    # session projection): a compaction's checkpoint leads at 0, and system
    # entries the compaction replaced are gone.
    system_anchors: tuple[tuple[int, AgentSystemMessage], ...] = ()


@dataclass(frozen=True, slots=True)
class PreparedBranchSummary:
    """One validated branch entry and its prospective coding projection."""

    entry: BranchSummaryEntry
    context: CodingSessionTreeContext


def _compaction_summary_message(summary: str) -> AgentUserMessage:
    return AgentUserMessage(
        content=ProductContent(
            "[Earlier context was compacted to save space. Summary of the "
            f"removed turns:]\n{summary}"
        )
    )


def _branch_summary_message(summary: str) -> AgentUserMessage:
    return AgentUserMessage(
        content=ProductContent(
            "[Summary of an abandoned conversation branch:]\n" + summary
        )
    )


def build_context(
    entries: list[SessionEntry],
    leaf_id: str | None,
    by_id: dict[str, SessionEntry] | None = None,
) -> SessionContext:
    """Rebuild provider-visible context by walking leaf->root then reversing.

    Only entries on the active branch contribute. Compaction emits its summary
    first then keeps messages from ``first_kept_entry_id`` through the
    compaction boundary plus all later active-branch messages. Branch summaries
    and custom messages contribute messages; model/thinking changes only update
    runtime settings.
    """

    if by_id is None:
        by_id = {entry.id: entry for entry in entries}
    path = _active_branch_path(leaf_id, by_id)
    if not path:
        return SessionContext(messages=(), thinking_level="off", model=None)
    thinking_level, model, compaction = _reconstruct_context_settings(path)
    return SessionContext(
        messages=tuple(_project_context_messages(path, compaction)),
        thinking_level=thinking_level,
        model=model,
    )


def build_coding_context(
    entries: list[SessionEntry],
    leaf_id: str | None,
    by_id: dict[str, SessionEntry] | None = None,
) -> CodingSessionTreeContext:
    """Project coding history from an immutable/caller-guarded tree view."""

    if by_id is None:
        by_id = {entry.id: entry for entry in entries}
    path = _active_branch_path(leaf_id, by_id)
    _, _, compaction = _reconstruct_context_settings(path)
    projected: list[tuple[str, AgentMessage]] = []
    anchors: list[tuple[int, AgentSystemMessage]] = []
    if compaction is not None and compaction.system_message is not None:
        anchors.append((0, compaction.system_message))
    for entry in _without_replaced_system_entries(
        path, compaction, _retained_context_entries(path, compaction)
    ):
        if isinstance(entry, MessageEntry) and isinstance(
            entry.message, AgentSystemMessage
        ):
            anchors.append((len(projected), entry.message))
        elif (message := _project_context_entry(entry)) is not None:
            projected.append((entry.id, message))
    return CodingSessionTreeContext(
        messages=tuple(message for _, message in projected),
        entry_ids=tuple(entry_id for entry_id, _ in projected),
        prior_summary=compaction.summary if compaction and compaction.summary else None,
        system_anchors=tuple(anchors),
    )


def build_context_entries(
    entries: list[SessionEntry],
    leaf_id: str | None,
    by_id: dict[str, SessionEntry] | None = None,
) -> list[SessionEntry]:
    """Return the active branch's entries as the transcript renders them.

    Pi ``buildContextEntries`` (``session-manager.ts:476``): the latest
    compaction entry first, then the entries its cut retains (the same cut
    ``build_coding_context`` projects), otherwise the whole active path.
    """

    if by_id is None:
        by_id = {entry.id: entry for entry in entries}
    path = _active_branch_path(leaf_id, by_id)
    _, _, compaction = _reconstruct_context_settings(path)
    retained = _without_replaced_system_entries(
        path, compaction, _retained_context_entries(path, compaction)
    )
    return [compaction, *retained] if compaction is not None else retained


def _active_branch_path(
    leaf_id: str | None, by_id: dict[str, SessionEntry]
) -> list[SessionEntry]:
    """Return the active root-to-leaf path, or empty for root/unknown leaves."""

    leaf = by_id.get(leaf_id) if leaf_id else None
    if leaf is None:
        return []
    path: list[SessionEntry] = []
    current: SessionEntry | None = leaf
    while current is not None:
        path.insert(0, current)
        current = by_id.get(current.parent_id) if current.parent_id else None
    return path


def _reconstruct_context_settings(
    path: list[SessionEntry],
) -> tuple[str, tuple[str, str] | None, CompactionEntry | None]:
    thinking_level = "off"
    model: tuple[str, str] | None = None
    compaction: CompactionEntry | None = None
    for entry in path:
        if isinstance(entry, ThinkingLevelChangeEntry):
            thinking_level = entry.thinking_level
        elif isinstance(entry, ModelChangeEntry):
            model = (entry.provider, entry.model_id)
        elif isinstance(entry, CompactionEntry):
            compaction = entry
    return thinking_level, model, compaction


def _project_context_entry(entry: SessionEntry) -> AgentMessage | None:
    if isinstance(entry, MessageEntry) and isinstance(
        entry.message,
        (AgentUserMessage, AgentAssistantMessage, AgentToolResultMessage),
    ):
        return entry.message
    if isinstance(entry, CustomMessageEntry):
        return AgentUserMessage(content=ProductContent(entry.content))
    if isinstance(entry, BranchSummaryEntry) and entry.summary:
        return _branch_summary_message(entry.summary)
    return None


def _project_context_messages(
    path: list[SessionEntry], compaction: CompactionEntry | None
) -> list[AgentTranscriptMessage]:
    """Pi ``buildSessionContext``: the transcript, system messages included.

    A compaction contributes its system checkpoint (when it has one) and its
    summary; system messages it retained from before the boundary are
    replaced by that checkpoint (Pi ``session-manager.ts`` ``:506``).
    """

    messages: list[AgentTranscriptMessage] = []
    if compaction is not None:
        if compaction.system_message is not None:
            messages.append(compaction.system_message)
        messages.append(_compaction_summary_message(compaction.summary))
    for entry in _without_replaced_system_entries(
        path, compaction, _retained_context_entries(path, compaction)
    ):
        if isinstance(entry, MessageEntry) and isinstance(
            entry.message, AgentSystemMessage
        ):
            messages.append(entry.message)
        elif (message := _project_context_entry(entry)) is not None:
            messages.append(message)
    return messages


def _without_replaced_system_entries(
    path: list[SessionEntry],
    compaction: CompactionEntry | None,
    retained: list[SessionEntry],
) -> list[SessionEntry]:
    """Drop system message entries that precede the latest compaction."""

    if compaction is None:
        return retained
    before: set[str] = set()
    for entry in path:
        if entry.id == compaction.id:
            break
        before.add(entry.id)
    return [
        entry
        for entry in retained
        if not (
            entry.id in before
            and isinstance(entry, MessageEntry)
            and isinstance(entry.message, AgentSystemMessage)
        )
    ]


def _retained_context_entries(
    path: list[SessionEntry],
    compaction: CompactionEntry | None,
    *,
    strict_compaction_ancestry: bool = False,
) -> list[SessionEntry]:
    """Select the shared active cut before either consumer projects messages."""

    if compaction is None:
        return path
    first_anchored = next(
        (
            index
            for index, entry in enumerate(path)
            if isinstance(entry, CompactionEntry)
            and entry.retained_user_entry_id is not None
        ),
        None,
    )
    if first_anchored is None:
        return _legacy_retained_context_entries(
            path, compaction, strict_compaction_ancestry=strict_compaction_ancestry
        )

    prefix = path[:first_anchored]
    prior_compaction = next(
        (entry for entry in reversed(prefix) if isinstance(entry, CompactionEntry)),
        None,
    )
    effective = _legacy_retained_context_entries(
        prefix,
        prior_compaction,
        strict_compaction_ancestry=strict_compaction_ancestry,
    )
    for entry in path[first_anchored:]:
        if isinstance(entry, CompactionEntry):
            effective = _apply_effective_compaction(effective, entry)
        else:
            effective.append(entry)
    return effective


def _apply_effective_compaction(
    effective: list[SessionEntry], entry: CompactionEntry
) -> list[SessionEntry]:
    """Apply one compaction to the effective entries of an anchored path."""

    if entry.retained_user_entry_id is None and entry.first_kept_entry_id == entry.id:
        return []
    boundary = next(
        (
            i
            for i, candidate in enumerate(effective)
            if candidate.id == entry.first_kept_entry_id
        ),
        None,
    )
    if entry.retained_user_entry_id is None:
        if boundary is None:
            raise ValueError(
                "compaction boundary unavailable after anchored compaction"
            )
        return effective[boundary:]
    anchor = next(
        (
            i
            for i, candidate in enumerate(effective)
            if candidate.id == entry.retained_user_entry_id
        ),
        None,
    )
    if anchor is None or boundary is None:
        raise ValueError(
            "anchored compaction references unavailable effective ancestor"
        )
    anchor_entry = effective[anchor]
    if (
        not isinstance(anchor_entry, MessageEntry)
        or type(anchor_entry.message) is not AgentUserMessage
    ):
        raise ValueError(
            "anchored compaction user must be an actual user message entry"
        )
    if anchor >= boundary:
        raise ValueError("anchored compaction user must precede its distinct suffix")
    _validate_anchored_cycle_cut(effective, anchor, boundary)
    return [anchor_entry, *effective[boundary:]]


def _legacy_retained_context_entries(
    path: list[SessionEntry],
    compaction: CompactionEntry | None,
    *,
    strict_compaction_ancestry: bool = False,
) -> list[SessionEntry]:
    if compaction is None:
        return path
    compaction_idx = next(
        (
            index
            for index, entry in enumerate(path)
            if isinstance(entry, CompactionEntry) and entry.id == compaction.id
        ),
        -1,
    )
    # A self reference (Pi ``firstKeptEntryId ?? id``) keeps no earlier entry.
    keeps_no_prior_entries = compaction.first_kept_entry_id == compaction.id
    found_first_kept = keeps_no_prior_entries
    retained: list[SessionEntry] = []
    if not keeps_no_prior_entries:
        for entry in path[:compaction_idx]:
            if entry.id == compaction.first_kept_entry_id:
                found_first_kept = True
            if found_first_kept:
                retained.append(entry)
    if strict_compaction_ancestry and not found_first_kept:
        raise ValueError("compaction first kept entry is not available on its ancestry")
    retained.extend(path[compaction_idx + 1 :])
    return retained


def _validate_anchored_cycle_cut(
    effective: list[SessionEntry], anchor_index: int, boundary_index: int
) -> None:
    projected = [
        message
        for candidate in effective
        if (message := _project_context_entry(candidate)) is not None
    ]
    anchor = cast(AgentUserMessage, _project_context_entry(effective[anchor_index]))
    boundary = _project_context_entry(effective[boundary_index])
    if boundary is None:
        raise ValueError("anchored compaction suffix must project to a message")
    cut = compact_agent_history_tool_cycles(projected, accepted_user=anchor)
    if not cut.changed or cut.retained_suffix_boundary is not boundary:
        raise ValueError(
            "anchored compaction references do not describe a canonical cycle cut"
        )


# ---------------------------------------------------------------------------
# Tree node for /tree
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SessionTreeNode:
    entry: SessionEntry
    children: list[SessionTreeNode] = field(default_factory=list)
    label: str | None = None
    label_timestamp: str | None = None


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------


def _new_entry_id(existing: dict[str, SessionEntry]) -> str:
    for _ in range(100):
        candidate = uuid.uuid4().hex[:8]
        if candidate not in existing:
            return candidate
    return uuid.uuid4().hex


def _remap_compaction_references(
    entry: CompactionEntry, id_map: dict[str, str] | None
) -> tuple[str | None, str | None]:
    first_kept = entry.first_kept_entry_id
    retained_user = entry.retained_user_entry_id
    if retained_user is None and first_kept == entry.id:
        # Pi clone keeps a self reference; the copy refers to its own new id.
        return None, None
    if id_map is None:
        if retained_user is not None:
            raise ValueError("anchored compaction reference map is required")
        return first_kept, retained_user
    if retained_user is None:
        return id_map.get(first_kept, first_kept), None
    try:
        return id_map[first_kept], id_map[retained_user]
    except KeyError as error:
        raise ValueError("anchored compaction reference was not cloned") from error


def _new_session_id() -> str:
    return uuid.uuid4().hex


_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def validate_session_id(session_id: str) -> str:
    """Reject session ids that are unsafe as a filename component.

    A session id becomes part of the session **filename**
    (``<timestamp>_<id>.jsonl``), so an id containing path separators, ``..``,
    absolute-path syntax, control bytes, or other unexpected characters could
    escape the per-project store or overwrite unintended files. Only
    ``[A-Za-z0-9_-]`` (1-128 chars) is allowed (auto-generated uuid-hex ids
    satisfy this); anything else raises ``ValueError``.
    """

    if not _SAFE_SESSION_ID_RE.fullmatch(session_id):
        raise ValueError(
            "session id must be 1-128 characters of letters, digits, '-', or "
            f"'_' (got {session_id!r})"
        )
    return session_id


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _load_file_entries(path: Path) -> tuple[SessionHeader | None, list[SessionEntry]]:
    try:
        content = path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return None, []
    return _decode_file_entries(content)


def _decode_file_entries(
    content: str,
) -> tuple[SessionHeader | None, list[SessionEntry]]:
    header: SessionHeader | None = None
    entries: list[SessionEntry] = []
    by_id: dict[str, SessionEntry] = {}
    for index, line in enumerate(content.splitlines()):
        if not line.strip():
            continue
        try:
            body = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(body, dict):
            continue
        if index == 0 or (header is None and body.get("type") == "session"):
            if body.get("type") == "session" and isinstance(body.get("id"), str):
                header = SessionHeader(
                    id=str(body["id"]),
                    timestamp=str(body.get("timestamp", "")),
                    cwd=str(body.get("cwd", "")),
                    version=int(body.get("version", CURRENT_SESSION_VERSION)),
                    parent_session=body.get("parentSession"),
                )
                continue
        if body.get("type") == "session":
            continue
        entry = _entry_from_json(body, by_id)
        if entry is not None:
            entries.append(entry)
            by_id[entry.id] = entry
    _validate_loaded_anchored_compactions(entries, by_id)
    return header, entries


def _strict_header_from_json(body: dict[str, Any]) -> SessionHeader:
    """Decode the one durable header accepted by the public reopen path."""

    if body.get("type") != "session":
        raise ValueError("native session header is invalid")
    session_id = body.get("id")
    timestamp = body.get("timestamp")
    cwd = body.get("cwd")
    version = body.get("version")
    parent_session = body.get("parentSession")
    if type(session_id) is not str or not session_id:
        raise ValueError("native session header has an invalid id")
    if type(timestamp) is not str or type(cwd) is not str:
        raise ValueError("native session header is invalid")
    if type(version) is not int or version != CURRENT_SESSION_VERSION:
        raise ValueError("native session header has an invalid version")
    if parent_session is not None and type(parent_session) is not str:
        raise ValueError("native session header is invalid")
    return SessionHeader(
        id=validate_session_id(session_id),
        timestamp=timestamp,
        cwd=cwd,
        version=version,
        parent_session=parent_session,
    )


def _strict_user_message_from_json(message: dict[str, Any]) -> None:
    if type(message.get("content")) is not str:
        raise ValueError("native session user message is invalid")


def _strict_assistant_message_from_json(message: dict[str, Any]) -> None:
    calls = message.get("tool_calls", [])
    if type(message.get("content")) is not str or not isinstance(calls, list):
        raise ValueError("native session assistant message is invalid")
    for call in calls:
        if (
            not isinstance(call, dict)
            or any(
                type(call.get(field)) is not str
                for field in (
                    "provider_correlation_id",
                    "tool_name",
                    "arguments_json",
                )
            )
            or type(call.get("thoughtSignature", "")) is not str
        ):
            raise ValueError("native session assistant tool call is invalid")
    try:
        _message_from_json(message, parent_id=None, by_id={})
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("native session assistant message is invalid") from error


def _strict_tool_message_from_json(message: dict[str, Any]) -> None:
    if (
        type(message.get("tool_request_id")) is not str
        or type(message.get("output_text", "")) is not str
    ):
        raise ValueError("native session tool result is invalid")
    if "is_error" in message and type(message["is_error"]) is not bool:
        raise ValueError("native session tool result is invalid")
    correlation_id = message.get("provider_correlation_id")
    if correlation_id is not None and type(correlation_id) is not str:
        raise ValueError("native session tool result is invalid")
    details = copy_tool_details(message.get("details", NO_TOOL_DETAILS))
    evidence = (
        NestedCallEvidence.from_json(message["nestedCallEvidence"])
        if "nestedCallEvidence" in message
        else None
    )
    validate_nested_evidence(details, evidence)


def _strict_system_message_from_json(message: dict[str, Any]) -> None:
    """Pi ``SystemMessage``: exact field types, no defaults invented."""

    invalid = ValueError("native session system message is invalid")
    content = message.get("content", "")
    if not isinstance(content, str) and not (
        isinstance(content, list)
        and all(
            isinstance(block, dict)
            and block.get("type") == "text"
            and type(block.get("text")) is str
            for block in content
        )
    ):
        raise invalid
    sections = message.get("sections", {})
    if not isinstance(sections, dict) or any(
        type(name) is not str or (text is not None and type(text) is not str)
        for name, text in sections.items()
    ):
        raise invalid
    added = message.get("toolsAdded", [])
    if not isinstance(added, list) or any(
        not isinstance(tool, dict)
        or type(tool.get("name")) is not str
        or type(tool.get("description")) is not str
        or not isinstance(tool.get("parameters"), dict)
        for tool in added
    ):
        raise invalid
    removed = message.get("toolsRemoved", [])
    if not isinstance(removed, list) or any(
        not isinstance(tool, dict) or type(tool.get("name")) is not str
        for tool in removed
    ):
        raise invalid
    try:
        system_message_from_json(message)
    except ValueError as error:
        raise invalid from error


_STRICT_MESSAGE_VALIDATORS: dict[str, Callable[[dict[str, Any]], None]] = {
    "system": _strict_system_message_from_json,
    "user": _strict_user_message_from_json,
    "assistant": _strict_assistant_message_from_json,
    "tool": _strict_tool_message_from_json,
}


def _strict_message_from_json(body: dict[str, Any]) -> None:
    message = body.get("message")
    if not isinstance(message, dict):
        raise ValueError("native session message entry is invalid")
    role = message.get("role")
    validator = _STRICT_MESSAGE_VALIDATORS.get(role) if type(role) is str else None
    if validator is None:
        raise ValueError("native session message role is invalid")
    validator(message)


def _strict_model_entry_from_json(body: dict[str, Any]) -> None:
    if type(body.get("provider")) is not str or type(body.get("modelId")) is not str:
        raise ValueError("native session model entry is invalid")


def _strict_thinking_entry_from_json(body: dict[str, Any]) -> None:
    if type(body.get("thinkingLevel")) is not str:
        raise ValueError("native session thinking entry is invalid")


def _strict_compaction_entry_from_json(body: dict[str, Any]) -> None:
    if (
        type(body.get("summary", "")) is not str
        or type(body.get("firstKeptEntryId")) is not str
        or type(body.get("tokensBefore", 0)) is not int
    ):
        raise ValueError("native session compaction entry is invalid")
    retained_user = body.get("retainedUserEntryId")
    if retained_user is not None and type(retained_user) is not str:
        raise ValueError("native session compaction entry is invalid")
    checkpoint = body.get("systemMessage")
    if checkpoint is not None:
        if not isinstance(checkpoint, dict) or checkpoint.get("role") != "system":
            raise ValueError("native session compaction entry is invalid")
        _strict_system_message_from_json(checkpoint)


def _strict_branch_summary_entry_from_json(body: dict[str, Any]) -> None:
    if (
        type(body.get("fromId", "root")) is not str
        or type(body.get("summary", "")) is not str
    ):
        raise ValueError("native session branch summary is invalid")


def _strict_label_entry_from_json(body: dict[str, Any]) -> None:
    if type(body.get("targetId")) is not str or (
        body.get("label") is not None and type(body.get("label")) is not str
    ):
        raise ValueError("native session label entry is invalid")


def _strict_session_info_entry_from_json(body: dict[str, Any]) -> None:
    if body.get("name") is not None and type(body.get("name")) is not str:
        raise ValueError("native session info entry is invalid")


def _strict_custom_entry_from_json(body: dict[str, Any]) -> None:
    if type(body.get("customType", "")) is not str:
        raise ValueError("native session custom entry is invalid")


def _strict_custom_message_entry_from_json(body: dict[str, Any]) -> None:
    if (
        type(body.get("customType", "")) is not str
        or type(body.get("content", "")) is not str
        or ("display" in body and type(body["display"]) is not bool)
    ):
        raise ValueError("native session custom message is invalid")


_STRICT_ENTRY_VALIDATORS: dict[str, Callable[[dict[str, Any]], None]] = {
    "message": _strict_message_from_json,
    "model_change": _strict_model_entry_from_json,
    "thinking_level_change": _strict_thinking_entry_from_json,
    "compaction": _strict_compaction_entry_from_json,
    "branch_summary": _strict_branch_summary_entry_from_json,
    "label": _strict_label_entry_from_json,
    "session_info": _strict_session_info_entry_from_json,
    "custom": _strict_custom_entry_from_json,
    "custom_message": _strict_custom_message_entry_from_json,
}


def _strict_entry_from_json(
    body: dict[str, Any], by_id: dict[str, SessionEntry]
) -> SessionEntry:
    """Decode one current JSONL entry without permissive coercion or skipping."""

    entry_type = body.get("type")
    validator = (
        _STRICT_ENTRY_VALIDATORS.get(entry_type) if type(entry_type) is str else None
    )
    if validator is None:
        raise ValueError("native session contains an unknown entry type")
    entry_id = body.get("id")
    parent_id = body.get("parentId")
    timestamp = body.get("timestamp")
    if type(entry_id) is not str or not entry_id:
        raise ValueError("native session entry has an invalid id")
    if parent_id is not None and type(parent_id) is not str:
        raise ValueError("native session entry has an invalid parent")
    if type(timestamp) is not str:
        raise ValueError("native session entry has an invalid timestamp")
    validator(body)

    entry = _entry_from_json(body, by_id)
    if entry is None:
        raise ValueError("native session entry is invalid")
    return entry


def _strict_json_object(line: str, line_number: int) -> dict[str, Any]:
    try:
        body = json.loads(line)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"native session contains malformed JSON at line {line_number}"
        ) from error
    if not isinstance(body, dict):
        raise ValueError(
            f"native session contains a non-object record at line {line_number}"
        )
    return body


def _strict_accept_record(
    body: dict[str, Any],
    header: SessionHeader | None,
    entries: list[SessionEntry],
    by_id: dict[str, SessionEntry],
) -> SessionHeader | None:
    if body.get("type") == "session":
        if header is not None:
            raise ValueError("native session contains duplicate headers")
        if entries:
            raise ValueError("native session header must be the first record")
        return _strict_header_from_json(body)
    if header is None:
        raise ValueError("native session header must be the first record")
    entry = _strict_entry_from_json(body, by_id)
    if entry.id in by_id:
        raise ValueError("native session contains duplicate entry ids")
    if entry.parent_id is not None and entry.parent_id not in by_id:
        raise ValueError("native session entry has invalid parent ancestry")
    if isinstance(entry, LabelEntry) and entry.target_id not in by_id:
        raise ValueError("native session label references an unavailable entry")
    if isinstance(entry, BranchSummaryEntry):
        expected_from_id = entry.parent_id or "root"
        if entry.from_id != expected_from_id:
            raise ValueError("native session branch summary has an invalid attachment")
    entries.append(entry)
    by_id[entry.id] = entry
    return header


def _load_file_entries_strict(path: Path) -> tuple[SessionHeader, list[SessionEntry]]:
    """Read a durable tree without accepting permissive-loader recovery cases."""

    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ValueError("native session file does not exist") from error
    except OSError as error:
        raise ValueError("native session file cannot be read") from error

    return _decode_file_entries_strict(content)


def _decode_file_entries_strict(
    content: str,
) -> tuple[SessionHeader, list[SessionEntry]]:
    header: SessionHeader | None = None
    entries: list[SessionEntry] = []
    by_id: dict[str, SessionEntry] = {}
    for line_number, line in enumerate(content.splitlines(), start=1):
        header = _strict_accept_record(
            _strict_json_object(line, line_number), header, entries, by_id
        )
    if header is None:
        raise ValueError("not a valid native session file")
    _validate_loaded_compactions_strict(entries, by_id)
    return header, entries


def _validate_loaded_anchored_compactions(
    entries: list[SessionEntry], by_id: dict[str, SessionEntry]
) -> None:
    for entry in entries:
        if not isinstance(entry, CompactionEntry):
            continue
        if entry.retained_user_entry_id is None:
            continue
        historical_path = _active_branch_path(entry.id, by_id)
        _retained_context_entries(historical_path, entry)


def _validate_loaded_compactions_strict(
    entries: list[SessionEntry], by_id: dict[str, SessionEntry]
) -> None:
    """Validate every durable compaction cut for strict public reopening."""

    for entry in entries:
        if isinstance(entry, CompactionEntry):
            historical_path = _active_branch_path(entry.id, by_id)
            _retained_context_entries(
                historical_path, entry, strict_compaction_ancestry=True
            )


_P = ParamSpec("_P")
_R = TypeVar("_R")
_RLOCK_TYPE = type(threading.RLock())


def _guarded_tree_api(
    method: Callable[Concatenate["NativeSessionTree", _P], _R],
) -> Callable[Concatenate["NativeSessionTree", _P], _R]:
    """Take the tree's one mutation/I/O-order lock for an entire operation."""

    @wraps(method)
    def guarded(self: "NativeSessionTree", *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self._write_lock:
            return method(self, *args, **kwargs)

    return cast(Callable[Concatenate["NativeSessionTree", _P], _R], guarded)


@dataclass
class NativeSessionTree:
    """In-memory manager for one native product session file.

    The mutation epoch shares the tree guard with entries and leaf selection;
    load, append and navigation advance it before fallible work. Auxiliary
    summaries read it through ``mutation_epoch`` to detect restored leaves too.
    """

    header: SessionHeader
    path: Path | None
    persist: bool = True
    entries: list[SessionEntry] = field(default_factory=list)
    by_id: dict[str, SessionEntry] = field(default_factory=dict)
    labels_by_id: dict[str, str] = field(default_factory=dict)
    label_timestamps_by_id: dict[str, str] = field(default_factory=dict)
    leaf_id: str | None = None
    _name: str | None = None
    # The active run injects its coding-effect coordinator lock. The reentrant
    # default keeps detached/open/fork construction safe before publication.
    _write_lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False
    )
    _mutation_epoch: int = field(default=0, init=False, repr=False, compare=False)

    # CLI startup transfers its newly opened tree to the controller. An
    # embedding caller can instead lend a tree and keep using it after close.
    close_writer_with_session: bool = field(
        default=False, init=False, repr=False, compare=False
    )
    _release_writer: Callable[[], object] | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _backing_file: TextIO | None = field(
        default=None, init=False, repr=False, compare=False
    )

    MAX_NAME_LENGTH: ClassVar[int] = 200

    # -- construction -------------------------------------------------------

    @classmethod
    def create(
        cls,
        cwd: Path,
        *,
        session_dir: Path | None = None,
        state_root: Path | None = None,
        persist: bool = True,
        session_id: str | None = None,
        parent_session: str | None = None,
        timestamp: str | None = None,
    ) -> NativeSessionTree:
        resolved_cwd = cwd.expanduser().resolve()
        # An explicitly-provided id (e.g. --session-id) lands in the filename,
        # so validate it as a safe filename component before use.
        sid = (
            validate_session_id(session_id)
            if session_id is not None
            else _new_session_id()
        )
        ts = timestamp or _now_iso()
        header = SessionHeader(
            id=sid,
            timestamp=ts,
            cwd=str(resolved_cwd),
            parent_session=parent_session,
        )
        path: Path | None = None
        if persist:
            directory = session_dir or default_native_session_dir(
                resolved_cwd, state_root=state_root
            )
            directory.mkdir(parents=True, exist_ok=True)
            try:
                directory.chmod(0o700)
            except OSError:
                pass
            file_ts = ts.replace(":", "-").replace(".", "-")
            path = directory / f"{file_ts}_{sid}.jsonl"
        tree = cls(header=header, path=path, persist=persist)
        if path is not None:
            tree._write_header()
        return tree

    @classmethod
    def open(
        cls, path: Path, *, persist: bool = True, strict: bool = False
    ) -> NativeSessionTree:
        """Open one durable tree.

        The default loader preserves the CLI's permissive historical recovery
        behavior.  ``strict=True`` is reserved for the public embedding reopen
        boundary, where accepting a partially understood durable transcript
        would be unsafe.
        """

        resolved = Path(path).expanduser()
        if persist:
            return cls._open_writer(resolved, strict=strict)
        if strict:
            header, entries = _load_file_entries_strict(resolved)
        else:
            permissive_header, entries = _load_file_entries(resolved)
            if permissive_header is None:
                raise ValueError(f"not a valid native session file: {resolved}")
            header = permissive_header
        tree = cls(header=header, path=None, persist=False)
        tree._load_entries(entries)
        return tree

    @classmethod
    def _open_writer(cls, path: Path, *, strict: bool) -> NativeSessionTree:
        try:
            with claim_directory(path.resolve().parent), ExitStack() as lifetime:
                reader = lifetime.enter_context(path.open(encoding="utf-8"))
                hold_backing_file(reader.fileno())
                session_id = stored_identity(reader)
                if session_id is None:
                    raise ValueError("not a valid native session file")
                lifetime.enter_context(claim_identity(session_id))
                reader.seek(0)
                decode = _decode_file_entries_strict if strict else _decode_file_entries
                header, entries = decode(reader.read())
                if header is None or header.id != session_id:
                    raise ValueError("native session identity changed")
                tree = cls(header=header, path=path)
                tree._backing_file = reader
                tree.require_writer()
                tree._load_entries(entries)
                tree._release_writer = weakref.finalize(tree, lifetime.pop_all().close)
                return tree
        except FileNotFoundError as exc:
            raise ValueError("native session file does not exist") from exc
        except OSError as exc:
            raise ValueError("native session file cannot be read") from exc

    @classmethod
    def continue_recent(
        cls,
        cwd: Path,
        *,
        session_dir: Path | None = None,
        state_root: Path | None = None,
        persist: bool = True,
    ) -> NativeSessionTree | None:
        directory = session_dir or default_native_session_dir(
            cwd.expanduser().resolve(), state_root=state_root
        )
        recent = most_recent_session_file(directory)
        if recent is None:
            return None
        return cls.open(recent, persist=persist)

    @classmethod
    def fork_from(
        cls,
        source_path: Path,
        target_cwd: Path,
        *,
        leaf_id: str | None = None,
        session_dir: Path | None = None,
        state_root: Path | None = None,
        persist: bool = True,
        expected_source_id: str | None = None,
        session_id: str | None = None,
    ) -> NativeSessionTree:
        """Create a new session file containing the active branch of ``source``.

        When ``leaf_id`` is given, only the root->leaf path is copied;
        otherwise the source's current leaf path is used. The new file records
        ``parentSession`` pointing at the source. ``session_id`` names the new
        forked file (Pi ``--fork`` + ``--session-id``); it defaults to a fresh id.
        """

        source = cls.open(source_path, persist=False)
        source.require_identity(expected_source_id)
        path_entries = source.get_branch(leaf_id)
        new_tree = cls.create(
            target_cwd,
            session_dir=session_dir,
            state_root=state_root,
            persist=persist,
            session_id=session_id,
            parent_session=str(Path(source_path).expanduser()),
        )
        # Re-create entries fresh so ids are unique in the new file. Labels are
        # reattached from the source's resolved label map.
        id_map: dict[str, str] = {}
        for entry in path_entries:
            if isinstance(entry, LabelEntry):
                continue
            new_entry = new_tree._clone_entry_onto_leaf(entry, id_map=id_map)
            id_map[entry.id] = new_entry.id
        for old_id, new_id in id_map.items():
            label = source.get_label(old_id)
            if label:
                new_tree.append_label_change(new_id, label)
        source_name = source.name
        if source_name:
            new_tree.append_session_info(source_name)
        return new_tree

    @classmethod
    def fork_from_snapshot(
        cls,
        source: "NativeSessionTree",
        target_cwd: Path,
        *,
        leaf_id: str | None,
        session_dir: Path,
    ) -> "NativeSessionTree":
        """Fork an exact guarded in-memory source branch without reopening it."""

        if not isinstance(source, cls):
            raise TypeError("source must be a NativeSessionTree")
        if source.path is None:
            raise ValueError("source tree is not persistent")
        with source.mutation_lock:
            path_entries = source.get_branch(leaf_id)
            labels = {entry.id: source.get_label(entry.id) for entry in path_entries}
            source_name = source.name
            parent = str(source.path.expanduser().resolve())
        new_tree = cls.create(
            target_cwd, session_dir=session_dir, parent_session=parent
        )
        id_map: dict[str, str] = {}
        for entry in path_entries:
            if isinstance(entry, LabelEntry):
                continue
            new_entry = new_tree._clone_entry_onto_leaf(entry, id_map=id_map)
            id_map[entry.id] = new_entry.id
        for old_id, new_id in id_map.items():
            label = labels.get(old_id)
            if label:
                new_tree.append_label_change(new_id, label)
        if source_name:
            new_tree.append_session_info(source_name)
        return new_tree

    def bind_mutation_lock(self, lock: threading.RLock) -> None:
        """Adopt the run's exact coordinator lock before becoming active."""

        if not isinstance(lock, _RLOCK_TYPE):
            raise TypeError("session-tree mutation lock must be an RLock")
        previous = self._write_lock
        with lock:
            with previous:
                self._write_lock = lock

    @property
    @_guarded_tree_api
    def mutation_lock(self) -> threading.RLock:
        return self._write_lock

    @property
    @_guarded_tree_api
    def mutation_epoch(self) -> int:
        """Invalidate auxiliary work even when a leaf is changed back."""

        return self._mutation_epoch

    # -- internal load ------------------------------------------------------

    @_guarded_tree_api
    def _load_entries(self, entries: Iterable[SessionEntry]) -> None:
        self._mutation_epoch += 1
        for entry in entries:
            self.entries.append(entry)
            self.by_id[entry.id] = entry
            if isinstance(entry, LabelEntry):
                if entry.label:
                    self.labels_by_id[entry.target_id] = entry.label
                    self.label_timestamps_by_id[entry.target_id] = entry.timestamp
                else:
                    self.labels_by_id.pop(entry.target_id, None)
                    self.label_timestamps_by_id.pop(entry.target_id, None)
            elif isinstance(entry, SessionInfoEntry):
                self._name = entry.name
        self.leaf_id = self.entries[-1].id if self.entries else None

    # -- file IO ------------------------------------------------------------

    def _write_header(self) -> None:
        path = self.path
        assert path is not None
        with ExitStack() as lifetime, claim_directory(path.parent, exclusive=True):
            lifetime.enter_context(claim_identity(self.session_id))
            handle = self._publish_header(path)
            if handle is None:
                handle = self._create_header_in_place(path)
            lifetime.enter_context(handle)
            self._backing_file = handle
            self._release_writer = weakref.finalize(self, lifetime.pop_all().close)

    def _encoded_header(self) -> str:
        return json.dumps(self.header.to_json_dict()) + "\n"

    def _publish_header(self, path: Path) -> TextIO | None:
        """Lock and write the header privately, then give it the final name.

        The final name only ever appears complete and is never removed here:
        a failure leaves at most the private staging name to clean up. The
        held descriptor is the published inode. ``None`` means the filesystem
        supports neither hard links nor a no-replace rename.
        """

        fd, name = tempfile.mkstemp(
            dir=path.parent, prefix=".pipy-session-", suffix=".tmp"
        )
        staged = Path(name)
        renamed = False
        try:
            handle = os.fdopen(fd, "w+", encoding="utf-8")
        except BaseException:
            with suppress(OSError):
                os.close(fd)
            staged.unlink(missing_ok=True)
            raise
        try:
            hold_backing_file(fd)
            handle.write(self._encoded_header())
            handle.flush()
            try:
                os.link(staged, path)
            except FileExistsError:
                raise
            except OSError:
                # Some mounts (FUSE, SMB, exFAT) refuse hard links.
                try:
                    rename_no_replace(staged, path)
                except OSError as exc:
                    if exc.errno not in _NO_EXCLUSIVE_RENAME:
                        raise
                    handle.close()
                    return None
                renamed = True
            return handle
        except BaseException:
            handle.close()
            raise
        finally:
            if not renamed:
                with suppress(OSError):
                    staged.unlink()

    def _create_header_in_place(self, path: Path) -> TextIO:
        # Fallback without hard links or a no-replace rename: the name exists
        # while the header is written, and cleanup must check it first.
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        handle = os.fdopen(fd, "w+", encoding="utf-8")
        try:
            hold_backing_file(fd)
            handle.write(self._encoded_header())
            handle.flush()
        except BaseException:
            # Remove only the file this call created, never a replacement.
            # pipy writers rename only under the directory claim held here;
            # a foreign rename between the stat and the unlink is accepted
            # as a residual risk on such filesystems.
            with suppress(OSError):
                if os.path.samestat(os.stat(path), os.fstat(fd)):
                    path.unlink()
            handle.close()
            raise
        return handle

    @_guarded_tree_api
    def close_writer(self) -> None:
        """Release this tree's writer lifetime. Its snapshot stays readable."""
        if self._release_writer is not None:
            self._release_writer()

    def require_identity(self, expected: str | None) -> None:
        if expected is not None and self.session_id != expected:
            raise ValueError("selected native session was replaced")

    def _writer_directory(self) -> AbstractContextManager[None]:
        if not self.persist or self.path is None:
            return nullcontext()
        return claim_directory(self.path.resolve().parent)

    @_guarded_tree_api
    def require_writer(self) -> None:
        """Check that the admitted writer still names its original backing file."""
        if not self.persist or self.path is None:
            return
        if self._backing_file is None or self._backing_file.closed:
            raise ValueError("native session writer is closed")
        try:
            current = self.path.stat()
        except FileNotFoundError as exc:
            raise ValueError(_BACKING_FILE_REMOVED) from exc
        if not os.path.samestat(current, os.fstat(self._backing_file.fileno())):
            raise ValueError("native session file was replaced")

    @_guarded_tree_api
    def _write_entry(self, entry: SessionEntry) -> None:
        if not self.persist or self.path is None:
            return
        self.require_writer()
        assert self._backing_file is not None
        try:
            fd = os.open(self.path, os.O_APPEND | os.O_WRONLY)
        except FileNotFoundError as exc:
            raise ValueError(_BACKING_FILE_REMOVED) from exc
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            if not os.path.samestat(
                os.fstat(fd), os.fstat(self._backing_file.fileno())
            ):
                raise ValueError("native session file was replaced")
            handle.write(json.dumps(_entry_to_json(entry)) + "\n")

    # -- append -------------------------------------------------------------

    @_guarded_tree_api
    def _append_entry(self, entry: _SessionEntryT) -> _SessionEntryT:
        with self._writer_directory():
            self.require_writer()
            self._mutation_epoch += 1
            self.entries.append(entry)
            self.by_id[entry.id] = entry
            self.leaf_id = entry.id
            self._write_entry(entry)
            return entry

    @_guarded_tree_api
    def _next_id(self) -> str:
        return _new_entry_id(self.by_id)

    @_guarded_tree_api
    def append_message(self, message: AgentTranscriptMessage) -> MessageEntry:
        return self._append_stored_message(message)

    @_guarded_tree_api
    def _append_stored_message(self, message: _StoredMessage) -> MessageEntry:
        entry = MessageEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            message=message,
        )
        return self._append_entry(entry)

    @_guarded_tree_api
    def append_model_change(self, provider: str, model_id: str) -> ModelChangeEntry:
        entry = ModelChangeEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            provider=provider,
            model_id=model_id,
        )
        return self._append_entry(entry)

    @_guarded_tree_api
    def append_thinking_level_change(
        self, thinking_level: str
    ) -> ThinkingLevelChangeEntry:
        """Record a ``thinking_level_change`` entry on the active branch.

        Called by the product TUI's Shift+Tab thinking-level cycle and the
        ``/settings`` "cycle thinking level" action (see
        ``CodingSession._cycle_thinking_level``), so the chosen reasoning
        level is durable across resume; runs no provider turn.
        """

        entry = ThinkingLevelChangeEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            thinking_level=thinking_level,
        )
        return self._append_entry(entry)

    @_guarded_tree_api
    def append_compaction(
        self,
        *,
        summary: str,
        first_kept_entry_id: str | None,
        tokens_before: int,
        retained_user_entry_id: str | None = None,
    ) -> CompactionEntry:
        """Append a compaction; ``None`` keeps no earlier entry.

        Like Pi ``appendCompaction`` (``firstKeptEntryId ?? id``), a missing
        first kept entry stores the compaction's own id: nothing before it is
        retained, and every later entry is.
        """

        if retained_user_entry_id is not None:
            _require_exact_entry_id(first_kept_entry_id, "first_kept_entry_id")
            _require_exact_entry_id(retained_user_entry_id, "retained_user_entry_id")
        entry_id = self._next_id()
        entry = CompactionEntry(
            id=entry_id,
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            summary=summary,
            first_kept_entry_id=(
                entry_id if first_kept_entry_id is None else first_kept_entry_id
            ),
            tokens_before=tokens_before,
            retained_user_entry_id=retained_user_entry_id,
            # Pi ``appendCompaction``: the complete prompt and tool state at
            # this boundary, replayed from the branch it compacts.
            system_message=current_system_message(self.build_context().messages),
        )
        branch = self.get_branch()
        contains_anchor = any(
            isinstance(ancestor, CompactionEntry)
            and ancestor.retained_user_entry_id is not None
            for ancestor in branch
        )
        if retained_user_entry_id is not None or contains_anchor:
            _retained_context_entries([*branch, entry], entry)
        return self._append_entry(entry)

    @_guarded_tree_api
    def validate_anchored_compaction_references(
        self, *, retained_user_entry_id: str, first_kept_entry_id: str
    ) -> None:
        """Validate a prospective anchored cut against the active effective path."""

        _require_exact_entry_id(retained_user_entry_id, "retained_user_entry_id")
        _require_exact_entry_id(first_kept_entry_id, "first_kept_entry_id")
        prospective = CompactionEntry(
            id="prospective-anchored-compaction",
            parent_id=self.leaf_id,
            timestamp="",
            summary="",
            first_kept_entry_id=first_kept_entry_id,
            tokens_before=0,
            retained_user_entry_id=retained_user_entry_id,
        )
        _retained_context_entries([*self.get_branch(), prospective], prospective)

    @_guarded_tree_api
    def append_custom(self, custom_type: str, data: Any = None) -> CustomEntry:
        entry = CustomEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            custom_type=custom_type,
            data=data,
        )
        return self._append_entry(entry)

    @_guarded_tree_api
    def append_custom_message(
        self,
        custom_type: str,
        content: str,
        *,
        display: bool = True,
        details: Any = None,
    ) -> CustomMessageEntry:
        entry = CustomMessageEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            custom_type=custom_type,
            content=content,
            display=display,
            details=details,
        )
        return self._append_entry(entry)

    @_guarded_tree_api
    def append_session_info(self, name: str | None) -> SessionInfoEntry:
        cleaned = None if name is None else name.strip()[: self.MAX_NAME_LENGTH]
        entry = SessionInfoEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            name=cleaned or None,
        )
        appended = self._append_entry(entry)
        self._name = cleaned or None
        return appended

    @_guarded_tree_api
    def append_label_change(self, target_id: str, label: str | None) -> LabelEntry:
        if target_id not in self.by_id:
            raise KeyError(f"entry {target_id} not found")
        entry = LabelEntry(
            id=self._next_id(),
            parent_id=self.leaf_id,
            timestamp=_now_iso(),
            target_id=target_id,
            label=label or None,
        )
        appended = self._append_entry(entry)
        if label:
            self.labels_by_id[target_id] = label
            self.label_timestamps_by_id[target_id] = entry.timestamp
        else:
            self.labels_by_id.pop(target_id, None)
            self.label_timestamps_by_id.pop(target_id, None)
        return appended

    @_guarded_tree_api
    def _clone_entry_onto_leaf(
        self, entry: SessionEntry, *, id_map: dict[str, str] | None = None
    ) -> SessionEntry:
        """Append a fresh copy of ``entry`` as a child of the current leaf.

        ``id_map`` maps already-cloned source entry ids to their new ids; it is
        used to remap a ``CompactionEntry.first_kept_entry_id`` so the retained
        boundary still resolves in the new file (otherwise ``build_context``
        would drop the messages the compaction meant to keep).
        """

        if isinstance(entry, MessageEntry):
            return self._append_stored_message(entry.message)
        if isinstance(entry, ModelChangeEntry):
            return self.append_model_change(entry.provider, entry.model_id)
        if isinstance(entry, ThinkingLevelChangeEntry):
            return self.append_thinking_level_change(entry.thinking_level)
        if isinstance(entry, CompactionEntry):
            first_kept, retained_user = _remap_compaction_references(entry, id_map)
            return self.append_compaction(
                summary=entry.summary,
                first_kept_entry_id=first_kept,
                tokens_before=entry.tokens_before,
                retained_user_entry_id=retained_user,
            )
        if isinstance(entry, BranchSummaryEntry):
            new_entry = BranchSummaryEntry(
                id=self._next_id(),
                parent_id=self.leaf_id,
                timestamp=_now_iso(),
                from_id=(id_map or {}).get(entry.from_id, entry.from_id),
                summary=entry.summary,
            )
            return self._append_entry(new_entry)
        if isinstance(entry, SessionInfoEntry):
            return self.append_session_info(entry.name)
        if isinstance(entry, CustomEntry):
            return self.append_custom(entry.custom_type, entry.data)
        if isinstance(entry, CustomMessageEntry):
            return self.append_custom_message(
                entry.custom_type,
                entry.content,
                display=entry.display,
                details=entry.details,
            )
        raise TypeError(f"cannot clone entry: {type(entry)!r}")

    # -- navigation ---------------------------------------------------------

    @_guarded_tree_api
    def branch(self, branch_from_id: str) -> None:
        if branch_from_id not in self.by_id:
            raise KeyError(f"entry {branch_from_id} not found")
        self._mutation_epoch += 1
        self.leaf_id = branch_from_id

    @_guarded_tree_api
    def reset_leaf(self) -> None:
        self._mutation_epoch += 1
        self.leaf_id = None

    @_guarded_tree_api
    def set_leaf(self, leaf_id: str | None) -> None:
        if leaf_id is not None and leaf_id not in self.by_id:
            raise KeyError(f"entry {leaf_id} not found")
        self._mutation_epoch += 1
        self.leaf_id = leaf_id

    @_guarded_tree_api
    def branch_with_summary(
        self, branch_from_id: str | None, summary: str
    ) -> BranchSummaryEntry:
        if branch_from_id is not None and branch_from_id not in self.by_id:
            raise KeyError(f"entry {branch_from_id} not found")
        self.require_writer()
        self._mutation_epoch += 1
        self.leaf_id = branch_from_id
        entry = BranchSummaryEntry(
            id=self._next_id(),
            parent_id=branch_from_id,
            timestamp=_now_iso(),
            from_id=branch_from_id or "root",
            summary=summary,
        )
        return self._append_entry(entry)

    @_guarded_tree_api
    def prepare_branch_summary(
        self, branch_from_id: str | None, summary: str
    ) -> PreparedBranchSummary:
        """Prepare an exact branch entry and projection without mutating state."""

        if branch_from_id is not None and branch_from_id not in self.by_id:
            raise KeyError(f"entry {branch_from_id} not found")
        if type(summary) is not str or not summary.strip():
            raise ValueError("branch summary must be nonempty")
        entry = BranchSummaryEntry(
            id=self._next_id(),
            parent_id=branch_from_id,
            timestamp=_now_iso(),
            from_id=branch_from_id or "root",
            summary=summary,
        )
        prospective_entries = [*self.entries, entry]
        prospective_by_id = {**self.by_id, entry.id: entry}
        return PreparedBranchSummary(
            entry=entry,
            context=build_coding_context(
                prospective_entries, entry.id, prospective_by_id
            ),
        )

    @_guarded_tree_api
    def accept_prepared_branch_summary(
        self, prepared: PreparedBranchSummary
    ) -> BranchSummaryEntry:
        """Publish a prepared entry in memory; persistence is a later phase."""

        if type(prepared) is not PreparedBranchSummary:
            raise TypeError("prepared must be an exact PreparedBranchSummary")
        entry = prepared.entry
        if entry.id in self.by_id:
            raise ValueError(f"entry {entry.id} already exists")
        if entry.parent_id is not None and entry.parent_id not in self.by_id:
            raise KeyError(f"entry {entry.parent_id} not found")
        self.require_writer()
        self._mutation_epoch += 2
        self.entries.append(entry)
        self.by_id[entry.id] = entry
        self.leaf_id = entry.id
        return entry

    @_guarded_tree_api
    def persist_prepared_branch_summary(self, entry: BranchSummaryEntry) -> None:
        """Persist the exact already-accepted branch entry once."""

        if type(entry) is not BranchSummaryEntry:
            raise TypeError("entry must be an exact BranchSummaryEntry")
        if self.by_id.get(entry.id) is not entry:
            raise ValueError("branch summary entry is not accepted by this tree")
        with self._writer_directory():
            self._write_entry(entry)

    # -- queries ------------------------------------------------------------

    @_guarded_tree_api
    def get_leaf_id(self) -> str | None:
        return self.leaf_id

    @_guarded_tree_api
    def get_leaf_entry(self) -> SessionEntry | None:
        return self.by_id.get(self.leaf_id) if self.leaf_id else None

    @_guarded_tree_api
    def get_entry(self, entry_id: str) -> SessionEntry | None:
        return self.by_id.get(entry_id)

    @_guarded_tree_api
    def get_entries(self) -> list[SessionEntry]:
        return list(self.entries)

    @_guarded_tree_api
    def get_header(self) -> SessionHeader:
        return self.header

    @_guarded_tree_api
    def get_children(self, parent_id: str | None) -> list[SessionEntry]:
        return [e for e in self.entries if e.parent_id == parent_id]

    @_guarded_tree_api
    def get_label(self, entry_id: str) -> str | None:
        return self.labels_by_id.get(entry_id)

    @_guarded_tree_api
    def get_label_timestamp(self, entry_id: str) -> str | None:
        return self.label_timestamps_by_id.get(entry_id)

    @property
    @_guarded_tree_api
    def name(self) -> str | None:
        return self._name

    @property
    @_guarded_tree_api
    def session_id(self) -> str:
        return self.header.id

    @_guarded_tree_api
    def get_branch(self, from_id: str | None = None) -> list[SessionEntry]:
        path: list[SessionEntry] = []
        start_id = from_id if from_id is not None else self.leaf_id
        current = self.by_id.get(start_id) if start_id else None
        while current is not None:
            path.insert(0, current)
            current = self.by_id.get(current.parent_id) if current.parent_id else None
        return path

    @_guarded_tree_api
    def has_entry(self, entry_id: str) -> bool:
        return entry_id in self.by_id

    @_guarded_tree_api
    def build_context(self) -> SessionContext:
        return build_context(self.entries, self.leaf_id, self.by_id)

    @_guarded_tree_api
    def build_coding_context(self) -> CodingSessionTreeContext:
        """Project real coding groups without a synthetic compaction user group."""

        return build_coding_context(self.entries, self.leaf_id, self.by_id)

    @_guarded_tree_api
    def build_context_entries(self) -> list[SessionEntry]:
        """Active-branch entries for transcript rendering (Pi's same name)."""

        return build_context_entries(self.entries, self.leaf_id, self.by_id)

    @_guarded_tree_api
    def get_tree(self) -> list[SessionTreeNode]:
        return build_tree_nodes(self.entries)

    @_guarded_tree_api
    def snapshot_entries_and_leaf(self) -> tuple[list[SessionEntry], str | None]:
        """Capture a coherent (entries, leaf) pair under the write lock.

        The returned entries copy always contains ``leaf`` and is never ahead of
        it, matching Pi's atomic synchronous ``getEntries()``/``getLeafId()``
        read. Callers build/serialize the tree from this copy outside the lock.
        """
        return list(self.entries), self.leaf_id


def build_tree_nodes(entries: Iterable[SessionEntry]) -> list[SessionTreeNode]:
    """Build the session tree (roots) from an entries sequence.

    Pure and snapshot-safe: it copies ``entries`` once up front (its two passes
    would otherwise ``KeyError`` on a concurrent append), derives each entry's
    resolved label from the ``LabelEntry`` stream itself — mirroring
    ``_load_entries``/``append_label_change`` — so labels are exactly consistent
    with the given entries without reading the live label maps, and sorts each
    node's children by timestamp ascending (Pi ``getTree``, session-manager.ts).
    """
    entries = list(entries)

    # Resolve labels from the entries themselves (running fold, last write wins,
    # empty label clears), identical to the incrementally-maintained live maps.
    labels_by_id: dict[str, str] = {}
    label_timestamps_by_id: dict[str, str] = {}
    for entry in entries:
        if isinstance(entry, LabelEntry):
            if entry.label:
                labels_by_id[entry.target_id] = entry.label
                label_timestamps_by_id[entry.target_id] = entry.timestamp
            else:
                labels_by_id.pop(entry.target_id, None)
                label_timestamps_by_id.pop(entry.target_id, None)

    node_map: dict[str, SessionTreeNode] = {}
    roots: list[SessionTreeNode] = []
    for entry in entries:
        node_map[entry.id] = SessionTreeNode(
            entry=entry,
            label=labels_by_id.get(entry.id),
            label_timestamp=label_timestamps_by_id.get(entry.id),
        )
    for entry in entries:
        node = node_map[entry.id]
        if entry.parent_id is None or entry.parent_id == entry.id:
            roots.append(node)
        else:
            parent = node_map.get(entry.parent_id)
            if parent is not None:
                parent.children.append(node)
            else:
                roots.append(node)
    # Sort each node's children by timestamp ascending (oldest first). pipy's
    # canonical ISO-8601 UTC timestamps order lexicographically == chronologically,
    # and list.sort is stable so equal timestamps keep append order. Iterative to
    # avoid stack overflow on deep (linear) histories.
    stack: list[SessionTreeNode] = list(roots)
    while stack:
        node = stack.pop()
        node.children.sort(key=lambda child: child.entry.timestamp)
        stack.extend(node.children)
    return roots


def most_recent_session_file(session_dir: Path) -> Path | None:
    directory = Path(session_dir).expanduser()
    if not directory.is_dir():
        return None
    candidates = sorted(
        (p for p in directory.glob("*.jsonl") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def list_session_files(session_dir: Path) -> list[Path]:
    directory = Path(session_dir).expanduser()
    if not directory.is_dir():
        return []
    return sorted(
        (p for p in directory.glob("*.jsonl") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
