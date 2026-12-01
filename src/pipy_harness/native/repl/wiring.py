"""Production composition phases for one native REPL session.

The concrete session facade passes only explicit values and its two established
factory seams.  Each phase returns an immutable record; live run mutation remains
owned by ``RunControlState`` and the collaborators assembled here.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TextIO, cast

import pipy_harness.native.repl.loop_step as _repl_loop_step
from pipy_harness.models import HarnessStatus
from pipy_harness.native import extension_hooks as _extension_hooks
from pipy_harness.native.agent import (
    AgentEventSink,
    AgentTranscriptMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.provider_turn import (
    ProviderTurnExecutor,
    RpcRetryControl,
    _AbortCallbackSignal,
)
from pipy_harness.native.agent.runtime_ports import (
    AgentQueuedInput,
    AgentQueuedInputKind,
    AgentQueuedInputPort,
)
from pipy_harness.native.agent.tools import ToolInterruptWaiter
from pipy_harness.native.agent.usage import (
    AgentProviderUsageSample,
    AgentUsageAccumulator,
)
from pipy_harness.native.agent_adapters import (
    NativeProductSessionActionSink as NativeProductSessionActionSink,
)
from pipy_harness.native.agent_adapters import (
    ProductSessionEventProjection,
    SynchronousAgentEventComposite,
    WorkflowArchiveAgentEventAdapter,
)
from pipy_harness.native.agent_loop_policy import (
    NativeAgentProviderRequestPolicy,
    NativeAgentToolPolicy,
)
from pipy_harness.native.agent_runtime import (
    NativeAgentQueuedInputPort as NativeAgentQueuedInputPort,
)
from pipy_harness.native.agent_runtime import (
    NativeAgentUsagePublisher as NativeAgentUsagePublisher,
)
from pipy_harness.native.automation.agent_events import AutomationAgentEventAdapter
from pipy_harness.native.automation.events import (
    AutomationEventSink,
    AutomationUi,
    automation_ui,
)
from pipy_harness.native.changelog import (
    changelog_startup,
    read_changelog_entries,
)
from pipy_harness.native.chrome import (
    _ChromeFooterEffects,
    print_startup_chrome,
)
from pipy_harness.native.clipboard import ClipboardResult
from pipy_harness.native.coding import CodingInputQueue
from pipy_harness.native.coding.compaction import CodingCompactionOutcome
from pipy_harness.native.coding.effects import CodingEffectCoordinator
from pipy_harness.native.coding.input_queue import _ExternalAbortSignalView
from pipy_harness.native.coding.product_session import (
    CodingProductSessionCallbacks,
    CodingProductSessionCompaction,
    CodingProductSessionContext,
    CodingProductSessionCoordinator,
)
from pipy_harness.native.coding.result import CodingSessionResult
from pipy_harness.native.coding.session_controller import (
    CodingCommandEffects,
    CodingSessionController,
    LoopStepSignal,
    _CallableCodingCommandEffects,
    _CodingSessionLifetime,
    _NativeSessionControlBridge,
    _NativeTransitionControlError,
)
from pipy_harness.native.coding.state import CodingSessionState
from pipy_harness.native.coding.summary_recovery import RECOVERY_WARNING
from pipy_harness.native.coding.summary_retry import (
    SummaryRetrySource,
    SummaryRetryStatus,
    summary_retry_event,
)
from pipy_harness.native.diagnostics import emit_diagnostic
from pipy_harness.native.extension_hooks import (
    _activate_workspace_extensions,
)
from pipy_harness.native.extension_hooks import (
    dispatch_session_before_hooks as dispatch_session_before_hooks,
)
from pipy_harness.native.extension_types import (
    ExtensionUiDriver,
    QueuedCustomMessage,
    QueuedUserMessage,
    normalize_shortcut_key,
)
from pipy_harness.native.extensions.activation import _ExtensionCandidate
from pipy_harness.native.extensions.contracts import (
    ExtensionActivationBatch,
    _ExtensionRuntime,
)
from pipy_harness.native.extensions.flag_tokens import parse_extension_flag_tokens
from pipy_harness.native.keybindings import KeybindingsManager
from pipy_harness.native.mcp.commands import McpCommand, run_step_inline
from pipy_harness.native.mcp.sign_in import open_browser
from pipy_harness.native.package_resources import PackageResourceRoots
from pipy_harness.native.package_runtime import (
    compose_package_runtime,
)
from pipy_harness.native.project_trust import (
    has_trust_requiring_project_resources,
)
from pipy_harness.native.prompt_history import PromptHistoryStore
from pipy_harness.native.repl.collaborators import SessionCollaborators
from pipy_harness.native.repl.command_menu import (
    published_command_surface,
    tool_loop_command_descriptions,
    tool_loop_command_names,
)
from pipy_harness.native.repl.command_router import BuiltinCommandInterpreter
from pipy_harness.native.repl.execution_projections import (
    SessionExecutionProjections,
    apply_startup_provider_projection,
)
from pipy_harness.native.repl.extension_attach import (
    AttachGenerationRefusal,
    ExtensionAttachInput,
    StartupAttachPorts,
    StartupGenerationAttachment,
    attach_generation,
)
from pipy_harness.native.repl.extension_operations import (
    SessionExtensionOperations,
)
from pipy_harness.native.repl.extension_reports import ExtensionReports
from pipy_harness.native.repl.loop_scope import (
    ReplLoopScope,
    RunControlState,
)
from pipy_harness.native.repl.mcp_command import (
    ArgumentCompleter,
    McpSessionCommand,
    interruptible_steps,
    terminal_manager_view,
)
from pipy_harness.native.repl.mcp_loading import FollowedExtensions, load_mcp_servers
from pipy_harness.native.repl.mcp_session import McpSession
from pipy_harness.native.repl.mcp_waits import McpSessionWaits
from pipy_harness.native.repl.provider_selection import ProviderMutationEffects
from pipy_harness.native.repl.reload import (
    ImplicitTrustState,
    apply_image_settings,
)
from pipy_harness.native.repl.selector_actions import slash_argument_completer
from pipy_harness.native.repl.session_command_port import (
    SessionCommandPort,
    bind_session_command_port,
)
from pipy_harness.native.repl.session_transition import (
    CanonicalSessionLeaseRegistry,
    CanonicalSessionLeaseSlot,
    ProductSessionTransitionResult,
    SessionTransitionCoordinator,
    rebuild_replaced_session,
)
from pipy_harness.native.repl.turn_leaves import (
    CANCEL_JOIN_TIMEOUT_SECONDS,
    pricing_for,
    raise_first,
    wait_for_escape,
    wait_for_external_tool_interrupt,
)
from pipy_harness.native.repl_input import (
    NativeReplInput,
)
from pipy_harness.native.repl_state import (
    NativeReplProviderState,
    StaticNativeReplProviderState,
)
from pipy_harness.native.resource_loading import RuntimeResourceOptions
from pipy_harness.native.resources import (
    WorkspaceResources,
)
from pipy_harness.native.session_builtins import codemode_loadout
from pipy_harness.native.session_generation import (
    ExtensionCommandProjection,
    ExtensionProjection,
    SessionGenerationRef,
    startup_candidate_scope,
)
from pipy_harness.native.session_resume import (
    ResumeContext,
    compose_resume_status_line,
)
from pipy_harness.native.session_state_lock import SessionStateLock
from pipy_harness.native.session_tree import (
    NativeSessionTree,
)
from pipy_harness.native.session_tree_commands import (
    sanitize_label_text,
)
from pipy_harness.native.settings import SettingsManager
from pipy_harness.native.system_prompt_sections import (
    SystemPromptSections,
    SystemPromptSource,
    SystemPromptTemplate,
    sections_for_prompt,
)
from pipy_harness.native.tool_capabilities import (
    NativeToolCapabilities,
    NativeToolCapabilitySnapshot,
    ToolFilterOptions,
)
from pipy_harness.native.tool_renderers import (
    _ToolLoopRenderer as _ToolLoopRenderer,
)
from pipy_harness.native.tools import ToolPort
from pipy_harness.native.tools.prompts import prompt_guidelines, prompt_snippets
from pipy_harness.native.tools.registry import with_image_auto_resize
from pipy_harness.native.tui import TerminalUi, _LiveExtensionUiDriver
from pipy_harness.native.ui import RenderingAgentEventAdapter
from pipy_harness.native.ui.components.custom_entry_renderer import (
    CustomEntryRenderer,
    CustomEntryTerminalTarget,
)
from pipy_harness.native.ui.components.session_history import SessionHistoryRenderer
from pipy_harness.native.ui.components.tool_loop_renderer import TuiToolLoopRenderer
from pipy_harness.native.version_check import pipy_version


def _system_sections_source(
    source: SystemPromptSource,
    fixed: SystemPromptSections,
    tool_capabilities: NativeToolCapabilities,
    ctl: RunControlState,
) -> Callable[[], SystemPromptSections]:
    """Each run's prompt sections (Pi rebuilds them for the active tools).

    A template renders for the live active tool names and the session's
    current skills, so an extension `set_active_tools` or a `/reload` changes
    the next run's `tools`/`rules`/`skills` sections (Pi `_rebuildSystemPrompt`).
    The live template also carries reloaded project and replace/append inputs.
    Initialize that holder once; fixed sections stay as given.
    """

    if isinstance(source, SystemPromptTemplate):
        with ctl.coding_effects.lock:
            ctl.prompt_template = source

        def render_sections() -> SystemPromptSections:
            snapshot = NativeToolCapabilitySnapshot(
                tool_capabilities, tool_capabilities.state
            )
            # The tool list and rules match the declarations a request
            # carries: hidden declarations are not listed (Pi ``hiddenTools``).
            hidden = snapshot.hidden_declarations()
            # Pi ``_rebuildSystemPrompt``: the snippets and guidelines of the
            # registered tools' definitions, extension tools' included.
            registered = tuple(
                port.definition for port in snapshot.state.registry.values()
            )
            with ctl.coding_effects.lock:
                template = ctl.prompt_template
                skills = ctl.workspace_resources.skills
            assert template is not None
            return replace(
                template,
                skills=skills,
                tool_snippets=prompt_snippets(registered),
                tool_guidelines=prompt_guidelines(registered),
            ).sections(
                tuple(
                    definition.name
                    for definition in snapshot.definitions()
                    if definition.name not in hidden
                )
            )

        return render_sections
    return lambda: fixed


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionWiringInput:
    candidate: _ExtensionCandidate
    cwd: Path
    input_stream: TextIO
    output_stream: TextIO
    error_stream: TextIO
    system_prompt: str
    system_prompt_sections: SystemPromptSource
    provider_name: str | None
    model_id: str | None
    build_terminal_ui: Callable[..., TerminalUi | None]
    build_repl_input: Callable[..., NativeReplInput]
    coding_state: CodingSessionState
    abort_event: (
        threading.Event | _AbortCallbackSignal | _NativeSessionControlBridge | None
    )
    agent_event_sink: AgentEventSink | None
    automation_observer: AutomationEventSink | None
    clipboard_copy: Callable[..., ClipboardResult]
    implicit_trust: ImplicitTrustState
    initial_extension_batch: ExtensionActivationBatch | None
    initial_messages: tuple[str, ...]
    keybindings_manager: KeybindingsManager | None
    native_session: NativeSessionTree | None
    prompt_history_store: PromptHistoryStore | None
    provider_state: NativeReplProviderState | StaticNativeReplProviderState | None
    resource_options: RuntimeResourceOptions
    resume_branch_label: str | None
    resume_context: ResumeContext | None
    settings_manager: SettingsManager | None
    tool_budget: int
    tool_filter_options: ToolFilterOptions
    tool_registry: dict[str, ToolPort]
    verbose_startup: bool


@dataclass(frozen=True, slots=True)
class _LoopDelegation:
    loop_controller: CodingSessionController
    step_once: Callable[[], LoopStepSignal]
    step_until_idle: Callable[[], LoopStepSignal]
    finalize: Callable[[], CodingSessionResult]
    fire_session_start: Callable[[], None]
    fire_session_shutdown: Callable[[], None]
    consume_settle_pending: Callable[[], bool]
    close_extension_session: Callable[[], None]
    clear_extension_chrome: Callable[[], None]


@dataclass(frozen=True, slots=True)
class SessionWiring:
    startup_failure: CodingSessionResult | None
    delegation: _LoopDelegation | None
    control_bridge: _NativeSessionControlBridge | None = None
    transition: SessionTransitionCoordinator | None = None


@dataclass(frozen=True, slots=True)
class _RpcSessionTransitionPort:
    """Opaque admitted-transition port for the headless RPC transport."""

    bridge: _NativeSessionControlBridge
    transition: SessionTransitionCoordinator
    leases: CanonicalSessionLeaseSlot

    def _run(
        self, operation: Callable[[], ProductSessionTransitionResult]
    ) -> ProductSessionTransitionResult | None:
        claim = self.bridge.admit_transition_operation()
        if claim is None:
            return None
        try:
            result = operation()
        except BaseException as primary:
            try:
                self.bridge.settle_transition_operation(claim)
            except BaseException as settlement:  # noqa: BLE001 - fail closed
                error = _NativeTransitionControlError(
                    "native transition operation settlement failed"
                )
                error.add_note(f"transition primary was {type(primary).__name__}")
                raise error from settlement
            raise
        else:
            try:
                self.bridge.settle_transition_operation(claim)
            except BaseException as settlement:  # noqa: BLE001 - fail closed
                raise _NativeTransitionControlError(
                    "native transition operation settlement failed"
                ) from settlement
            return result

    def new_session(self) -> ProductSessionTransitionResult | None:
        return self._run(lambda: self.transition.new_admitted(leases=self.leases))

    def switch_session(
        self, session_path: Path
    ) -> ProductSessionTransitionResult | None:
        return self._run(
            lambda: self.transition.switch_admitted(session_path, leases=self.leases)
        )

    def fork(
        self, entry_id: str | None, *, clone: bool
    ) -> ProductSessionTransitionResult | None:
        return self._run(
            lambda: self.transition.fork_admitted(
                entry_id,
                operation="clone" if clone else "fork",
                leases=self.leases,
            )
        )

    def active_tree(self) -> NativeSessionTree:
        return self.transition.get_tree()


def _bind_rpc_transition_port(
    bridge: _NativeSessionControlBridge,
    transition: SessionTransitionCoordinator,
    active_tree: NativeSessionTree,
    controller: CodingSessionController,
) -> None:
    initial_lease = None
    try:
        if active_tree.path is not None and active_tree.persist:
            initial_lease = CanonicalSessionLeaseRegistry.claim(active_tree.path)
            active_tree.require_writer()
            if active_tree.close_writer_with_session:
                initial_lease.owned_tree = active_tree
        slot = CanonicalSessionLeaseSlot(initial_lease)
        controller.bind_rpc_transition_port(
            _RpcSessionTransitionPort(bridge, transition, slot), slot.finish
        )
    except BaseException:
        if initial_lease is not None:
            initial_lease.finish()
        raise


def _control_bridge(inputs: SessionWiringInput) -> _NativeSessionControlBridge | None:
    """Recognize the private bridge on the established abort/input carrier."""

    return (
        inputs.abort_event
        if isinstance(inputs.abort_event, _NativeSessionControlBridge)
        else None
    )


def _prompt_mode(inputs: SessionWiringInput) -> bool:
    """Whether the session reads prompts (print and JSON mode)."""

    return getattr(inputs.input_stream, "is_prompt", False) is True


def _runtime_abort_event(
    inputs: SessionWiringInput,
    control: CodingSessionController | None = None,
) -> threading.Event | _AbortCallbackSignal | None:
    """Return the bound native abort view when the private bridge is active."""

    if isinstance(inputs.abort_event, _NativeSessionControlBridge):
        if control is None:
            return None
        return cast(threading.Event | _AbortCallbackSignal, control.control.abort_view)
    return inputs.abort_event


def _publish_bridge_failure(inputs: SessionWiringInput, error: BaseException) -> None:
    """Unblock a private startup waiter without changing the primary failure."""

    bridge = _control_bridge(inputs)
    if bridge is not None:
        bridge.publish_failure(error)


@dataclass
class _PreparedCodingSession:
    """Bound existing composition callbacks to one controller lifetime."""

    wiring: SessionWiring
    lifetime: _CodingSessionLifetime | None
    _startup_closed: bool = field(default=False, init=False)
    _transition_leases: CanonicalSessionLeaseSlot | None = field(
        default=None, init=False
    )

    def enqueue_seed(self, content: ProductContent) -> None:
        if self.lifetime is None:
            raise RuntimeError("coding session startup failed")
        self.lifetime.enqueue_seed(content)

    def bind_external_abort_signal(self, signal: _ExternalAbortSignalView) -> None:
        if self.lifetime is None:
            raise RuntimeError("coding session startup failed")
        self.lifetime.bind_external_abort_signal(signal)

    def bind_transition_lease_slot(self, slot: CanonicalSessionLeaseSlot) -> None:
        if not isinstance(slot, CanonicalSessionLeaseSlot):
            raise TypeError("slot must be a CanonicalSessionLeaseSlot")
        if self._transition_leases is not None:
            raise RuntimeError("transition lease slot is already bound")
        self._transition_leases = slot

    def fork_product_session(
        self, entry_id: str | None, *, clone: bool
    ) -> ProductSessionTransitionResult:
        transition = self.wiring.transition
        slot = self._transition_leases
        if transition is None or slot is None:
            raise RuntimeError("product session transition is unavailable")
        return transition.fork_external(
            entry_id, operation="clone" if clone else "fork", leases=slot
        )

    def new_product_session(self) -> ProductSessionTransitionResult:
        transition = self.wiring.transition
        slot = self._transition_leases
        if transition is None or slot is None:
            raise RuntimeError("product session transition is unavailable")
        return transition.new_external(leases=slot)

    def switch_product_session(
        self, session_path: Path
    ) -> ProductSessionTransitionResult:
        transition = self.wiring.transition
        slot = self._transition_leases
        if transition is None or slot is None:
            raise RuntimeError("product session transition is unavailable")
        return transition.switch_external(session_path, leases=slot)

    def drive_external_operation(
        self, content: ProductContent
    ) -> CodingSessionResult | None:
        if self.lifetime is None:
            if self._startup_closed:
                raise RuntimeError("coding session lifetime is closed")
            return self.wiring.startup_failure
        delegation = self.wiring.delegation
        assert delegation is not None
        return self.lifetime.drive_external_operation(
            content, delegation.step_until_idle
        )

    def drive(self) -> CodingSessionResult | None:
        if self.lifetime is None:
            if self._startup_closed:
                raise RuntimeError("coding session lifetime is closed")
            return self.wiring.startup_failure
        delegation = self.wiring.delegation
        assert delegation is not None
        return self.lifetime.drive(delegation.step_until_idle)

    def close(self) -> CodingSessionResult | None:
        if self.lifetime is None:
            self._startup_closed = True
            return self.wiring.startup_failure
        return self.lifetime.close()


@contextmanager
def open_session_lifetime(
    *,
    prepare: Callable[[_ExtensionCandidate], SessionWiring],
    error_stream: TextIO,
) -> Iterator[_PreparedCodingSession]:
    """Compose once inside the existing candidate and controller lifetimes.

    The facade supplies its explicit conversion callback, not a session object.
    Candidate acquisition/disposal stay in the generation owner; this function
    only nests that scope around preparation, driving and controller disposal.
    Frozen wiring records remain values, and the started controller owns state.
    """

    sink = partial(emit_diagnostic, None, error_stream)
    with startup_candidate_scope(sink) as candidate:
        wiring = prepare(candidate)
        delegation = wiring.delegation
        if delegation is None:
            if wiring.startup_failure is None:
                raise RuntimeError("successful session wiring has no loop delegation")
            failed = _PreparedCodingSession(wiring, None)
            try:
                yield failed
            finally:
                failed.close()
            return
        try:
            with delegation.loop_controller.open_lifetime(
                finalize=delegation.finalize,
                fire_session_start=delegation.fire_session_start,
                fire_session_shutdown=delegation.fire_session_shutdown,
                consume_settle_pending=delegation.consume_settle_pending,
                close_extension_session=delegation.close_extension_session,
                clear_extension_chrome=delegation.clear_extension_chrome,
            ) as lifetime:
                yield _PreparedCodingSession(wiring, lifetime)
        except BaseException as error:
            if (
                wiring.control_bridge is not None
                and wiring.control_bridge.wait_ready(0) is None
            ):
                wiring.control_bridge.publish_failure(error)
            raise


@dataclass(frozen=True, slots=True)
class _StartupPhase:
    cwd: Path
    coding_state: CodingSessionState
    session_state_lock: SessionStateLock
    coding_effects: CodingEffectCoordinator
    keybindings: KeybindingsManager
    settings: SettingsManager
    resource_options: RuntimeResourceOptions
    package_roots: PackageResourceRoots
    workspace_resources: WorkspaceResources
    extension_bundle: _ExtensionRuntime
    extension_flag_values: Mapping[str, object]
    extension_in_agent_turn: bool


@dataclass(frozen=True, slots=True)
class _ExtensionPhase:
    terminal_ui: TerminalUi | None
    extension_notify: Callable[[str, str], None]
    extension_error: Callable[[str, str, str], None]
    extension_ui_driver: _LiveExtensionUiDriver | None
    # The driver of extension contexts: the terminal's or the RPC client's.
    ui_driver: ExtensionUiDriver | None
    tool_capabilities: NativeToolCapabilities
    # The MCP servers; ``/reload`` replaces what it holds.
    mcp: McpSession
    startup_projection: ExtensionProjection
    attachment: StartupGenerationAttachment
    generation_ref: SessionGenerationRef
    execution_projections: SessionExecutionProjections
    provider_turn_executor: ProviderTurnExecutor
    startup_commands: ExtensionCommandProjection
    agent_settled_pending: bool


@dataclass(frozen=True, slots=True)
class _ProductPhase:
    prompt_history_store: PromptHistoryStore
    renderer: _ToolLoopRenderer | TuiToolLoopRenderer
    started_at: datetime
    base_system_sections: SystemPromptSections
    ctl: RunControlState
    product_session: CodingProductSessionCoordinator
    append_agent_message: Callable[[AgentTranscriptMessage], None]
    emitter: _extension_hooks._ExtensionLifecycleAgentEventAdapter


@dataclass(frozen=True, slots=True)
class _RuntimePhase:
    emitter: _extension_hooks._ExtensionLifecycleAgentEventAdapter
    usage_publisher: NativeAgentUsagePublisher
    input_queued_input_port: AgentQueuedInputPort | None
    coding_input_queue: CodingInputQueue
    loop_controller: CodingSessionController
    custom_renderer: CustomEntryRenderer
    # Redraws the transcript from the active branch (Pi renderInitialMessages);
    # a no-op without a terminal.
    render_active_branch: Callable[[], None]
    # Shows a compaction outcome (Pi `compaction_end`: a chat redraw).
    show_compaction: Callable[[CodingCompactionOutcome, AgentUserMessage | None], None]


@dataclass(frozen=True, slots=True)
class _ChromePhase:
    repl_input: TerminalUi | NativeReplInput
    footer: _ChromeFooterEffects


@dataclass(frozen=True, slots=True)
class _CollaboratorPhase:
    extension_operations: SessionExtensionOperations
    provider_mutation: ProviderMutationEffects
    collaborators: SessionCollaborators
    provider_request_policy: NativeAgentProviderRequestPolicy
    agent_tool_policy: NativeAgentToolPolicy
    rpc_retry_control: RpcRetryControl | None
    transition: SessionTransitionCoordinator
    terminal_transition_leases: CanonicalSessionLeaseSlot | None


@dataclass(frozen=True, slots=True)
class _CommandPhase:
    command_effects: CodingCommandEffects


class _ProviderMutationBinding:
    """One-shot late binding for callbacks created before mutation effects."""

    __slots__ = ("_value",)

    def __init__(self) -> None:
        self._value: ProviderMutationEffects | None = None

    def bind(self, value: ProviderMutationEffects) -> None:
        if self._value is not None:
            raise RuntimeError("provider mutation effects are already bound")
        self._value = value

    def _bound(self) -> ProviderMutationEffects:
        if self._value is None:
            raise RuntimeError("provider mutation effects are not bound")
        return self._value

    def set_active_tools(self, generation_id: int, names: Sequence[str]) -> bool:
        return self._bound().extension_set_active_tools(generation_id, names)

    def append_durable_compaction(self, action: CodingProductSessionCompaction) -> None:
        self._bound().append_durable_compaction(action)

    def record_session_start(self) -> None:
        # Messages persist only once the session runs, after binding; an
        # unbound call has no model to record yet.
        if self._value is not None:
            self._value.record_session_start()


@dataclass(frozen=True, slots=True, kw_only=True)
class _ExtensionCustomEntryRunState:
    ctl: RunControlState

    @property
    def session_tree(self) -> NativeSessionTree:
        return self.ctl.session_tree

    @property
    def extension_message_outbox(self) -> list[QueuedUserMessage]:
        return self.ctl.extension_generation.runtime.outbox

    @property
    def extension_custom_message_outbox(self) -> list[QueuedCustomMessage]:
        return self.ctl.extension_generation.runtime.custom_outbox

    @property
    def extension_in_agent_turn(self) -> bool:
        return self.ctl.extension_in_agent_turn


def _fail_startup(
    coding_state: CodingSessionState, error_type: str, message: str
) -> CodingSessionResult:
    return CodingSessionResult(
        status=HarnessStatus.FAILED,
        exit_code=2,
        started_at=(now := datetime.now(UTC)),
        ended_at=now,
        provider_name=coding_state.provider_name,
        model_id=coding_state.model_id,
        error_type=error_type,
        error_message=message,
    )


def _abort_startup_attachment_nonraising(
    attachment: StartupGenerationAttachment,
) -> BaseException | None:
    try:
        attachment.abort()
    except BaseException as error:  # noqa: BLE001 - preserve startup primary
        return error
    return None


def _prepare_startup(
    inputs: SessionWiringInput,
) -> _StartupPhase | CodingSessionResult:
    cwd = inputs.cwd
    error_stream = inputs.error_stream
    candidate = inputs.candidate

    coding_state = inputs.coding_state
    seed_provider = coding_state.provider
    initial_provider_name = inputs.provider_name or seed_provider.name
    initial_model_id = inputs.model_id or seed_provider.model_id
    coding_state.begin_run(
        provider_name=initial_provider_name,
        model_id=initial_model_id,
        usage_accumulator=AgentUsageAccumulator(
            pricing_for(inputs.provider_state, initial_provider_name, initial_model_id)
        ),
    )

    # The session's single synchronization boundary, created before the
    # first owner of guarded state so every one of them shares this exact
    # object. Two locks would not serialize a reload against a worker's
    # mutation; see
    # `docs/specs/2026-07-25-transactional-extension-reload-rebuild.md`.
    # A caller-supplied manager keeps its identity but adopts this lock:
    # leaving it on a private one would give the run two boundaries, which
    # serialize nothing against each other.
    session_state_lock = SessionStateLock(threading.RLock())
    coding_effects = CodingEffectCoordinator()
    keybindings = inputs.keybindings_manager or KeybindingsManager.create(
        state_lock=session_state_lock
    )
    keybindings.bind_state_lock(session_state_lock)
    settings = inputs.settings_manager or SettingsManager.for_workspace(cwd)
    settings.bind_state_lock(session_state_lock)
    # The coding state is built in `__post_init__`, before a session
    # exists, so it starts on a private lock and adopts the shared one
    # here. An extension handler reaching `set_model` from a worker thread
    # rebinds its provider and clears its history; that must serialize
    # against the session thread's own reads and writes.
    coding_state.bind_state_lock(session_state_lock)
    if isinstance(inputs.provider_state, NativeReplProviderState):
        inputs.provider_state.bind_state_lock(session_state_lock)
    resource_options = inputs.resource_options
    # Compose installed package resources: resolve local paths and managed
    # git caches, then install the package theme registry so package
    # skills/prompts/extensions/themes flow through discovery at lowest
    # precedence with the Pi-shaped enablement filters applied.
    package_roots = compose_package_runtime(
        settings,
        cwd,
        include_package_themes=not resource_options.no_themes,
        explicit_theme_paths=resource_options.theme_paths,
    )
    # Apply the settings resource enable/disable directives (Pi pi config):
    # disabled skills/prompts are dropped from what is registered.
    workspace_resources = WorkspaceResources.discover(
        cwd,
        package_roots=package_roots,
        explicit_skill_paths=resource_options.skill_paths,
        explicit_prompt_template_paths=resource_options.prompt_template_paths,
        include_skills_defaults=not resource_options.no_skills,
        include_prompt_template_defaults=not resource_options.no_prompt_templates,
        include_workspace_defaults=settings.project_trusted,
    ).with_enablement(
        skills_patterns=settings.get_skills_patterns(),
        prompts_patterns=settings.get_prompts_patterns(),
        enable_skill_commands=settings.get_enable_skill_commands(),
    )
    # Activate extensions fail-closed; built-in tool names stay reserved
    # so an extension cannot shadow them.
    extension_bundle = _activate_workspace_extensions(
        cwd,
        workspace_resources,
        tuple(inputs.tool_registry.keys()),
        package_roots=()
        if resource_options.no_extensions
        else package_roots.extensions,
        extension_patterns=settings.get_extensions_patterns(),
        explicit_extension_paths=resource_options.extension_paths,
        include_default_extensions=not resource_options.no_extensions,
        include_workspace_defaults=settings.project_trusted,
        activation_batch=inputs.initial_extension_batch,
        diagnostic=lambda message: emit_diagnostic(None, error_stream, message),
    )
    candidate.adopt(
        extension_bundle,
        partial(emit_diagnostic, None, error_stream),
    )
    extension_flag_values, extension_flag_error = parse_extension_flag_tokens(
        extension_bundle.flags,
        tuple(resource_options.extension_flag_tokens),
    )
    if extension_flag_error is not None:
        print(f"pipy: {extension_flag_error}", file=error_stream)
        return _fail_startup(coding_state, "ExtensionFlagError", extension_flag_error)
    extension_in_agent_turn = False
    return _StartupPhase(
        cwd=cwd,
        coding_state=coding_state,
        session_state_lock=session_state_lock,
        coding_effects=coding_effects,
        keybindings=keybindings,
        settings=settings,
        resource_options=resource_options,
        package_roots=package_roots,
        workspace_resources=workspace_resources,
        extension_bundle=extension_bundle,
        extension_flag_values=extension_flag_values,
        extension_in_agent_turn=extension_in_agent_turn,
    )


def _builtin_extension_enabled(
    resource_options: RuntimeResourceOptions, settings: SettingsManager, name: str
) -> bool:
    return resource_options.builtin_extension_enabled(
        name, configured=settings.builtin_extension_enabled(name)
    )


def _compose_extension_phase(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    provider_binding: _ProviderMutationBinding,
) -> _ExtensionPhase | CodingSessionResult:
    cwd = startup.cwd
    coding_state = startup.coding_state
    session_state_lock = startup.session_state_lock
    keybindings = startup.keybindings
    settings = startup.settings
    workspace_resources = startup.workspace_resources
    extension_bundle = startup.extension_bundle
    error_stream = inputs.error_stream
    terminal_ui = inputs.build_terminal_ui(
        input_stream=inputs.input_stream,
        error_stream=error_stream,
        workspace=cwd,
        keybindings_manager=keybindings,
        include_workspace_defaults=settings.project_trusted,
    )
    if terminal_ui is not None:
        # Pi renders once the startup components are in place; an earlier
        # paint would leave an editor frame above the header.
        terminal_ui.components.screen.defer_paints()

    def _local_notify(_kind: str, message: str) -> None:
        safe_message = "\n".join(
            sanitize_label_text(line) for line in str(message).splitlines()
        )
        emit_diagnostic(
            terminal_ui.components.transcript if terminal_ui is not None else None,
            error_stream,
            safe_message,
        )

    transport_ui = automation_ui(inputs.automation_observer)
    reports = ExtensionReports(
        transport_ui=transport_ui,
        local_notify=_local_notify,
        error_stream=error_stream,
        prompt_mode=_prompt_mode(inputs),
    )
    _extension_notify = reports.notify

    extension_ui_driver = (
        _LiveExtensionUiDriver(
            terminal_ui.components.chrome,
            terminal_ui.components.modals,
            terminal_ui.components.transcript,
            terminal_ui.components.autocomplete,
            terminal_ui.components.custom_editor,
            terminal_ui.components.input_editor,
        )
        if terminal_ui is not None
        else None
    )
    # What an extension's `ctx.ui` has: the terminal, an RPC client (Pi's
    # RPC mode has a UI too), or nothing.
    ui_driver: ExtensionUiDriver | None = extension_ui_driver
    if ui_driver is None and transport_ui is not None:
        ui_driver = transport_ui.extension_driver()
    builtins = startup.resource_options.builtins
    tool_capabilities = NativeToolCapabilities(
        with_image_auto_resize(inputs.tool_registry, settings.get_image_auto_resize),
        {},
        workspace_root=cwd,
        filter_options=inputs.tool_filter_options,
        cancel_join_timeout_seconds=CANCEL_JOIN_TIMEOUT_SECONDS,
        state_lock=session_state_lock,
        default_tools=settings.get_default_tools,
        # pipy's own tool warnings stay local diagnostics in every mode.
        diagnostic=partial(_local_notify, "warning"),
        codemode_loadout=partial(codemode_loadout, settings, builtins),
        optional_builtins=None if builtins is None else builtins.tool_names,
        # The ``pipy`` command loads ``codemode`` and ``tool_search`` as
        # built-in extensions; an embedded session has what it was given.
        builtin_extension_enabled=None
        if builtins is not None
        else partial(_builtin_extension_enabled, startup.resource_options, settings),
    )

    # Where an embedded session's provider tokens find extension providers.
    mcp_extensions = FollowedExtensions()
    mcp = McpSession(
        partial(
            load_mcp_servers,
            cwd,
            settings,
            startup.resource_options,
            tool_capabilities,
            inputs.provider_state,
            mcp_extensions,
        ),
        tools=tool_capabilities,
        notify=_extension_notify,
        report_error=reports.error,
        extensions=extension_bundle,
    )

    def _prepare_before_publish(
        generation_ref: SessionGenerationRef, projection: ExtensionProjection
    ) -> None:
        _prepare_startup_extension_consumers(
            terminal_ui=terminal_ui,
            settings=settings,
            workspace_resources=workspace_resources,
            startup_commands=projection.commands,
            session_commands=mcp.commands,
            keybindings=keybindings,
            error_stream=error_stream,
        )
        if terminal_ui is not None:
            terminal_ui.components.autocomplete.set_argument_completer(
                slash_argument_completer(inputs.provider_state, settings)
            )
        apply_startup_provider_projection(
            generation_ref=generation_ref,
            provider_state=inputs.provider_state,
            coding_state=coding_state,
            error_stream=error_stream,
        )

    attached = attach_generation(
        ExtensionAttachInput(
            candidate=inputs.candidate,
            runtime=extension_bundle,
            flag_values=startup.extension_flag_values,
            state_lock=session_state_lock,
            has_ui=ui_driver is not None,
            notify_sink=_extension_notify,
            set_active_tools=lambda generation_id, names: (
                provider_binding.set_active_tools(generation_id, names)
            ),
            project_trusted=settings.project_trusted,
            tool_capabilities=tool_capabilities,
            chrome_sink=(
                extension_ui_driver.startup_chrome_sink()
                if extension_ui_driver is not None
                else None
            ),
        ),
        startup_ports=StartupAttachPorts(before_publish=_prepare_before_publish),
    )
    if isinstance(attached, AttachGenerationRefusal):
        print(f"pipy: {attached.reason}", file=error_stream)
        return _fail_startup(coding_state, "ExtensionActivationError", attached.reason)
    assert isinstance(attached, StartupGenerationAttachment)
    startup_projection = attached.projection
    generation_ref = attached.generation_ref
    mcp.follow_extensions(lambda: generation_ref.current.runtime)
    mcp_extensions.follow(lambda: generation_ref.current.runtime)
    startup_commands = startup_projection.commands
    try:
        execution_projections = SessionExecutionProjections(
            generation_ref=generation_ref,
            tool_capabilities=tool_capabilities,
            ui_driver=ui_driver,
        )
        provider_turn_executor = ProviderTurnExecutor(
            cancel_join_timeout_seconds=CANCEL_JOIN_TIMEOUT_SECONDS,
        )
        _notify_unknown_startup_tool_filters(tool_capabilities, error_stream)
    except BaseException as error:  # noqa: BLE001 - preserve startup primary
        raise_first((error, _abort_startup_attachment_nonraising(attached)))
        raise AssertionError("startup failure did not propagate")
    return _ExtensionPhase(
        terminal_ui=terminal_ui,
        extension_notify=_extension_notify,
        extension_error=reports.error,
        extension_ui_driver=extension_ui_driver,
        ui_driver=ui_driver,
        tool_capabilities=tool_capabilities,
        mcp=mcp,
        startup_projection=startup_projection,
        attachment=attached,
        generation_ref=generation_ref,
        execution_projections=execution_projections,
        provider_turn_executor=provider_turn_executor,
        startup_commands=startup_commands,
        agent_settled_pending=False,
    )


def _mcp_waits(
    extension: _ExtensionPhase,
    abort_event: threading.Event | _AbortCallbackSignal | None,
) -> McpSessionWaits:
    """The session's waits for MCP servers that are still connecting.

    The first prompt's wait is interruptible the way the session is: Escape
    in a terminal, the abort signal in a headless run.
    """

    mcp = extension.mcp
    return McpSessionWaits(
        lambda: mcp.servers.readiness,
        notify=extension.extension_notify,
        prompt_waiter=_interrupt_waiter(extension, abort_event),
    )


def _interrupt_waiter(
    extension: _ExtensionPhase,
    abort_event: threading.Event | _AbortCallbackSignal | None,
) -> ToolInterruptWaiter | None:
    """What ends a wait outside a run the way the session is interrupted:
    Escape in a terminal, the abort signal in a headless run."""

    if extension.terminal_ui is not None:
        return partial(wait_for_escape, extension.terminal_ui)
    if abort_event is not None:
        return partial(wait_for_external_tool_interrupt, abort_event)
    return None


def _mcp_command(
    extension: _ExtensionPhase,
    settings: SettingsManager,
    abort_event: threading.Event | _AbortCallbackSignal | None,
    argument_completer: ArgumentCompleter,
    clipboard_copy: Callable[..., ClipboardResult],
    transport_ui: AutomationUi | None,
) -> McpSessionCommand:
    """The session's ``/mcp`` command, which exists while MCP is on.

    It is built for the servers as they are when it is used, so it follows
    a ``/reload``. In a terminal its argument completions join those of the
    other commands and ``/mcp`` opens the manager view. With the UI of an
    RPC client it asks that client to choose a server and for the pasted
    redirect URL of a sign-in.
    """

    waiter = _interrupt_waiter(extension, abort_event)
    driver = extension.extension_ui_driver
    mcp = extension.mcp
    terminal_ui = extension.terminal_ui
    view = terminal_manager_view(terminal_ui, clipboard_copy)

    def current() -> McpCommand | None:
        servers = mcp.servers
        if not servers.enabled:
            return None
        return McpCommand(
            servers.manager,
            config_home=settings.global_path.parent,
            notify=extension.extension_notify,
            select=_mcp_select(driver, transport_ui),
            ensure_discovery=servers.discovery.ensure_active,
            run_step=run_step_inline if waiter is None else interruptible_steps(waiter),
            # Signing in needs somebody at a terminal or at an RPC client.
            open_url=servers.open_url
            or (
                open_browser
                if terminal_ui is not None or transport_ui is not None
                else None
            ),
            show_manager=view,
            actions=servers.actions,
            ask_input=None if transport_ui is None else transport_ui.input,
        )

    command = McpSessionCommand(current)
    if extension.terminal_ui is not None:
        extension.terminal_ui.components.autocomplete.set_argument_completer(
            command.completer(argument_completer)
        )
    return command


def _mcp_select(
    driver: _LiveExtensionUiDriver | None, transport_ui: AutomationUi | None
) -> Callable[[str, Sequence[str]], str | None]:
    """Who chooses a server for ``/mcp``: the terminal, an RPC client, nobody."""

    if driver is not None:
        return driver.select
    if transport_ui is not None:
        return transport_ui.select
    return _select_nothing


def _select_nothing(title: str, options: Sequence[str]) -> str | None:
    """Without a terminal nothing can be asked (Pi's headless ``select``)."""

    return None


def _start_session(fire_session_start: Callable[[], None], mcp: McpSession) -> None:
    """``session_start``, then the MCP servers start connecting in the background."""

    fire_session_start()
    mcp.start()


def _close_session(
    close_extension_session: Callable[[], None], mcp: McpSession
) -> None:
    """The cleanup every exit of a started session runs.

    Every MCP connection is closed before it returns, also when a lifecycle
    hook ended the shutdown early.
    """

    try:
        mcp.close()
    finally:
        close_extension_session()


def _drain_session_outboxes(
    drain_extension_outboxes: Callable[[], None], mcp: McpSession
) -> None:
    """Runs on the session thread wherever the next step is selected."""

    drain_extension_outboxes()
    mcp.deliver_notices()


def _prepare_startup_extension_consumers(
    *,
    terminal_ui: TerminalUi | None,
    settings: SettingsManager,
    workspace_resources: WorkspaceResources,
    startup_commands: ExtensionCommandProjection,
    session_commands: Mapping[str, str],
    keybindings: KeybindingsManager,
    error_stream: TextIO,
) -> None:
    if terminal_ui is None:
        return
    terminal_ui.components.autocomplete.set_max_visible(
        settings.get_autocomplete_max_visible()
    )
    apply_image_settings(terminal_ui, settings)
    terminal_ui.components.autocomplete.replace_command_surface(
        published_command_surface(
            workspace_resources, startup_commands, session_commands
        )
    )
    if not keybindings.has_user_binding("app.editor.external"):
        return
    editor_keys = {
        normalized
        for key in keybindings.keys_for("app.editor.external")
        if (normalized := normalize_shortcut_key(key))
    }
    for key in sorted(editor_keys.intersection(startup_commands.shortcuts)):
        print(
            "pipy: extension shortcut "
            f"{key!r} is shadowed by app.editor.external; rebind the "
            "editor action or extension shortcut.",
            file=error_stream,
        )


class _DiscardedDisplay(io.TextIOBase):
    """A text sink for display writes the headless modes do not show."""

    def write(self, text: str) -> int:
        return len(text)

    def isatty(self) -> bool:
        return False


def _display_stream(inputs: SessionWiringInput) -> TextIO:
    """Where display-only output goes: stderr, or nowhere when headless.

    ``--print``, ``--mode json`` and ``--mode rpc`` all set an automation
    observer; diagnostics keep ``inputs.error_stream``.
    """

    if inputs.automation_observer is not None:
        return cast(TextIO, _DiscardedDisplay())
    return inputs.error_stream


def _interrupt_key_text(keybindings: KeybindingsManager) -> str:
    """Pi ``keyText("app.interrupt")``: the bound keys joined with ``/``."""

    return "/".join(keybindings.keys_for("app.interrupt")) or "escape"


def _notify_unknown_startup_tool_filters(
    tool_capabilities: NativeToolCapabilities, error_stream: TextIO
) -> None:
    """Name the unknown tool names the selection ignores; startup goes on."""

    notice = tool_capabilities.unknown_filter_notice()
    if notice is not None:
        emit_diagnostic(None, error_stream, notice)


def _compose_emitter(
    inputs: SessionWiringInput,
    *,
    renderer: _ToolLoopRenderer | TuiToolLoopRenderer,
    append_agent_message: Callable[[AgentTranscriptMessage], None],
    generation_ref: SessionGenerationRef,
    cwd: Path,
    terminal_ui: TerminalUi | None,
    extension_notify: Callable[[str, str], None],
    ui_driver: ExtensionUiDriver | None,
    project_trusted: bool,
) -> _extension_hooks._ExtensionLifecycleAgentEventAdapter:
    product_action_sink = NativeProductSessionActionSink(append_agent_message)
    immediate_sinks: list[AgentEventSink] = [RenderingAgentEventAdapter(renderer)]
    if inputs.automation_observer is not None:
        immediate_sinks.append(AutomationAgentEventAdapter(inputs.automation_observer))
    immediate_sinks.extend(
        (
            ProductSessionEventProjection(product_action_sink),
            WorkflowArchiveAgentEventAdapter(),
        )
    )
    if inputs.agent_event_sink is not None:
        immediate_sinks.append(inputs.agent_event_sink)
    immediate_sink = SynchronousAgentEventComposite(tuple(immediate_sinks))
    return _extension_hooks._ExtensionLifecycleAgentEventAdapter(
        immediate_sink,
        generation_snapshot=generation_ref.snapshot,
        cwd=str(cwd),
        has_ui=ui_driver is not None,
        notify_sink=extension_notify,
        ui_driver=ui_driver,
        project_trusted=project_trusted,
    )


def _compose_product_session(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    extension: _ExtensionPhase,
    provider_binding: _ProviderMutationBinding,
) -> _ProductPhase:
    cwd = startup.cwd
    coding_state = startup.coding_state
    coding_effects = startup.coding_effects
    settings = startup.settings
    package_roots = startup.package_roots
    workspace_resources = startup.workspace_resources
    terminal_ui = extension.terminal_ui
    generation_ref = extension.generation_ref
    extension_notify = extension.extension_notify
    agent_settled_pending = extension.agent_settled_pending
    extension_in_agent_turn = startup.extension_in_agent_turn
    output_stream = inputs.output_stream
    system_prompt = inputs.system_prompt
    if terminal_ui is not None:
        components = terminal_ui.components
        components.transcript.set_thinking_hidden(settings.get_hide_thinking_block())
    # Local-only persistent prompt-history store (independent of the
    # metadata-first session archive). Built once per session; the
    # ``/settings`` dialog toggles/clears it. When enabled, a fresh TUI
    # session seeds its in-memory recall buffer from the saved prompts.
    prompt_history_store = inputs.prompt_history_store or PromptHistoryStore()
    # Settings is the source of truth for the prompt-history toggle: when it
    # sets promptHistory.enabled, surface that into the store (which remains
    # the on-disk recall cache) so a fresh session honors the setting.
    if settings.get_prompt_history_enabled() and not prompt_history_store.enabled:
        prompt_history_store.set_enabled(True)
    if terminal_ui is not None and prompt_history_store.enabled:
        terminal_ui.components.input_editor.load_history(prompt_history_store.entries())
    renderer: _ToolLoopRenderer | TuiToolLoopRenderer
    if terminal_ui is not None:
        components = terminal_ui.components
        renderer = TuiToolLoopRenderer(
            transcript=components.transcript,
            chrome=components.chrome.record,
            render_inputs=components.screen.render_inputs,
            cwd=startup.cwd,
            interrupt_key_text=partial(_interrupt_key_text, startup.keybindings),
        )
    else:
        renderer = _ToolLoopRenderer(
            output_stream=output_stream,
            error_stream=_display_stream(inputs),
            cwd=startup.cwd,
        )
    # `session_start` fires once the session is set up (reason "startup");
    # `session_shutdown` fires when the run ends.
    started_at = datetime.now(UTC)
    # Native product session tree: the durable source of truth. When not
    # injected we run on an ephemeral in-memory tree (no file). The live
    # Coding state mirrors the tree's active branch as immutable snapshots
    # while retaining exact canonical message identities. Every append is
    # applied to live state before the existing synchronous tree write so
    # /tree navigation, resume, fork, clone, and durable compaction observe
    # the established ordering.
    session_tree = inputs.native_session or NativeSessionTree.create(cwd, persist=False)
    # Single mutable holder for this run's shared control state. It is
    # constructed as soon as ``session_tree`` is available (the first
    # setup-time closure call — ``product_session.rebuild_active_history()``
    # below — reads ``ctl.session_tree``) and seeded from the setup locals.
    # ``pending_prefill``/``tree_filter_mode`` carry their former literal
    # initializers here; ``line`` uses the dataclass default. The
    # composition-root closures reassign ``ctl.<attr>`` where they previously
    # rebound the run-scope ``nonlocal`` names.
    ctl = RunControlState(
        coding_effects=coding_effects,
        _session_tree=session_tree,
        tree_filter_mode="default",
        pending_prefill=None,
        package_roots=package_roots,
        workspace_resources=workspace_resources,
        generation_ref=generation_ref,
        agent_settled_pending=agent_settled_pending,
        extension_in_agent_turn=extension_in_agent_turn,
    )

    def _load_product_session_history() -> CodingProductSessionContext:
        with ctl.session_tree_section() as tree:
            context = tree.build_coding_context()
        return CodingProductSessionContext(
            messages=context.messages,
            prior_summary=(
                ProductContent(context.prior_summary)
                if context.prior_summary is not None
                else None
            ),
            entry_ids=context.entry_ids,
        )

    def _persist_agent_message(message: AgentTranscriptMessage) -> None:
        # Pi writes a new session's model_change and thinking_level_change
        # with its first message (core/sdk.ts:431-437).
        provider_binding.record_session_start()
        ctl.session_tree.append_message(message)

    def _persist_compaction(action: CodingProductSessionCompaction) -> None:
        # `provider_mutation` is assigned later in this run scope; this
        # callback only fires at runtime through `product_session.persist_compaction`
        # after the handler releases the session mutex, by which point the handler
        # is bound, so the late name reference is safe.
        provider_binding.append_durable_compaction(action)

    product_session = CodingProductSessionCoordinator(
        state=coding_state,
        port=CodingProductSessionCallbacks(
            load_active_history_callback=_load_product_session_history,
            append_message_callback=_persist_agent_message,
            apply_compaction_callback=_persist_compaction,
        ),
    )
    product_session.rebuild_active_history()

    # Native session-tree command state. ``ctl.pending_prefill`` carries text
    # from a ``/tree`` user-message selection back into the next prompt
    # (rehydrated editor in the live TUI). ``ctl.tree_filter_mode`` is the
    # active ``/tree`` filter; both are seeded in the ``ctl`` constructor.

    def append_agent_message(message: AgentTranscriptMessage) -> None:
        # Keep guarded live acceptance and its selected-tree append in one
        # mutation order. The coordinator releases the inner state mutex before
        # invoking persistence; no callback or filesystem I/O holds that mutex.
        with coding_effects.lock:
            product_session.append_message(message)

    # Preserve the fixed renderer -> automation -> product -> archive -> caller
    # order before wrapping the completed product sink with extension lifecycle.
    emitter = _compose_emitter(
        inputs,
        renderer=renderer,
        append_agent_message=append_agent_message,
        generation_ref=generation_ref,
        cwd=cwd,
        terminal_ui=terminal_ui,
        extension_notify=extension_notify,
        ui_driver=extension.ui_driver,
        project_trusted=settings.project_trusted,
    )
    return _ProductPhase(
        prompt_history_store=prompt_history_store,
        renderer=renderer,
        started_at=started_at,
        base_system_sections=(
            ()
            if isinstance(inputs.system_prompt_sections, SystemPromptTemplate)
            else sections_for_prompt(system_prompt, inputs.system_prompt_sections)
        ),
        ctl=ctl,
        product_session=product_session,
        append_agent_message=append_agent_message,
        emitter=emitter,
    )


def _compose_runtime_adapters(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    extension: _ExtensionPhase,
    product: _ProductPhase,
) -> _RuntimePhase:
    coding_state = startup.coding_state
    coding_effects = startup.coding_effects
    terminal_ui = extension.terminal_ui
    attachment = extension.attachment
    ctl = product.ctl
    emitter = product.emitter
    input_stream = inputs.input_stream
    error_stream = inputs.error_stream

    def absorb_session_usage(
        sample: AgentProviderUsageSample, counts_for_context: bool
    ) -> None:
        coding_state.absorb_usage(sample, counts_for_context=counts_for_context)

    usage_publisher = NativeAgentUsagePublisher(absorb_session_usage, emitter)

    bridge = _control_bridge(inputs)
    if bridge is not None:
        input_queued_input_port: AgentQueuedInputPort | None = bridge
    else:
        input_queued_input_source = (
            input_stream.take_next
            if isinstance(input_stream, AgentQueuedInputPort)
            else None
        )
        input_queued_input_port = (
            NativeAgentQueuedInputPort(input_queued_input_source)
            if input_queued_input_source is not None
            else None
        )

    def take_terminal_queued_input() -> AgentQueuedInput | None:
        if terminal_ui is not None:
            pending_messages = terminal_ui.components.pending_messages
            drained_content = pending_messages.take_next_drain()
            if drained_content is not None:
                raw_kind = pending_messages.take_last_drain_kind()
                if raw_kind not in {
                    AgentQueuedInputKind.STEERING.value,
                    AgentQueuedInputKind.FOLLOW_UP.value,
                }:
                    raise ValueError(
                        "terminal queued input must have a closed delivery kind"
                    )
                return AgentQueuedInput(
                    ProductContent(drained_content),
                    AgentQueuedInputKind(raw_kind),
                )
        return None

    terminal_queued_input_port = NativeAgentQueuedInputPort(take_terminal_queued_input)

    def take_pending_local_command() -> ProductContent | None:
        if terminal_ui is None:
            return None
        command = terminal_ui.components.input_editor.take_pending_command()
        return None if command is None else ProductContent(command)

    coding_input_queue = CodingInputQueue(
        external_inputs=tuple(
            port
            for port in (input_queued_input_port, terminal_queued_input_port)
            if port is not None
        ),
        mutation_lock=coding_effects.lock,
        pending_local_command_source=take_pending_local_command,
        seeds=(
            ProductContent(message) for message in inputs.initial_messages if message
        ),
    )
    loop_controller = CodingSessionController(
        input_queue=coding_input_queue,
        coding_state=coding_state,
        emitter=emitter,
    )
    bridge = _control_bridge(inputs)
    if bridge is not None:
        loop_controller.bind_native_control_bridge(bridge)

    # Custom-entry / custom-message rendering and the extension outbox drain
    # live in the component-owned `CustomEntryRenderer` handler (symmetric
    # with `_ReplLoopStep`/`_BuiltinCommandInterpreter`). Rendering uses one
    # published projection snapshot; the narrow adapter retains live outboxes
    # only for R4a's legacy/harness direct-drain fallback, while the session
    # tree and `extension_in_agent_turn` remain live run control. Its
    # bound methods are passed wherever the deleted closures were consumed.
    custom_renderer = CustomEntryRenderer(
        ctl=_ExtensionCustomEntryRunState(ctl=ctl),
        terminal=(
            CustomEntryTerminalTarget(
                transcript=terminal_ui.components.transcript,
                render_inputs=terminal_ui.components.screen.render_inputs,
            )
            if terminal_ui
            else None
        ),
        coding_input_queue=coding_input_queue,
        coding_effects=coding_effects,
        error_stream=error_stream,
        generation_snapshot=ctl.generation_ref.snapshot,
    )
    attachment.deliver_staged(
        partial(
            _extension_hooks.deliver_staged_custom,
            custom_renderer.extension_send_message,
        )
    )
    history = _history_renderer(terminal_ui, product.renderer, ctl, custom_renderer)
    return _RuntimePhase(
        emitter=emitter,
        usage_publisher=usage_publisher,
        input_queued_input_port=cast(
            NativeAgentQueuedInputPort | None, input_queued_input_port
        ),
        coding_input_queue=coding_input_queue,
        loop_controller=loop_controller,
        custom_renderer=custom_renderer,
        render_active_branch=(
            history.render_active_branch if history is not None else _no_history_render
        ),
        show_compaction=partial(
            _show_compaction,
            history,
            terminal_ui,
            error_stream,
            headless=inputs.automation_observer is not None,
        ),
    )


def _history_renderer(
    terminal_ui: TerminalUi | None,
    renderer: _ToolLoopRenderer | TuiToolLoopRenderer,
    ctl: RunControlState,
    custom_renderer: CustomEntryRenderer,
) -> SessionHistoryRenderer | None:
    """The transcript's session-history renderer, or ``None`` without one."""

    if terminal_ui is None or not isinstance(renderer, TuiToolLoopRenderer):
        return None
    return SessionHistoryRenderer(
        session_tree=lambda: ctl.session_tree,
        transcript=terminal_ui.components.transcript,
        paint_lock=terminal_ui.components.screen.paint_lock,
        render_inputs=terminal_ui.components.screen.render_inputs,
        tool_renderer=renderer,
        custom_renderer=custom_renderer,
    )


def _no_history_render() -> None:
    """Headless sessions have no transcript to redraw."""


def _show_compaction(
    history: SessionHistoryRenderer | None,
    terminal_ui: TerminalUi | None,
    error_stream: TextIO,
    outcome: CodingCompactionOutcome,
    pending_user: AgentUserMessage | None,
    *,
    headless: bool,
) -> None:
    """Show a compaction outcome like Pi's ``compaction_end`` handler.

    A completed compaction redraws the chat with the ``[compaction]`` row
    last. Incomplete recovery also draws its fixed information-loss notice;
    ``pending_user`` is the prompt an automatic
    compaction runs for. The headless modes write nothing for it (Pi's print
    mode is silent, JSON/RPC carry the events). Failures, cancellations and
    the plain REPL keep the notice.
    """

    completed = outcome.result is not None and not outcome.persistence_failed
    redrawn = (
        completed
        and history is not None
        and history.render_after_compaction(pending_user)
    )
    reduced = outcome.result is not None and outcome.result.used_recovery_excerpts
    if redrawn and not reduced:
        return
    if completed and headless:
        return
    emit_diagnostic(
        terminal_ui.components.transcript if terminal_ui is not None else None,
        error_stream,
        RECOVERY_WARNING if redrawn else outcome.notice,
    )


def _start_chrome(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    extension: _ExtensionPhase,
    product: _ProductPhase,
    runtime: _RuntimePhase,
) -> _ChromePhase:
    cwd = startup.cwd
    coding_state = startup.coding_state
    settings = startup.settings
    workspace_resources = startup.workspace_resources
    terminal_ui = extension.terminal_ui
    startup_commands = extension.startup_commands
    input_stream = inputs.input_stream
    # Startup chrome, the prompt echo and the footer are display; the
    # headless modes write none of it (Pi's print/json/rpc modes).
    error_stream = _display_stream(inputs)
    repl_input = (
        terminal_ui
        if terminal_ui is not None
        else inputs.build_repl_input(
            input_stream=input_stream,
            error_stream=error_stream,
            workspace=cwd,
            command_names=tool_loop_command_names(
                workspace_resources,
                startup_commands.menu_names,
                extension.mcp.commands,
            ),
            command_descriptions=tool_loop_command_descriptions(
                workspace_resources,
                dict(startup_commands.descriptions),
                extension.mcp.commands,
            ),
        )
    )
    # Terminal chrome owns footer composition and receives the live provider
    # state so runtime thinking-level changes remain visible.
    footer = _ChromeFooterEffects(
        cwd=cwd,
        coding_state=coding_state,
        provider_state=inputs.provider_state,
        error_stream=error_stream,
        footer=(
            terminal_ui.components.chrome.footer if terminal_ui is not None else None
        ),
        repl_runtime=repl_input,
        session_tree_section=product.ctl.session_tree_section,
    )
    if terminal_ui is None:
        print_startup_chrome(
            error_stream,
            cwd=cwd,
            quiet=False if inputs.verbose_startup else settings.get_quiet_startup(),
            include_workspace_defaults=settings.project_trusted,
        )
        if inputs.resume_context is not None:
            print(
                "pipy: "
                + compose_resume_status_line(
                    inputs.resume_context,
                    branch_label=inputs.resume_branch_label,
                ),
                file=error_stream,
            )
    else:
        terminal_ui.components.chrome.footer.set_builtin_text(
            footer.coding_footer_text()
        )
        terminal_ui.components.screen.set_border_level_source(footer.border_level)
        terminal_ui.start(
            quiet=False if inputs.verbose_startup else settings.get_quiet_startup()
        )
        # The opened session's active branch (Pi renderInitialMessages): user,
        # assistant, tool, summary and extension rows, after the startup chrome.
        runtime.render_active_branch()
        if not settings.project_trusted and has_trust_requiring_project_resources(cwd):
            # Pi `renderProjectTrustWarningIfNeeded`, after the session rows.
            terminal_ui.components.transcript.add_notice(
                "This project is not trusted. Project .pipy resources and "
                "packages are ignored. Use /trust to save a trust decision, "
                "then restart pipy."
            )
        if inputs.resume_context is not None:
            # Safe resumed-state notice committed to scrollback at startup:
            # prior session id, provider, model, turn count, finalized time
            # (and branch label) only — never prompts, output, or summary.
            terminal_ui.components.transcript.add_notice(
                compose_resume_status_line(
                    inputs.resume_context,
                    branch_label=inputs.resume_branch_label,
                )
            )

    # Startup changelog: on a fresh session, show the entries new since the
    # stored lastChangelogVersion (or a condensed line under collapseChangelog)
    # and record the current version. First run / resumed sessions show
    # nothing. Runs no provider turn.
    changelog_lines, store_version = changelog_startup(
        read_changelog_entries(),
        last_version=settings.get_last_changelog_version(),
        current_version=pipy_version(),
        collapse=settings.get_collapse_changelog(),
        is_fresh=inputs.resume_context is None,
    )
    for line in changelog_lines:
        if terminal_ui is not None:
            terminal_ui.components.transcript.add_notice(line)
        else:
            print(line, file=error_stream)
    if store_version is not None:
        try:
            settings.set_last_changelog_version(store_version)
        except RuntimeError:
            pass
    return _ChromePhase(repl_input=repl_input, footer=footer)


def _compose_collaborators(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    extension: _ExtensionPhase,
    product: _ProductPhase,
    runtime: _RuntimePhase,
    chrome: _ChromePhase,
    provider_binding: _ProviderMutationBinding,
) -> _CollaboratorPhase:
    cwd = startup.cwd
    coding_state = startup.coding_state
    coding_effects = startup.coding_effects
    settings = startup.settings
    terminal_ui = extension.terminal_ui
    extension_ui_driver = extension.extension_ui_driver
    tool_capabilities = extension.tool_capabilities
    execution_projections = extension.execution_projections
    _extension_notify = extension.extension_notify
    ctl = product.ctl
    product_session = product.product_session
    coding_input_queue = runtime.coding_input_queue
    custom_renderer = runtime.custom_renderer
    footer = chrome.footer
    input_stream = inputs.input_stream
    error_stream = inputs.error_stream
    extension_operations = SessionExtensionOperations(
        generation_ref=ctl.generation_ref,
        cwd=str(cwd),
        has_ui=extension.ui_driver is not None,
        notify_sink=_extension_notify,
        ui_driver=extension.ui_driver,
        project_trusted=settings.project_trusted,
        model_runtime_factory=lambda generation_id, allow_model: (
            provider_mutation.model_runtime_control(
                generation_id, allow_model=allow_model
            )
        ),
    )

    # The provider/model/auth/compaction mutation effects live in the
    # `ProviderMutationEffects` handler, built after `product_session`/`footer`
    # exist; it reaches the run's mutable control state through the shared `ctl`
    # holder so a `/reload` rebind is reflected exactly as it was inline.
    def _summary_retry_status(status: SummaryRetryStatus) -> None:
        product.renderer.render_summary_retry(status)
        if inputs.automation_observer is not None:
            inputs.automation_observer.emit(summary_retry_event(status))

    def _summary_retry_loader(source: SummaryRetrySource | None) -> None:
        product.renderer.set_summary_retry_loader(source)

    provider_mutation = ProviderMutationEffects(
        provider_state=inputs.provider_state,
        ctl=ctl,
        extension_operations=extension_operations,
        coding_state=coding_state,
        product_session=product_session,
        terminal_ui=terminal_ui,
        tool_capabilities=tool_capabilities,
        settings=settings,
        cwd=cwd,
        input_stream=input_stream,
        error_stream=error_stream,
        refresh_footer_text=footer.refresh_footer_text,
        extension_notify=_extension_notify,
        mutation_io_lock=coding_effects.lock,
        provider_turn_executor=extension.provider_turn_executor,
        summary_retry_status=_summary_retry_status,
        summary_retry_loader=_summary_retry_loader,
        abort_event=_runtime_abort_event(inputs, runtime.loop_controller),
        compaction_loader=partial(_show_compaction_loader, product.renderer),
    )
    rpc_retry_control: RpcRetryControl | None = None
    if _control_bridge(inputs) is not None:
        runtime.loop_controller.bind_rpc_configuration_port(
            provider_mutation.rpc_configuration_port(
                runtime.loop_controller.control.publish_if_true_idle
            )
        )
        runtime.loop_controller.bind_rpc_compaction_port(
            provider_mutation.rpc_compaction_port()
        )
        rpc_retry_control = RpcRetryControl(
            runtime.loop_controller.control.abort_view.cancel_claimed,
            settings.set_auto_retry_enabled,
        )
        runtime.loop_controller.bind_rpc_retry_port(rpc_retry_control)

    # The residual run-loop collaborators (diagnostics, session-name setters,
    # session-dir/resolution, tree rebuild, branch summarization, the extension
    # completion/custom-UI/session-gate/provider-request/tool-policy hooks, and
    # the resource/extension command-dispatch effects) live in the
    # `_SessionCollaborators` handler, built once `provider_mutation`/
    # `custom_renderer` exist; it reads the run's mutable control state through
    # the shared `ctl` holder so a `/reload` rebind is reflected on next dispatch.
    collaborators = SessionCollaborators(
        summary_retry_status=_summary_retry_status,
        summary_retry_loader=_summary_retry_loader,
        abort_event=_runtime_abort_event(inputs, runtime.loop_controller),
        clipboard_copy=inputs.clipboard_copy,
        implicit_trust=inputs.implicit_trust,
        provider_state=inputs.provider_state,
        tool_registry=inputs.tool_registry,
        verbose_startup=inputs.verbose_startup,
        ctl=ctl,
        extension_operations=extension_operations,
        execution_projections=execution_projections,
        coding_state=coding_state,
        product_session=product_session,
        coding_input_queue=coding_input_queue,
        coding_effects=coding_effects,
        provider_turn_executor=extension.provider_turn_executor,
        terminal_ui=terminal_ui,
        settings=settings,
        cwd=cwd,
        error_stream=error_stream,
        provider_mutation=provider_mutation,
        custom_renderer=custom_renderer,
        extension_ui_driver=extension_ui_driver,
        extension_notify=_extension_notify,
        mcp_command=_mcp_command(
            extension,
            settings,
            _runtime_abort_event(inputs, runtime.loop_controller),
            slash_argument_completer(inputs.provider_state, settings),
            inputs.clipboard_copy,
            automation_ui(inputs.automation_observer),
        ),
        session_commands=extension.mcp.commands,
        mcp=extension.mcp,
    )
    bind_session_command_port(
        inputs.automation_observer,
        SessionCommandPort(
            extension_commands=extension_operations.commands,
            session_commands=extension.mcp.commands,
            resources=lambda: ctl.workspace_resources,
            run_command=collaborators.dispatch_extension_effect,
            report_error=extension.extension_error,
            input_hooks=extension_operations.dispatch_input,
            has_input_hooks=extension_operations.has_input_hooks,
        ),
    )
    transition = SessionTransitionCoordinator(
        workspace=cwd,
        get_tree=lambda: ctl.session_tree,
        set_tree=lambda tree: setattr(ctl, "session_tree", tree),
        session_before_fork=lambda target: (
            extension_operations.session_allows(
                "fork", operation="fork", target=target
            ).allow
        ),
        session_before_switch=lambda target: (
            extension_operations.session_allows(
                "switch", operation="switch", target=target
            ).allow
        ),
        rebuild=partial(
            rebuild_replaced_session,
            product_session.rebuild_active_history,
            provider_mutation.sync_session_settings,
            lambda: ctl.generation_ref.current.reset_live_registrations(),
            extension.mcp.replace_session,
        ),
        clear_extension_inputs=coding_input_queue.clear_extension_inputs,
        session_shutdown=partial(
            _repl_loop_step.fire_replaced_session_shutdown,
            runtime.emitter,
            runtime.custom_renderer.settle_extension_outboxes,
        ),
        session_start=partial(
            _repl_loop_step.fire_replaced_session_start, runtime.emitter
        ),
    )
    bridge = _control_bridge(inputs)
    terminal_transition_leases: CanonicalSessionLeaseSlot | None = None
    if bridge is None and not isinstance(inputs.abort_event, _ExternalAbortSignalView):
        # The public product facade owns its established lease slot outside
        # this stream composition. Only the terminal/captured lifetime adopts
        # its own controller-bound slot in D6c3.
        terminal_transition_leases = CanonicalSessionLeaseSlot()
    provider_binding.bind(provider_mutation)
    provider_request_policy = NativeAgentProviderRequestPolicy(
        collaborators.prepare_agent_provider_request
    )
    agent_tool_policy = NativeAgentToolPolicy(
        collaborators.apply_extension_tool_policy,
        collaborators.transform_extension_tool_result,
    )

    # Pi-parity: the slash-menu input adapter draws the bottom status
    # block (cwd + status line) live below the input area, so we only
    # emit a pre-loop frame for non-slash-menu runtimes. This avoids a
    # duplicate cwd/status row above the prompt area in TTY sessions,
    # while keeping the captured-stream/plain case visible on immediate
    # EOF. Chrome re-emits it after each submission.
    if footer.legacy_footer_enabled():
        footer._print_footer(
            footer.error_stream,
            cwd=cwd,
            provider_name=coding_state.provider_name,
            model_id=coding_state.model_id,
            user_turn_count=coding_state.user_turn_count,
            tool_invocation_count=coding_state.tool_invocation_count,
            usage_snapshot=coding_state.usage_snapshot(),
        )

    return _CollaboratorPhase(
        extension_operations=extension_operations,
        provider_mutation=provider_mutation,
        collaborators=collaborators,
        provider_request_policy=provider_request_policy,
        agent_tool_policy=agent_tool_policy,
        rpc_retry_control=rpc_retry_control,
        transition=transition,
        terminal_transition_leases=terminal_transition_leases,
    )


def _compose_commands(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    extension: _ExtensionPhase,
    product: _ProductPhase,
    runtime: _RuntimePhase,
    chrome: _ChromePhase,
    collaborators_phase: _CollaboratorPhase,
) -> _CommandPhase:
    coding_state = startup.coding_state
    keybindings = startup.keybindings
    resource_options = startup.resource_options
    tool_capabilities = extension.tool_capabilities
    renderer = product.renderer
    prompt_history_store = product.prompt_history_store
    emitter = runtime.emitter
    repl_input = chrome.repl_input
    footer = chrome.footer
    collaborators = collaborators_phase.collaborators
    system_prompt = inputs.system_prompt
    input_stream = inputs.input_stream
    # Preserve built-in > resource > extension precedence while supplying the
    # four closed effect families to the interpreter.
    terminal_leases = collaborators_phase.terminal_transition_leases
    session_command_effects = collaborators.session_command_effects(
        repl_input,
        render_active_branch=runtime.render_active_branch,
        show_compaction=runtime.show_compaction,
        new_transition=(
            None
            if terminal_leases is None
            else lambda: collaborators_phase.transition.new_terminal(
                leases=terminal_leases,
                before_switch=lambda target: collaborators.extension_session_allows(
                    "switch", operation="switch", target=target
                ),
            )
        ),
        resume_transition=(
            None
            if terminal_leases is None
            else lambda target, expected: (
                collaborators_phase.transition.switch_terminal(
                    target,
                    expected_id=expected,
                    leases=terminal_leases,
                    before_switch=lambda canonical_target: (
                        collaborators.extension_session_allows(
                            "switch",
                            operation="switch",
                            target=canonical_target,
                        )
                    ),
                )
            )
        ),
        fork_transition=(
            None
            if terminal_leases is None
            else lambda entry_id, operation: (
                collaborators_phase.transition.fork_terminal(
                    entry_id,
                    operation=operation,
                    leases=terminal_leases,
                    before_fork=lambda target: collaborators.extension_session_allows(
                        "fork", operation="fork", target=target
                    ),
                )
            )
        ),
    )
    provider_configuration_effects = (
        collaborators.provider_configuration_command_effects(
            keybindings=keybindings,
            prompt_history_store=prompt_history_store,
        )
    )

    def import_transition(
        _target: str, _stage: Callable[[], NativeSessionTree | None]
    ) -> ProductSessionTransitionResult | None:
        if terminal_leases is None:
            raise RuntimeError("terminal import transition lease is unavailable")
        result = collaborators_phase.transition.import_terminal(
            leases=terminal_leases,
            before_switch=lambda: collaborators.extension_session_allows(
                "switch", operation="switch", target=_target
            ),
            stage=_stage,
        )
        if result is not None and result.status == "completed":
            # Pi renders the imported session like any session replacement.
            runtime.render_active_branch()
        return result

    transfer_command_effects = collaborators.transfer_command_effects(
        system_prompt=system_prompt,
        input_stream=input_stream,
        import_transition=import_transition,
    )
    reload_command_effects = collaborators.reload_command_effects(
        keybindings=keybindings,
        renderer=renderer,
        emitter=emitter,
        resource_options=resource_options,
        tool_capabilities=tool_capabilities,
    )
    builtin_interpreter = BuiltinCommandInterpreter(
        session_effects=session_command_effects,
        provider_configuration_effects=provider_configuration_effects,
        transfer_effects=transfer_command_effects,
        reload_effects=reload_command_effects,
        refresh_legacy_footer=footer.refresh_legacy_footer,
        refresh_legacy_footer_with_usage=footer.refresh_legacy_footer_with_usage,
    )

    command_effects: CodingCommandEffects = _CallableCodingCommandEffects(
        emit=collaborators.diag,
        footer=footer.refresh_legacy_footer,
        interpret=builtin_interpreter.interpret,
        record_resource=coding_state.record_resource_invocation,
        resolve_resource=collaborators.dispatch_resource_effect,
        resolve_extension=collaborators.dispatch_extension_effect,
        report_extension_error=extension.extension_error,
        run_input_hooks=collaborators_phase.extension_operations.dispatch_input,
    )
    return _CommandPhase(command_effects=command_effects)


def _bind_terminal_transition_lease(
    *,
    ctl: RunControlState,
    loop_controller: CodingSessionController,
    leases: CanonicalSessionLeaseSlot | None,
) -> None:
    """Claim the initial terminal tree after composition, before lifecycle start."""

    if leases is None:
        return
    initial_lease = None
    try:
        active_tree = ctl.session_tree
        if active_tree.path is not None and active_tree.persist:
            initial_lease = CanonicalSessionLeaseRegistry.claim(active_tree.path)
            active_tree.require_writer()
            if active_tree.close_writer_with_session:
                initial_lease.owned_tree = active_tree
        leases.bind_initial(initial_lease)
        loop_controller.bind_transition_lease_finisher(leases.finish)
    except BaseException:
        if initial_lease is not None:
            initial_lease.finish()
        raise


def _show_compaction_loader(
    renderer: _ToolLoopRenderer | TuiToolLoopRenderer, reason: str | None
) -> None:
    """Pi's compaction status indicator: shown on start, dropped on end."""

    if not isinstance(renderer, TuiToolLoopRenderer):
        return
    if reason is None:
        renderer.finish_compaction()
    else:
        renderer.start_compaction(reason)


def _assemble_session_wiring(
    inputs: SessionWiringInput,
    startup: _StartupPhase,
    extension: _ExtensionPhase,
    product: _ProductPhase,
    runtime: _RuntimePhase,
    chrome: _ChromePhase,
    collaborators_phase: _CollaboratorPhase,
    commands: _CommandPhase,
) -> SessionWiring:
    cwd = startup.cwd
    coding_state = startup.coding_state
    coding_effects = startup.coding_effects
    settings = startup.settings
    terminal_ui = extension.terminal_ui
    execution_projections = extension.execution_projections
    provider_turn_executor = extension.provider_turn_executor
    extension_operations = collaborators_phase.extension_operations
    provider_mutation = collaborators_phase.provider_mutation
    collaborators = collaborators_phase.collaborators
    provider_request_policy = collaborators_phase.provider_request_policy
    agent_tool_policy = collaborators_phase.agent_tool_policy
    rpc_retry_control = collaborators_phase.rpc_retry_control
    ctl = product.ctl
    renderer = product.renderer
    started_at = product.started_at
    prompt_history_store = product.prompt_history_store
    append_agent_message = product.append_agent_message
    emitter = runtime.emitter
    usage_publisher = runtime.usage_publisher
    input_queued_input_port = runtime.input_queued_input_port
    coding_input_queue = runtime.coding_input_queue
    loop_controller = runtime.loop_controller
    custom_renderer = runtime.custom_renderer
    repl_input = chrome.repl_input
    footer = chrome.footer
    command_effects = commands.command_effects
    error_stream = inputs.error_stream
    _extension_notify = extension.extension_notify
    repl_loop_step = _repl_loop_step._ReplLoopStep()

    def _compaction_event(
        phase: str, reason: str, outcome: CodingCompactionOutcome | None
    ) -> None:
        if phase == "start":
            with coding_effects.lock:
                ctl.compaction_active = True
            try:
                _show_compaction_loader(renderer, reason)
                if inputs.automation_observer is not None:
                    inputs.automation_observer.emit(
                        {"type": "compaction_start", "reason": reason}
                    )
            except BaseException:
                with coding_effects.lock:
                    ctl.compaction_active = False
                _show_compaction_loader(renderer, None)
                raise
            return
        with coding_effects.lock:
            ctl.compaction_active = False
        _show_compaction_loader(renderer, None)
        if inputs.automation_observer is None:
            return
        event: dict[str, object] = {
            "type": "compaction_end",
            "reason": reason,
            # Automatic summaries are private implementation work.  Explicit
            # RPC `compact` owns its result projection separately; preflight
            # lifecycle records never reveal a summary, origin, or token data.
            "result": None,
            "aborted": outcome is not None and outcome.cancellation_reason is not None,
            "willRetry": False,
        }
        if outcome is None or (
            outcome.result is None and outcome.cancellation_reason is None
        ):
            event["errorMessage"] = "Compaction failed"
        elif outcome is not None and outcome.persistence_failed:
            event["errorMessage"] = "Compaction accepted but durable persistence failed"
        inputs.automation_observer.emit(event)

    scope = ReplLoopScope(
        ctl=ctl,
        loop_controller=loop_controller,
        terminal_ui=terminal_ui,
        error_stream=error_stream,
        display_stream=footer.error_stream,
        coding_state=coding_state,
        repl_input=repl_input,
        renderer=renderer,
        emitter=emitter,
        settings=settings,
        cwd=cwd,
        started_at=started_at,
        system_sections=_system_sections_source(
            inputs.system_prompt_sections,
            product.base_system_sections,
            extension.tool_capabilities,
            ctl,
        ),
        abort_event=_runtime_abort_event(inputs, loop_controller),
        provider_state=inputs.provider_state,
        tool_budget=inputs.tool_budget,
        prompt_history_store=prompt_history_store,
        execution_projections=execution_projections,
        agent_tool_policy=agent_tool_policy,
        coding_input_queue=coding_input_queue,
        command_effects=command_effects,
        input_queued_input_port=cast(
            NativeAgentQueuedInputPort | None, input_queued_input_port
        ),
        provider_request_policy=provider_request_policy,
        provider_turn_executor=provider_turn_executor,
        rpc_retry_control=rpc_retry_control,
        usage_publisher=usage_publisher,
        extension_operations=extension_operations,
        diag=collaborators.diag,
        coding_footer_text=footer.coding_footer_text,
        refresh_legacy_footer_with_usage=footer.refresh_legacy_footer_with_usage,
        apply_compaction=provider_mutation.compact_context,
        show_compaction=runtime.show_compaction,
        declared_context_window=provider_mutation.declared_context_window,
        request_history=provider_mutation.request_history,
        cycle_thinking_level=provider_mutation.cycle_thinking_level,
        append_agent_message=append_agent_message,
        drain_extension_outboxes=partial(
            _drain_session_outboxes,
            custom_renderer.drain_extension_outboxes,
            extension.mcp,
        ),
        active_provider_header_callback=collaborators.active_provider_header_callback,
        extension_custom_driver=collaborators.extension_custom_driver,
        extension_notify=_extension_notify,
        coding_session_control=collaborators.coding_session_control,
        mcp_waits=_mcp_waits(extension, _runtime_abort_event(inputs, loop_controller)),
        before_turn=partial(
            extension.mcp.before_turn,
            _interrupt_waiter(extension, _runtime_abort_event(inputs, loop_controller)),
        ),
        session_prompt_sections=extension.mcp.prompt_sections,
        run_prepared=extension.tool_capabilities.drop_pending_tools,
        compaction_event=_compaction_event,
        prompt_mode=_prompt_mode(inputs),
    )
    extension.mcp.announce_through(emitter)
    delegation = _LoopDelegation(
        loop_controller=loop_controller,
        step_once=partial(repl_loop_step.step_once, scope=scope),
        step_until_idle=partial(
            repl_loop_step.step_once, scope=scope, read_fresh_input=False
        ),
        finalize=partial(
            repl_loop_step.finalize,
            coding_state=coding_state,
            terminal_ui=terminal_ui,
            repl_input=repl_input,
            started_at=started_at,
        ),
        fire_session_start=partial(
            _start_session,
            partial(repl_loop_step.fire_session_start, emitter=emitter),
            extension.mcp,
        ),
        fire_session_shutdown=partial(
            repl_loop_step.fire_session_shutdown, emitter=emitter
        ),
        consume_settle_pending=partial(repl_loop_step.consume_settle_pending, ctl=ctl),
        close_extension_session=partial(
            _close_session,
            partial(
                repl_loop_step.close_extension_session,
                coding_effects=coding_effects,
                generation_ref=ctl.generation_ref,
            ),
            extension.mcp,
        ),
        clear_extension_chrome=(
            terminal_ui.components.chrome.generation.retire_generation
            if terminal_ui is not None
            else lambda: None
        ),
    )
    # What the MCP servers have to say is shown while the session waits for
    # a key or a command (Pi shows it when it arises).
    if terminal_ui is not None:
        terminal_ui.components.screen.set_idle_work(extension.mcp.deliver_idle_notices)
    bridge = _control_bridge(inputs)
    if bridge is not None:
        bridge.bind_idle_work(extension.mcp.deliver_idle_notices)
        _bind_rpc_transition_port(
            bridge,
            collaborators_phase.transition,
            ctl.session_tree,
            runtime.loop_controller,
        )
    _bind_terminal_transition_lease(
        ctl=ctl,
        loop_controller=runtime.loop_controller,
        leases=collaborators_phase.terminal_transition_leases,
    )
    return SessionWiring(
        startup_failure=None,
        delegation=delegation,
        control_bridge=bridge,
        transition=collaborators_phase.transition,
    )


def wire_session(inputs: SessionWiringInput) -> SessionWiring:
    """Compose one session in ordered immutable phases."""

    provider_binding = _ProviderMutationBinding()
    collaborators: _CollaboratorPhase | None = None
    try:
        startup = _prepare_startup(inputs)
    except BaseException as error:
        _publish_bridge_failure(inputs, error)
        raise
    if isinstance(startup, CodingSessionResult):
        _publish_bridge_failure(
            inputs, RuntimeError("native session composition failed")
        )
        return SessionWiring(
            startup_failure=startup,
            delegation=None,
            control_bridge=_control_bridge(inputs),
        )
    try:
        extension = _compose_extension_phase(inputs, startup, provider_binding)
    except BaseException as error:
        _publish_bridge_failure(inputs, error)
        raise
    if isinstance(extension, CodingSessionResult):
        _publish_bridge_failure(
            inputs, RuntimeError("native session composition failed")
        )
        return SessionWiring(
            startup_failure=extension,
            delegation=None,
            control_bridge=_control_bridge(inputs),
        )
    try:
        product = _compose_product_session(inputs, startup, extension, provider_binding)
        runtime = _compose_runtime_adapters(inputs, startup, extension, product)
        chrome = _start_chrome(inputs, startup, extension, product, runtime)
        collaborators = _compose_collaborators(
            inputs, startup, extension, product, runtime, chrome, provider_binding
        )
        # Pi createAgentSession: a new session records its starting model and
        # thinking level, an older one without a thinking entry gets one. The
        # CLI already restored an opened session's model and level.
        collaborators.provider_mutation.sync_session_settings()
        commands = _compose_commands(
            inputs, startup, extension, product, runtime, chrome, collaborators
        )
        return _assemble_session_wiring(
            inputs,
            startup,
            extension,
            product,
            runtime,
            chrome,
            collaborators,
            commands,
        )
    except BaseException as error:  # noqa: BLE001 - preserve startup primary
        if collaborators is not None:
            terminal_leases = collaborators.terminal_transition_leases
            if terminal_leases is not None:
                terminal_leases.finish()
        _publish_bridge_failure(inputs, error)
        raise_first((error, _abort_startup_attachment_nonraising(extension.attachment)))
        raise AssertionError("startup failure did not propagate")
