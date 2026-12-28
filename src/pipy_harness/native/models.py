"""Value objects for the native pipy runtime bootstrap."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pipy_harness.native.agent.content import (
    TOOL_ARGUMENTS_MAX_LENGTH,
    TextContent,
    ThinkingContent,
)
from pipy_harness.status import HarnessStatus

if TYPE_CHECKING:
    from pipy_harness.native.agent import AgentMessage, AgentSystemMessage
    from pipy_harness.native.client_identity import ClientIdentity
    from pipy_harness.native.image_attachment import ProviderImageAttachment
    from pipy_harness.native.tools.base import ToolDefinition

PROVIDER_TOOL_INTENT_METADATA_KEY = "pipy_native_tool_intent"
PROVIDER_TOOL_OBSERVATION_FIXTURE_METADATA_KEY = "pipy_native_tool_observation_fixture"
PROVIDER_READ_ONLY_TOOL_FIXTURE_METADATA_KEY = "pipy_native_read_only_tool_fixture"
PROVIDER_PATCH_PROPOSAL_METADATA_KEY = "pipy_native_patch_proposal"
NATIVE_TOOL_OBSERVATION_RECORDED_EVENT = "native.tool.observation.recorded"
NATIVE_PATCH_PROPOSAL_RECORDED_EVENT = "native.patch.proposal.recorded"
NATIVE_PATCH_APPLY_RECORDED_EVENT = "native.patch.apply.recorded"
NATIVE_VERIFICATION_RECORDED_EVENT = "native.verification.recorded"
NATIVE_TOOL_OBSERVATION_STORAGE_KEYS = frozenset(
    {
        "tool_payloads_stored",
        "stdout_stored",
        "stderr_stored",
        "diffs_stored",
        "file_contents_stored",
        "prompt_stored",
        "model_output_stored",
        "provider_responses_stored",
        "raw_transcript_imported",
    }
)
NATIVE_PATCH_PROPOSAL_STORAGE_KEYS = frozenset(
    {
        "patch_text_stored",
        "diffs_stored",
        "file_contents_stored",
        "prompt_stored",
        "model_output_stored",
        "provider_responses_stored",
        "raw_transcript_imported",
        "workspace_mutated",
    }
)
NATIVE_TOOL_OBSERVATION_PAYLOAD_KEYS = frozenset(
    {
        "tool_request_id",
        "turn_index",
        "tool_name",
        "tool_kind",
        "status",
        "reason_label",
        "duration_seconds",
        "tool_payloads_stored",
        "stdout_stored",
        "stderr_stored",
        "diffs_stored",
        "file_contents_stored",
        "prompt_stored",
        "model_output_stored",
        "provider_responses_stored",
        "raw_transcript_imported",
    }
)
NATIVE_PATCH_PROPOSAL_PAYLOAD_KEYS = frozenset(
    {
        "tool_request_id",
        "turn_index",
        "status",
        "reason_label",
        "file_count",
        "operation_count",
        "operation_labels",
        "patch_text_stored",
        "diffs_stored",
        "file_contents_stored",
        "prompt_stored",
        "model_output_stored",
        "provider_responses_stored",
        "raw_transcript_imported",
        "workspace_mutated",
    }
)
NATIVE_PATCH_APPLY_STORAGE_KEYS = frozenset(
    {
        "patch_text_stored",
        "diffs_stored",
        "file_contents_stored",
        "prompt_stored",
        "model_output_stored",
        "provider_responses_stored",
        "raw_transcript_imported",
    }
)
NATIVE_VERIFICATION_STORAGE_KEYS = frozenset(
    {
        "stdout_stored",
        "stderr_stored",
        "command_output_stored",
        "prompt_stored",
        "model_output_stored",
        "provider_responses_stored",
        "raw_transcript_imported",
    }
)


@dataclass(frozen=True, slots=True)
class NativeRunInput:
    """One native pipy turn request owned by the native runtime boundary."""

    goal: str
    cwd: Path
    provider_name: str
    model_id: str
    system_prompt_id: str
    system_prompt_version: str


ProviderHeaderCallback = Callable[[MutableMapping[str, str | None]], None]
"""In-memory extension callback for one provider request's assembled headers."""

CacheRetention = Literal["none", "short", "long"]
"""Pi ``CacheRetention`` (``ai/src/types.ts``): prompt-cache retention preference."""


@dataclass(frozen=True, slots=True)
class ProviderSystemMessage:
    """One transcript system message anchored in a request's history.

    It sits directly before ``ProviderRequest.messages[position]`` (at the
    end when ``position == len(messages)``). Adapters for models that accept
    mid-conversation system messages keep it there (Pi ``resolveTranscript``);
    every other adapter collapses them (``providers/transcript.py``).
    """

    position: int
    message: "AgentSystemMessage"


@dataclass(frozen=True, slots=True)
class ProviderRequest:
    """Request sent across the native provider port.

    The optional `messages` envelope and `available_tools` fields are used
    by the model-driven tool loop (see `pipy_harness.native.coding.session`)
    to carry the conversation history and the tool catalog to providers that
    advertise `supports_tool_calls=True`. Legacy single-turn callers leave
    both empty; providers that do not support tool calls ignore them.
    """

    system_prompt: str
    user_prompt: str
    provider_name: str
    model_id: str
    cwd: Path
    provider_turn_index: int = 0
    provider_turn_label: str = "initial"
    tool_observation: NativeToolObservation | None = None
    messages: tuple["AgentMessage", ...] = ()
    available_tools: tuple["ToolDefinition", ...] = ()
    # Provider-visible image attachments for the *current* user turn (resolved
    # from ``@image:`` references). Multimodal adapters render these as native
    # image blocks attached to the latest user message; text-only providers
    # ignore them. The raw base64 data lives here in memory only and is never
    # archived — only safe metadata (media type / byte count / sha256) is.
    attachments: tuple["ProviderImageAttachment", ...] = ()
    # Live request-only extension seam. Provider adapters invoke it after their
    # mutable request headers are assembled and before the concrete HTTP call;
    # it is intentionally excluded from repr/equality and every archive format.
    provider_header_callback: ProviderHeaderCallback | None = field(
        default=None, repr=False, compare=False
    )
    # Pi ``StreamOptions.sessionId``: the durable product-session id for main
    # agent turns (prompt-cache affinity), a fresh routing id for private
    # summary calls, and ``None`` for callers without a session.
    session_id: str | None = None
    # Pi ``StreamOptions.cacheRetention``; ``None`` is the provider default.
    # Private summary calls force ``"none"`` (Pi ``completeSummarization``).
    cache_retention: CacheRetention | None = None
    # The transcript's system messages (Pi ``TranscriptContext``), leading
    # first, anchored in ``messages``. When set, ``system_prompt`` is their
    # replayed text plus an out-of-band tail (the compaction summary). Empty
    # means the collapse path: ``system_prompt`` and ``available_tools`` only.
    system_messages: tuple[ProviderSystemMessage, ...] = ()
    # Tools a ``before_provider_request`` hook withheld from this request
    # (Pi ``_hiddenDeclarations``): their declarations are hidden from every
    # system message a mid-conversation adapter sends.
    hidden_tool_names: tuple[str, ...] = ()
    # Declared tools the product left out of this request before any hook ran
    # (``codemode.mode: "only"``, Pi ``hiddenDeclarations``). Their
    # declarations are hidden like those of ``hidden_tool_names``; unlike
    # those, the tools stay callable from scripts.
    undeclared_tool_names: tuple[str, ...] = ()
    # Owned request override; host profile defaults are merged only for transport.
    identity: ClientIdentity | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ProviderToolCall:
    """One model-emitted tool intent surfaced by a provider response.

    `provider_correlation_id` is the opaque provider-side id. The Tool-Loop
    Parity Track loop must round-trip it back to the provider in the next
    message but must not use it as a pipy-owned identifier; pipy-owned
    `tool_request_id` values are allocated by the loop, not the provider.
    `arguments_json` is the raw JSON-encoded arguments string returned by the
    provider; loop code is responsible for parsing and schema-validating it
    before constructing a `ToolRequest`.
    """

    provider_correlation_id: str
    tool_name: str
    arguments_json: str
    # Pi ``ToolCall.thoughtSignature`` (Gemini).
    thought_signature: str | None = None

    PROVIDER_CORRELATION_ID_MAX_LENGTH: ClassVar[int] = 256
    TOOL_NAME_MAX_LENGTH: ClassVar[int] = 64
    ARGUMENTS_JSON_MAX_LENGTH: ClassVar[int] = TOOL_ARGUMENTS_MAX_LENGTH

    def __post_init__(self) -> None:
        if (
            not isinstance(self.provider_correlation_id, str)
            or not self.provider_correlation_id
        ):
            raise ValueError(
                "ProviderToolCall requires a non-empty provider_correlation_id"
            )
        if len(self.provider_correlation_id) > self.PROVIDER_CORRELATION_ID_MAX_LENGTH:
            raise ValueError(
                "ProviderToolCall provider_correlation_id exceeds "
                f"{self.PROVIDER_CORRELATION_ID_MAX_LENGTH} characters"
            )
        if not isinstance(self.tool_name, str) or not self.tool_name:
            raise ValueError("ProviderToolCall requires a non-empty tool_name")
        if len(self.tool_name) > self.TOOL_NAME_MAX_LENGTH:
            raise ValueError(
                "ProviderToolCall tool_name exceeds "
                f"{self.TOOL_NAME_MAX_LENGTH} characters"
            )
        if not isinstance(self.arguments_json, str):
            raise ValueError("ProviderToolCall.arguments_json must be a string")
        if len(self.arguments_json) > self.ARGUMENTS_JSON_MAX_LENGTH:
            raise ValueError(
                "ProviderToolCall.arguments_json exceeds "
                f"{self.ARGUMENTS_JSON_MAX_LENGTH} characters"
            )


@dataclass(frozen=True, slots=True)
class ProviderResult:
    """Result returned by a native provider."""

    status: HarnessStatus
    provider_name: str
    model_id: str
    started_at: datetime
    ended_at: datetime
    final_text: str | None = None
    usage: Mapping[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    error_type: str | None = None
    error_message: str | None = None
    tool_calls: tuple[ProviderToolCall, ...] = ()
    # Pi ``AssistantMessage.providerThinkingLevel``: the effort an Anthropic
    # mid-conversation effort model was asked for (also on a failure).
    provider_thinking_level: str | None = None
    # Pi's ordered ``AssistantMessage.content`` when the adapter reports it:
    # the answer on success, what was streamed before a failure otherwise.
    # Its tool calls are the ones in ``tool_calls``. Empty means the text
    # followed by the tool calls.
    content_blocks: tuple[ProviderContentBlock, ...] = ()
    # Pi ``AssistantMessage.api`` of the adapter that answered (replay uses it
    # to tell the same model from another one).
    api: str | None = None


# Each adapter's name for Pi's ``length``: Messages and Bedrock, Chat
# Completions, Mistral, Gemini.
_OUTPUT_LIMIT_REASONS = frozenset(
    {
        "max_tokens",
        "model_context_window_exceeded",
        "length",
        "model_length",
        "continuation",
    }
)


def stopped_at_output_limit(result: ProviderResult) -> bool:
    """Whether the answer ended at the output limit (Pi ``length``), so its
    text may be incomplete. Responses adapters fail such an answer."""
    metadata = result.metadata or {}
    reason = metadata.get("stop_reason", metadata.get("finish_reason"))
    return isinstance(reason, str) and reason.lower() in _OUTPUT_LIMIT_REASONS


ProviderContentBlock = TextContent | ThinkingContent | ProviderToolCall
"""One entry of a provider's ordered assistant output."""


@dataclass(frozen=True, slots=True)
class ProviderPartial:
    """What an adapter had streamed when its request was cancelled.

    Attached to :class:`~pipy_harness.native.cancellation.ProviderCancelledError`
    so the loop keeps Pi's partial aborted message (blocks and
    ``providerThinkingLevel``).
    """

    content_blocks: tuple[ProviderContentBlock, ...] = ()
    provider_thinking_level: str | None = None


class NativeToolStatus(StrEnum):
    """Lifecycle vocabulary for one native tool boundary invocation."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class NativeToolObservationStatus(StrEnum):
    """Terminal status labels allowed on future sanitized tool observations."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class NativeToolObservationReason(StrEnum):
    """Closed safe reason labels for future sanitized tool observation events."""

    TOOL_RESULT_SUCCEEDED = "tool_result_succeeded"
    TOOL_RESULT_FAILED = "tool_result_failed"
    TOOL_RESULT_SKIPPED = "tool_result_skipped"
    UNSUPPORTED_OBSERVATION = "unsupported_observation"
    UNSAFE_OBSERVATION = "unsafe_observation"


class NativeToolApprovalMode(StrEnum):
    """Approval posture represented as data before enforcement exists."""

    NOT_REQUIRED = "not-required"
    REQUIRED = "required"


class NativeToolSandboxMode(StrEnum):
    """Sandbox posture represented as data before enforcement exists."""

    NO_WORKSPACE_ACCESS = "no-workspace-access"
    READ_ONLY_WORKSPACE = "read-only-workspace"
    MUTATING_WORKSPACE = "mutating-workspace"


class NativeReadOnlyToolRequestKind(StrEnum):
    """Safe labels for future bounded read-only workspace inspection requests."""

    EXPLICIT_FILE_EXCERPT = "explicit-file-excerpt"
    SEARCH_EXCERPT = "search-excerpt"


class NativePatchProposalStatus(StrEnum):
    """Terminal status labels for metadata-only patch proposal records."""

    PROPOSED = "proposed"
    SKIPPED = "skipped"


class NativePatchProposalReason(StrEnum):
    """Closed safe reason labels for patch proposal parsing."""

    STRUCTURED_PROPOSAL_ACCEPTED = "structured_proposal_accepted"
    UNSUPPORTED_PROPOSAL = "unsupported_proposal"
    UNSAFE_PROPOSAL = "unsafe_proposal"


class NativePatchProposalOperation(StrEnum):
    """Safe operation labels allowed in metadata-only patch proposals."""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"
    RENAME = "rename"


class NativePatchApplyOperation(StrEnum):
    """Supported supervised workspace mutation operation labels."""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"
    RENAME = "rename"


class NativeVerificationCommand(StrEnum):
    """Allowlisted verification command labels."""

    JUST_CHECK = "just-check"


@dataclass(frozen=True, slots=True)
class NativeToolRequestIdentity:
    """Pipy-owned identity for the current bounded native tool request.

    The native runtime currently has exactly one provider turn and at most one
    no-op tool request. Provider-owned ids and turn indexes are parsed only as
    unsafe/unsupported input; they are not the identity source.
    """

    turn_index: int
    request_position: int

    CURRENT_TURN_INDEX: ClassVar[int] = 0
    CURRENT_REQUEST_POSITION: ClassVar[int] = 0

    @classmethod
    def current_noop(cls) -> "NativeToolRequestIdentity":
        return cls(
            turn_index=cls.CURRENT_TURN_INDEX,
            request_position=cls.CURRENT_REQUEST_POSITION,
        )

    def __post_init__(self) -> None:
        if self.turn_index != self.CURRENT_TURN_INDEX:
            raise ValueError("native tool turn_index is bounded to 0")
        if self.request_position != self.CURRENT_REQUEST_POSITION:
            raise ValueError("native tool request_position is bounded to 0")

    @property
    def request_id(self) -> str:
        # This formula is valid only under the current one-turn/one-request bound.
        # Future multi-turn or multi-request work must replace the identity shape.
        request_number = self.turn_index + self.request_position + 1
        return f"native-tool-{request_number:04d}"


@dataclass(frozen=True, slots=True)
class NativeToolApprovalPolicy:
    """Approval policy attached to a native tool request."""

    mode: NativeToolApprovalMode = NativeToolApprovalMode.NOT_REQUIRED

    @property
    def label(self) -> str:
        return self.mode.value


@dataclass(frozen=True, slots=True)
class NativeToolSandboxPolicy:
    """Sandbox policy attached to a native tool request."""

    mode: NativeToolSandboxMode = NativeToolSandboxMode.NO_WORKSPACE_ACCESS
    workspace_read_allowed: bool = False
    filesystem_mutation_allowed: bool = False
    shell_execution_allowed: bool = False
    network_access_allowed: bool = False

    @property
    def label(self) -> str:
        return self.mode.value


@dataclass(frozen=True, slots=True)
class NativeToolRequest:
    """Privacy-safe request sent across the native tool port."""

    request_id: str
    tool_name: str
    tool_kind: str
    approval_policy: NativeToolApprovalPolicy
    sandbox_policy: NativeToolSandboxPolicy
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class NativeReadOnlyToolLimits:
    """Upper-bound metadata for future bounded read-only workspace inspection."""

    per_excerpt_bytes: int = 4 * 1024
    per_excerpt_lines: int = 80
    per_source_file_bytes: int = 8 * 1024
    per_source_file_lines: int = 160
    total_context_bytes: int = 24 * 1024
    total_context_lines: int = 480
    max_excerpts: int = 12
    max_distinct_source_files: int = 6

    MAX_PER_EXCERPT_BYTES: ClassVar[int] = 4 * 1024
    MAX_PER_EXCERPT_LINES: ClassVar[int] = 80
    MAX_PER_SOURCE_FILE_BYTES: ClassVar[int] = 8 * 1024
    MAX_PER_SOURCE_FILE_LINES: ClassVar[int] = 160
    MAX_TOTAL_CONTEXT_BYTES: ClassVar[int] = 24 * 1024
    MAX_TOTAL_CONTEXT_LINES: ClassVar[int] = 480
    MAX_EXCERPTS: ClassVar[int] = 12
    MAX_DISTINCT_SOURCE_FILES: ClassVar[int] = 6

    def __post_init__(self) -> None:
        for field_name, upper_bound in (
            ("per_excerpt_bytes", self.MAX_PER_EXCERPT_BYTES),
            ("per_excerpt_lines", self.MAX_PER_EXCERPT_LINES),
            ("per_source_file_bytes", self.MAX_PER_SOURCE_FILE_BYTES),
            ("per_source_file_lines", self.MAX_PER_SOURCE_FILE_LINES),
            ("total_context_bytes", self.MAX_TOTAL_CONTEXT_BYTES),
            ("total_context_lines", self.MAX_TOTAL_CONTEXT_LINES),
            ("max_excerpts", self.MAX_EXCERPTS),
            ("max_distinct_source_files", self.MAX_DISTINCT_SOURCE_FILES),
        ):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"{field_name} must be an integer")
            if value < 0 or value > upper_bound:
                raise ValueError(f"{field_name} must be between 0 and {upper_bound}")


@dataclass(frozen=True, slots=True)
class NativeReadOnlyToolRequest:
    """Inert metadata-only request shape for future read-only workspace tools."""

    tool_request_id: str
    turn_index: int
    request_kind: NativeReadOnlyToolRequestKind
    tool_name: str = "read_only_repo_inspection"
    tool_kind: str = "read_only_workspace"
    approval_policy: NativeToolApprovalPolicy = field(
        default_factory=lambda: NativeToolApprovalPolicy(
            mode=NativeToolApprovalMode.REQUIRED
        )
    )
    sandbox_policy: NativeToolSandboxPolicy = field(
        default_factory=lambda: NativeToolSandboxPolicy(
            mode=NativeToolSandboxMode.READ_ONLY_WORKSPACE,
            workspace_read_allowed=True,
        )
    )
    limits: NativeReadOnlyToolLimits = field(default_factory=NativeReadOnlyToolLimits)
    scope_label: str | None = None
    tool_payloads_stored: bool = False
    stdout_stored: bool = False
    stderr_stored: bool = False
    diffs_stored: bool = False
    file_contents_stored: bool = False
    prompt_stored: bool = False
    model_output_stored: bool = False
    provider_responses_stored: bool = False
    raw_transcript_imported: bool = False

    def __post_init__(self) -> None:
        _validate_pipy_owned_request_identity(
            self.tool_request_id,
            self.turn_index,
            request_name="read-only workspace inspection",
        )
        _validate_read_only_request_policy(
            self.approval_policy,
            self.sandbox_policy,
        )
        _validate_false_fields(
            self,
            (
                "tool_payloads_stored",
                "stdout_stored",
                "stderr_stored",
                "diffs_stored",
                "file_contents_stored",
                "prompt_stored",
                "model_output_stored",
                "provider_responses_stored",
                "raw_transcript_imported",
            ),
            invariant_name="inert read-only requests",
        )
        _validate_optional_scope_label(self.scope_label)


@dataclass(frozen=True, slots=True)
class NativeToolIntent:
    """Sanitized internal provider-to-tool intent.

    This is not a raw provider tool-call object. It carries only safe labels,
    policy booleans, and optional sanitized metadata for one bounded native
    no-op invocation.
    """

    request_id: str
    tool_name: str
    tool_kind: str
    turn_index: int
    intent_source: str
    approval_policy: NativeToolApprovalPolicy
    sandbox_policy: NativeToolSandboxPolicy
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class NativeToolResult:
    """Privacy-safe result returned by a native tool."""

    request_id: str
    tool_name: str
    status: NativeToolStatus
    started_at: datetime
    ended_at: datetime
    metadata: dict[str, Any] | None = None
    error_type: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class NativeToolObservation:
    """Sanitized internal observation shape for a future post-tool turn.

    The runtime emits and forwards this value only through explicitly bounded
    metadata-only post-tool paths.
    """

    tool_request_id: str
    turn_index: int
    tool_name: str
    tool_kind: str
    status: NativeToolObservationStatus
    reason_label: NativeToolObservationReason | None = None
    duration_seconds: float | None = None
    tool_payloads_stored: bool = False
    stdout_stored: bool = False
    stderr_stored: bool = False
    diffs_stored: bool = False
    file_contents_stored: bool = False
    prompt_stored: bool = False
    model_output_stored: bool = False
    provider_responses_stored: bool = False
    raw_transcript_imported: bool = False


@dataclass(frozen=True, slots=True)
class NativePatchProposal:
    """Sanitized proposal metadata recorded before any future write boundary.

    This is not a patch, diff, provider tool payload, or file-content carrier.
    It stores only closed labels, bounded counts, and false storage booleans.
    """

    tool_request_id: str
    turn_index: int
    status: NativePatchProposalStatus
    reason_label: NativePatchProposalReason | None = None
    file_count: int = 0
    operation_count: int = 0
    operation_labels: tuple[NativePatchProposalOperation, ...] = ()
    patch_text_stored: bool = False
    diffs_stored: bool = False
    file_contents_stored: bool = False
    prompt_stored: bool = False
    model_output_stored: bool = False
    provider_responses_stored: bool = False
    raw_transcript_imported: bool = False
    workspace_mutated: bool = False

    MAX_FILE_COUNT: ClassVar[int] = 50
    MAX_OPERATION_COUNT: ClassVar[int] = 200
    MAX_OPERATION_LABELS: ClassVar[int] = 8

    def __post_init__(self) -> None:
        _validate_pipy_owned_request_identity(
            self.tool_request_id,
            self.turn_index,
            request_name="patch proposal",
        )
        _validate_bounded_integer_fields(
            (
                ("file_count", self.file_count, self.MAX_FILE_COUNT),
                ("operation_count", self.operation_count, self.MAX_OPERATION_COUNT),
            )
        )
        _validate_patch_proposal_operation_labels(
            self.operation_labels,
            max_labels=self.MAX_OPERATION_LABELS,
        )
        _validate_false_fields(
            self,
            NATIVE_PATCH_PROPOSAL_STORAGE_KEYS,
            invariant_name="patch proposals",
        )


@dataclass(frozen=True, slots=True)
class NativePatchApplyOperationRequest:
    """One human-reviewed in-memory patch apply operation.

    New file text is carried only in memory for the mutating tool. It must not
    be copied into archive events, Markdown summaries, or structured stdout.
    """

    operation: NativePatchApplyOperation
    workspace_relative_path: str
    new_text: str | None = None
    expected_sha256: str | None = None
    target_workspace_relative_path: str | None = None


@dataclass(frozen=True, slots=True)
class NativePatchApplyRequest:
    """Pipy-owned, human-reviewed request for one bounded patch application."""

    tool_request_id: str
    turn_index: int
    operations: tuple[NativePatchApplyOperationRequest, ...]
    request_source: str = "pipy-owned-human-reviewed"
    approval_policy: NativeToolApprovalPolicy = field(
        default_factory=lambda: NativeToolApprovalPolicy(
            mode=NativeToolApprovalMode.REQUIRED
        )
    )
    sandbox_policy: NativeToolSandboxPolicy = field(
        default_factory=lambda: NativeToolSandboxPolicy(
            mode=NativeToolSandboxMode.MUTATING_WORKSPACE,
            workspace_read_allowed=True,
            filesystem_mutation_allowed=True,
        )
    )
    scope_label: str | None = None
    patch_text_stored: bool = False
    diffs_stored: bool = False
    file_contents_stored: bool = False
    prompt_stored: bool = False
    model_output_stored: bool = False
    provider_responses_stored: bool = False
    raw_transcript_imported: bool = False

    MAX_FILE_COUNT: ClassVar[int] = 5
    MAX_OPERATION_COUNT: ClassVar[int] = 10

    def __post_init__(self) -> None:
        _validate_pipy_owned_request_identity(
            self.tool_request_id,
            self.turn_index,
            request_name="patch apply",
        )
        _validate_patch_apply_request_policy(
            self.request_source,
            self.approval_policy,
            self.sandbox_policy,
        )
        _validate_patch_apply_operations(
            self.operations,
            max_operations=self.MAX_OPERATION_COUNT,
            max_files=self.MAX_FILE_COUNT,
        )
        _validate_false_fields(
            self,
            NATIVE_PATCH_APPLY_STORAGE_KEYS,
            invariant_name="patch apply requests",
        )
        _validate_optional_scope_label(self.scope_label)


@dataclass(frozen=True, slots=True)
class NativeVerificationRequest:
    """Pipy-owned request for one supervised verification command.

    The request carries a safe label, not shell text. Execution code maps the
    supported label to an argv internally and never archives stdout or stderr.
    """

    tool_request_id: str
    turn_index: int
    command_label: NativeVerificationCommand | str
    request_source: str = "pipy-owned-human-reviewed"
    approval_policy: NativeToolApprovalPolicy = field(
        default_factory=lambda: NativeToolApprovalPolicy(
            mode=NativeToolApprovalMode.REQUIRED
        )
    )
    sandbox_policy: NativeToolSandboxPolicy = field(
        default_factory=lambda: NativeToolSandboxPolicy(
            mode=NativeToolSandboxMode.READ_ONLY_WORKSPACE,
            workspace_read_allowed=True,
            shell_execution_allowed=True,
        )
    )
    scope_label: str | None = None
    stdout_stored: bool = False
    stderr_stored: bool = False
    command_output_stored: bool = False
    prompt_stored: bool = False
    model_output_stored: bool = False
    provider_responses_stored: bool = False
    raw_transcript_imported: bool = False

    def __post_init__(self) -> None:
        identity = NativeToolRequestIdentity.current_noop()
        if self.tool_request_id != identity.request_id:
            raise ValueError("verification requires pipy-owned tool_request_id")
        if self.turn_index != identity.turn_index:
            raise ValueError("verification requires pipy-owned turn_index")
        if self.request_source != "pipy-owned-human-reviewed":
            raise ValueError(
                "verification requires pipy-owned human-reviewed request source"
            )
        if not isinstance(self.command_label, NativeVerificationCommand | str):
            raise ValueError("verification command_label must be a safe label")
        if isinstance(self.command_label, str) and (
            not self.command_label or len(self.command_label) > 80
        ):
            raise ValueError(
                "verification command_label must be a short non-empty label"
            )
        for field_name in NATIVE_VERIFICATION_STORAGE_KEYS:
            if getattr(self, field_name) is not False:
                raise ValueError(
                    f"{field_name} must remain false for verification requests"
                )
        if self.scope_label is not None:
            _validate_scope_label(self.scope_label)


@dataclass(frozen=True, slots=True)
class NativeRunOutput:
    """Native session result before adaptation into the harness result shape."""

    status: HarnessStatus
    exit_code: int
    started_at: datetime
    ended_at: datetime
    final_text: str | None = None
    provider_name: str | None = None
    model_id: str | None = None
    usage: Mapping[str, Any] | None = None
    error_type: str | None = None
    error_message: str | None = None


def _validate_pipy_owned_request_identity(
    tool_request_id: str,
    turn_index: int,
    *,
    request_name: str,
) -> None:
    identity = NativeToolRequestIdentity.current_noop()
    if tool_request_id != identity.request_id:
        raise ValueError(f"{request_name} requires pipy-owned tool_request_id")
    if turn_index != identity.turn_index:
        raise ValueError(f"{request_name} requires pipy-owned turn_index")


def _validate_read_only_request_policy(
    approval_policy: NativeToolApprovalPolicy,
    sandbox_policy: NativeToolSandboxPolicy,
) -> None:
    if approval_policy.mode not in {
        NativeToolApprovalMode.NOT_REQUIRED,
        NativeToolApprovalMode.REQUIRED,
    }:
        raise ValueError(
            "read-only workspace inspection has unsupported approval policy"
        )
    if sandbox_policy.mode != NativeToolSandboxMode.READ_ONLY_WORKSPACE:
        raise ValueError(
            "read-only workspace inspection requires read-only-workspace sandbox"
        )
    if sandbox_policy.workspace_read_allowed is not True:
        raise ValueError(
            "read-only workspace inspection requires workspace_read_allowed"
        )
    for field_name in (
        "filesystem_mutation_allowed",
        "shell_execution_allowed",
        "network_access_allowed",
    ):
        if getattr(sandbox_policy, field_name) is not False:
            raise ValueError(f"read-only workspace inspection forbids {field_name}")


def _validate_bounded_integer_fields(
    fields_and_bounds: Iterable[tuple[str, object, int]],
) -> None:
    for field_name, value, upper_bound in fields_and_bounds:
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{field_name} must be an integer")
        if value < 0 or value > upper_bound:
            raise ValueError(f"{field_name} must be between 0 and {upper_bound}")


def _validate_patch_proposal_operation_labels(
    operation_labels: tuple[NativePatchProposalOperation, ...],
    *,
    max_labels: int,
) -> None:
    if len(operation_labels) > max_labels:
        raise ValueError("operation_labels exceeds the bounded metadata limit")
    for operation_label in operation_labels:
        if not isinstance(operation_label, NativePatchProposalOperation):
            raise ValueError("operation_labels must use native patch proposal labels")


def _validate_patch_apply_request_policy(
    request_source: str,
    approval_policy: NativeToolApprovalPolicy,
    sandbox_policy: NativeToolSandboxPolicy,
) -> None:
    if request_source != "pipy-owned-human-reviewed":
        raise ValueError(
            "patch apply requires pipy-owned human-reviewed request source"
        )
    if approval_policy.mode != NativeToolApprovalMode.REQUIRED:
        raise ValueError("patch apply requires approval")
    _validate_patch_apply_sandbox_policy(sandbox_policy)


def _validate_patch_apply_sandbox_policy(
    sandbox_policy: NativeToolSandboxPolicy,
) -> None:
    if sandbox_policy.mode != NativeToolSandboxMode.MUTATING_WORKSPACE:
        raise ValueError("patch apply requires mutating-workspace sandbox")
    if sandbox_policy.workspace_read_allowed is not True:
        raise ValueError("patch apply requires workspace_read_allowed")
    if sandbox_policy.filesystem_mutation_allowed is not True:
        raise ValueError("patch apply requires filesystem_mutation_allowed")
    if sandbox_policy.shell_execution_allowed is not False:
        raise ValueError("patch apply forbids shell_execution_allowed")
    if sandbox_policy.network_access_allowed is not False:
        raise ValueError("patch apply forbids network_access_allowed")


def _validate_patch_apply_operations(
    operations: tuple[NativePatchApplyOperationRequest, ...],
    *,
    max_operations: int,
    max_files: int,
) -> None:
    if not operations:
        raise ValueError("patch apply requires at least one operation")
    if len(operations) > max_operations:
        raise ValueError("patch apply operation count exceeds the bounded limit")
    distinct_paths: set[str] = set()
    for operation_value in operations:
        operation = _validate_patch_apply_operation_shape(operation_value)
        _validate_patch_apply_operation_constraints(operation)
        _record_patch_apply_operation_paths(operation, distinct_paths)
    if len(distinct_paths) > max_files:
        raise ValueError("patch apply file count exceeds the bounded limit")


def _validate_patch_apply_operation_shape(
    operation: object,
) -> NativePatchApplyOperationRequest:
    if not isinstance(operation, NativePatchApplyOperationRequest):
        raise ValueError("patch apply operations must use native request objects")
    if not isinstance(operation.operation, NativePatchApplyOperation):
        raise ValueError("patch apply operation labels must be native labels")
    if not isinstance(operation.workspace_relative_path, str):
        raise ValueError("patch apply workspace_relative_path must be a string")
    if operation.new_text is not None and not isinstance(operation.new_text, str):
        raise ValueError("patch apply new_text must be a string")
    if operation.expected_sha256 is not None and not isinstance(
        operation.expected_sha256, str
    ):
        raise ValueError("patch apply expected_sha256 must be a string")
    if operation.target_workspace_relative_path is not None and not isinstance(
        operation.target_workspace_relative_path, str
    ):
        raise ValueError("patch apply target_workspace_relative_path must be a string")
    return operation


def _validate_patch_apply_operation_constraints(
    operation: NativePatchApplyOperationRequest,
) -> None:
    if (
        operation.operation != NativePatchApplyOperation.RENAME
        and operation.target_workspace_relative_path is not None
    ):
        raise ValueError(
            "patch apply target paths are supported only for rename operations"
        )
    if operation.operation == NativePatchApplyOperation.RENAME:
        if operation.target_workspace_relative_path is None:
            raise ValueError("patch apply rename requires a target path")
        if operation.new_text is not None:
            raise ValueError("patch apply rename must not carry new_text")
    if operation.operation == NativePatchApplyOperation.DELETE and (
        operation.new_text is not None
        or operation.target_workspace_relative_path is not None
    ):
        raise ValueError("patch apply delete must not carry new_text or target path")


def _record_patch_apply_operation_paths(
    operation: NativePatchApplyOperationRequest,
    distinct_paths: set[str],
) -> None:
    paths_for_operation = [operation.workspace_relative_path]
    if operation.target_workspace_relative_path is not None:
        paths_for_operation.append(operation.target_workspace_relative_path)
    for workspace_path in paths_for_operation:
        if workspace_path in distinct_paths:
            raise ValueError("patch apply operations must not overlap workspace paths")
        distinct_paths.add(workspace_path)


def _validate_false_fields(
    value: object,
    field_names: Iterable[str],
    *,
    invariant_name: str,
) -> None:
    for field_name in field_names:
        if getattr(value, field_name) is not False:
            raise ValueError(f"{field_name} must remain false for {invariant_name}")


def _validate_optional_scope_label(value: str | None) -> None:
    if value is not None:
        _validate_scope_label(value)


def _validate_scope_label(value: str) -> None:
    if not isinstance(value, str):
        raise ValueError("scope_label must be a string")
    if not value or len(value) > 80:
        raise ValueError("scope_label must be a short non-empty label")
    if any(separator in value for separator in ("/", "\\", "~")):
        raise ValueError("scope_label must not be a filesystem path")
    if value in {".", ".."} or value.startswith("."):
        raise ValueError("scope_label must not be a filesystem path")
