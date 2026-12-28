"""Fixed native tool execution with acknowledged intent and committed receipts."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
from pipy_harness.native.tools.base import (
    ToolArgumentError,
    ToolContext,
    ToolDefinition,
    ToolExecutionResult,
    ToolInfo,
    ToolPort,
    materialize_tool_input_schema,
)

from .call_env import NO_ENV, tool_env
from .canonical_codec import _schema_lists, decode_canonical, encode_canonical
from .codec import OwnedJson
from .documents import Doc, define_doc
from .env.types import ExecutionEnv, ShellOutputSkip, ShellOutputWindow
from .execution_support import ExecutionSupport
from .generation import message_entry
from .generation_request import withheld_names
from .generation_tasks import (
    TOOL_NAME,
    TOOL_VERSION,
    _initial,
    is_nested,
    migrate_tool,
    unoffered,
)
from .generation_transport import exit_text, owned_call
from .hooks import (
    HookRunner,
    ToolHookParent,
    UnadaptedHook,
    phase_agent,
    phase_hooks,
    scheduler_source,
)
from .pending_tools import (
    called_name,
    input_namespace,
    late_name,
    missing_tool,
    named_tool,
    result_name,
    wait_state,
)
from .phase_telemetry import resolved_tool
from .recovery_catalog import HEADER, RecoveryCatalog
from .registry import Extension, WrapTool
from .released_work import adopt, end_left_behind, slept_below
from .reports import ReportFrom
from .scheduler import TaskContext, TaskRuntime, TaskTx
from .task_signal import TaskSignal
from .task_values import identity
from .tasks import Task, define_task
from .tool_conversations import DurableToolApi, tool_api
from .tool_gates import park_at_gate
from .tool_hooks import (
    GateSleep,
    after_tool,
    decide_arguments,
    raw_arguments,
    stored_arguments,
)
from .tool_nested import NESTED_CALL_DOC, bound, end_nested, nested_result
from .tool_output_values import (
    OutputLimits,
    ending_error,
    ending_text,
    project_tool_output,
)
from .tool_output_window import (
    NATIVE_WINDOW,
    harness_result_diagnostics,
    pi_limits,
    slot_truncation,
    window_for,
)
from .tool_parks import (
    ToolPark,
    ToolParked,
    cancel_parked,
    check_parked,
    first_started,
    kept_progress,
    lose_park,
    park_call,
    resume_parked,
    whole_span,
)
from .tool_progress import ProgressEnded, RetainedToolProgress
from .tool_progress_values import (
    FailureCategory,
    detail_value,
    initial_progress,
    progress,
)
from .tool_resolution import (
    Unavailable,
    callable_infos,
    current_support,
    resolve,
    unavailable_text,
)
from .tool_stops import BUDGET_CODE, budget_text, over_budget
from .tool_structured import (
    CommittedExecutor,
    HarnessExecutor,
    StructuredOutputBroken,
    final,
    harness_error_diagnostic,
    without_unread,
    without_unstorable,
)
from .tool_subject import Subject, ToolOutcome, call_subject
from .tool_values import (
    _model_declaration,
    checkpoint,
    declaration,
    intent,
    match_result,
    native_tool_output,
    read_native_tool_output,
    receipt,
    refuse,
    unpresented,
)
from .usage_ledger import USAGE_DOC, add_usage, usage_tree
from .verified_failure import REFERENCE

if TYPE_CHECKING:
    from .generation_agent import AgentSource

Tree = dict[str, Any]
RECEIPT_DOC: Doc[Tree] = define_doc(
    "pi.tool.receipt",
    1,
    "task",
    dict,
    checkpoint_when=lambda _value, _ops, _info: False,
)
PROGRESS_DOC: Doc[Tree] = define_doc(
    "pi.tool.progress",
    1,
    "task",
    dict,
    checkpoint_when=lambda value, operations, info: True,
)


# The window of a durable call's retained output without Pi's limits (the
# native tail, 50 KB or 2000 lines) and the reporter's pacing (DE33e); a
# registration with Pi's limits gets its own window (DE33f).
RETAINED_WINDOW = NATIVE_WINDOW


# Tools that launch through the store's DE16i guard: the ordinary ``bash``
# and the durable coding tools ``bash`` and ``powershell`` (DE33e).
SHELL_TOOLS = frozenset({"bash", "powershell"})


# Test seams (DE36a2): ``_port_seam(stage, request, context)`` runs on the tool's
# worker before it claims the port (``enter``) and right after the claim
# (``claimed`` or ``refused``); ``_transport_seam(call)`` is awaited on the
# phase loop before the call's environment is built.
_port_seam: Callable[[str, Any, Any], None] | None = None
_transport_seam: Callable[[Any], Awaitable[None]] | None = None


class _InvocationFailure(RuntimeError):
    def __init__(self, seconds: float) -> None:
        super().__init__("Durable tool invocation failed")
        self.seconds = seconds


class _ToolDomainFailure(RuntimeError):
    def __init__(
        self, category: FailureCategory, retained: OwnedJson, seconds: float | None
    ) -> None:
        super().__init__("Durable tool failed: " + category)
        self.category, self.retained, self.seconds = category, retained, seconds


@dataclass(frozen=True, slots=True)
class DurableToolContext(ToolContext):
    """Stable idempotency identity for tools with an explicitly admitted protocol."""

    call_key: str = field(kw_only=True)
    _reporter: RetainedToolProgress | None = field(
        default=None, kw_only=True, repr=False
    )
    # The call's task API (Pi ``ToolExecutionApi``, DE31d): commits,
    # running details and conversation handles from the tool's thread.
    api: DurableToolApi | None = field(default=None, kw_only=True, repr=False)
    # The call's environment (Pi ``ToolExecutionApi.env``, DE32b2), built
    # when it executes; ``None`` without the Session's builder.
    env: ExecutionEnv | None = field(default=None, kw_only=True, repr=False)
    # Who called (Pi ``api.caller``): the model, or another tool, whose
    # program reads the structured output.
    caller: Literal["model", "tools"] = field(default="model", kw_only=True)
    # The task's signal: the worker claims it to enter the port (DE36a2).
    _signal: TaskSignal | None = field(default=None, kw_only=True, repr=False)

    def report_details(self, value: object) -> None:
        """Wait for committed-prefix details, or raise a fixed refusal/end."""
        if self._reporter is None:
            raise ProgressEnded()
        self._reporter.report_details(value)

    def report_diagnostic(
        self,
        *,
        severity: Literal["info", "warning", "error"],
        message: str,
        code: str | None = None,
    ) -> None:
        """Report an ordered diagnostic; a normal return is not an ACK."""
        if self._reporter is not None:
            self._reporter.report_diagnostic(
                severity=severity, message=message, code=code
            )

    def output(self, text: str, skipped: ShellOutputSkip | None = None) -> None:
        """Pi ``api.output(chunk, skipped)``: stream ``text`` to the
        retained output, after output the environment omitted (DE33e)."""
        if skipped is not None and self._reporter is not None:
            self._reporter.report_skipped_output(text, skipped)
        elif self.output_sink is not None:
            self.output_sink(text)

    @property
    def output_window(self) -> ShellOutputWindow | None:
        """Pi ``api.outputWindow``: the tail the retained output keeps and
        how this host samples it, for an environment that may omit output
        outside it (DE33e); ``None`` outside a durable invocation and for a
        tool whose window keeps the head (DE33f)."""
        if self._reporter is None:
            return None
        return self._reporter.shell_window()


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class ToolRegistration:
    port: ToolPort
    implementation: str
    revision: str
    replay: str = "unsafe"
    # The tool's own output limits (Pi ``outputLimits``, DE24e2); not part
    # of the descriptor recovery compares.
    output_limits: OutputLimits | None = None
    # ``on_receipt(tx, completed)``, awaited in the commit that saves a
    # receipt ``_Tool.run`` built (DE37a); ``completed`` is true only when
    # the port returned normally with a valid result that was no argument
    # refusal, as seen before ``afterTool``. Not part of the descriptor.
    on_receipt: Callable[[TaskTx, bool], Awaitable[None]] | None = None
    # ``subject(arguments, outcome)`` (Pi 1.11, ``tool_subject``): what a
    # nested call acted on, for a caller that lists its calls. Default: the
    # port's own ``subject``. Not part of the descriptor.
    subject: Subject | None = None
    # Whether the images of the tool's results are resized, read at each
    # result (``None``: always; ``images.autoResize``), where no agent brings
    # the hook that fits them (B38). Not part of the descriptor.
    auto_resize: Callable[[], bool] | None = None


def builtin_registrations() -> Mapping[str, ToolRegistration]:
    from pipy_harness.native.tools.registry import production_tool_registry

    return MappingProxyType(
        {
            name: ToolRegistration(port, "pipy.native." + name, "1")
            for name, port in production_tool_registry().items()
        }
    )


@dataclass(frozen=True, slots=True, eq=False)
class _RegistryPort:
    """The port as a registry tool runs it (``tool_adapters``):
    reachability is the registry tool's ``callers`` and ``deferred``, so the
    declaration is ``direct``."""

    port: ToolPort
    definition: ToolDefinition
    # The port's own declaration (its exposure, namespace, annotations,
    # output schema and reach), which ``ctx.tools`` lists (DE44y).
    source_definition: ToolDefinition | None = None
    # A request may declare it with another description: the ordinary
    # loadout presented per round (DE44zj).
    presentable: bool = False

    def invoke(self, request: Any, context: ToolContext) -> Any:
        return self.port.invoke(request, context)

    def prepare_arguments(self, arguments: object) -> object:
        prepare = getattr(self.port, "prepare_arguments", None)
        return arguments if prepare is None else prepare(arguments)


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class _PinnedPort:
    definition: ToolDefinition
    invoke_function: Any
    prepare_function: Any
    # The schema mode a call's arguments are checked in: the registered
    # one, also when the declaration is a foreign copy of an oversized
    # presented description (DE44zb review round 2).
    checked_mode: str | None = None

    def invoke(self, request: Any, context: ToolContext) -> Any:
        # The port's entry is a claim of the task's signal (DE36 decision
        # 4 (e)): once another commit ended the task, the tool never runs.
        seam = _port_seam
        if seam is not None:
            seam("enter", request, context)
        signal = getattr(context, "_signal", None)
        entered = signal is None or signal.claim(context.cancel_event)
        if seam is not None:
            seam("claimed" if entered else "refused", request, context)
        if not entered:
            raise _InvocationFailure(0.0)
        began = monotonic()
        try:
            result = self.invoke_function(request, context)
            if context._bash_guard is not None:
                context._bash_guard.completed()
            api = getattr(context, "api", None)
            if type(result) is ToolPark and api is not None:
                # The phase stores the park in place of this empty result.
                api._parked = result
                return ToolExecutionResult(
                    request.tool_request_id,
                    "",
                    False,
                    request.provider_correlation_id,
                )
            return result
        except ToolArgumentError:
            # The shared executor preserves this intentional argument refusal.
            raise
        except SystemExit as error:
            # An extension tool's ``sys.exit()`` (``argparse`` on bad
            # arguments): an error the model reads, as for any raise.
            return ToolExecutionResult(
                request.tool_request_id,
                exit_text(error),
                True,
                request.provider_correlation_id,
            )
        except Exception:  # noqa: BLE001 - fixed durable cause, no exception-text guessing
            raise _InvocationFailure(monotonic() - began) from None

    def prepare_arguments(self, raw: object) -> object:
        try:
            return raw if self.prepare_function is None else self.prepare_function(raw)
        except SystemExit as error:
            raise ToolArgumentError(
                self.definition.name, exit_text(error), qualified=False
            ) from None


def _resolved(runtime: TaskRuntime, found: object) -> None:
    """The phase's tool label (DE39d): the registration this phase
    resolved, never a second resolution."""
    if isinstance(found, _Registration):
        resolved_tool(runtime, found.port.definition.name)


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class _Registration:
    port: _PinnedPort
    descriptor: OwnedJson
    supported: bool
    # Stored output limits, ``None`` for the native bound.
    limits: Tree | None = None
    on_receipt: Callable[[TaskTx, bool], Awaitable[None]] | None = None
    # The port's own declaration as captured (a host adapter's source, its
    # exposure, namespace, annotations, output schema and reach), which
    # ``ctx.tools`` lists for a registry tool (DE44y).
    shown: ToolDefinition | None = None
    # A request may declare it with its round's description (DE44zj).
    presentable: bool = False
    subject: Subject | None = None
    # ``cancel(arguments, context)`` of a tool that parks (``tool_parks``).
    cancel: Callable[[Mapping[str, Any], DurableToolContext], object] | None = None


def _capture(name: str, raw: ToolRegistration) -> _Registration:
    if type(raw) is not ToolRegistration:
        refuse()
    source = raw.port.definition
    if type(source) is not ToolDefinition or source.name != name:
        refuse()
    schema = cast(
        Tree,
        OwnedJson(
            _schema_lists(decode_canonical(encode_canonical(source.input_schema)))
        ).thaw(),
    )
    # Model-only declaration projection; executable registration stays private.
    definition = ToolDefinition(
        name, source.description, schema, schema_mode=source.schema_mode
    )
    descriptor = declaration(
        {
            "implementation": raw.implementation,
            "revision": raw.revision,
            "schema": schema,
            "schema_mode": source.schema_mode,
            "output_schema": None
            if source.output_schema is None
            else OwnedJson(
                _schema_lists(decode_canonical(encode_canonical(source.output_schema)))
            ).thaw(),
            "execution_mode": source.execution_mode,
            "replay": raw.replay,
        }
    )
    prepare = getattr(raw.port, "prepare_arguments", None)
    if prepare is not None and not callable(prepare):
        refuse()
    limits = raw.output_limits
    if limits is not None and type(limits) is not OutputLimits:
        refuse()
    if raw.on_receipt is not None and not callable(raw.on_receipt):
        refuse()
    if raw.auto_resize is not None and not callable(raw.auto_resize):
        refuse()
    own = raw.port.port if type(raw.port) is _RegistryPort else raw.port
    subject = raw.subject or getattr(own, "subject", None)
    cancel = getattr(own, "cancel", None)
    if any(code is not None and not callable(code) for code in (subject, cancel)):
        refuse()
    return _Registration(
        _PinnedPort(definition, raw.port.invoke, prepare, _own_mode(raw.port)),
        OwnedJson(descriptor),
        source.exposure not in ("hidden", "codemode")
        and source.reaches_tools is None
        and source.prepare_loadout is None,
        None if limits is None else limits.tree(),
        raw.on_receipt,
        _own_declaration(raw.port),
        type(raw.port) is _RegistryPort and raw.port.presentable is True,
        subject,
        cancel,
    )


def _own_mode(port: Any) -> str | None:
    """The schema mode of the declaration a host adapter wrapped, when it
    differs from the declared one (an oversized presented description is
    declared as a foreign copy, DE44zb); ``None`` otherwise."""
    if type(port) is not _RegistryPort or port.source_definition is None:
        return None
    mode = port.source_definition.schema_mode
    return None if mode == port.definition.schema_mode else mode


def _own_declaration(port: Any) -> ToolDefinition:
    """A port's own declaration as captured: the source a host adapter
    (``tool_adapters``) wrapped, else the port's, with its schemas
    snapshotted (a later change of the port's mappings never shows)."""
    own = cast(ToolDefinition, port.definition)
    if type(port) is _RegistryPort and port.source_definition is not None:
        own = port.source_definition
    output = own.output_schema
    return replace(
        own,
        input_schema=materialize_tool_input_schema(own.input_schema),
        output_schema=None if output is None else materialize_tool_input_schema(output),
    )


def _same(current: Tree, previous: Tree) -> None:
    if OwnedJson(current["state"]["checkpoint"]) != OwnedJson(previous):
        refuse()


async def _join_reporter(
    reporter: RetainedToolProgress,
    flusher: asyncio.Task[None],
    watcher: asyncio.Task[None],
) -> None:
    reporter.finish()
    try:
        await asyncio.shield(flusher)
    finally:
        while not flusher.done():
            try:
                await asyncio.shield(flusher)
            except asyncio.CancelledError:
                continue
        if not flusher.cancelled():
            flusher.exception()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


def _invoke(
    executor: ToolExecutor,
    call: Any,
    context: DurableToolContext,
    arguments: Tree,
    reporter: RetainedToolProgress,
) -> ToolExecutionOutcome:
    """Run the tool on its worker thread; its nested calls end with it."""
    try:
        return executor.execute(
            call,
            context,
            wait_for_interrupt=None,
            arguments=arguments,
            retained_output=reporter,
        )
    finally:
        if context.nested_tools is not None:
            context.nested_tools.end()  # type: ignore[attr-defined]
        if context.api is not None:
            context.api.end()


async def _invoked(
    executor: ToolExecutor,
    call: Any,
    context: DurableToolContext,
    arguments: Tree,
    reporter: RetainedToolProgress,
) -> tuple[ToolExecutionOutcome | None, FailureCategory | None, float | None]:
    """The outcome of the tool's run, or its failure and the seconds run."""
    try:
        outcome = await owned_call(
            lambda: _invoke(executor, call, context, arguments, reporter),
            own_thread=True,
        )
    except _InvocationFailure as error:
        return None, "invocation_exception", error.seconds
    except Exception:  # noqa: BLE001 - returned/normalized result failed after real invoke
        return None, "invalid_result", None
    return outcome, None, None


async def _environment(runtime: TaskRuntime, call: Any) -> object:
    seam = _transport_seam
    if seam is not None:
        await seam(call)
    return await tool_env(runtime)


async def _transport(
    executor: ToolExecutor,
    call: Any,
    arguments: Tree,
    workspace: Path,
    key: str,
    context: TaskContext,
    runtime: TaskRuntime,
    previous: Tree,
    initial: OwnedJson,
    nested: Any = None,
    agent: Any = None,
    limits: Tree | None = None,
    caller: Literal["model", "tools"] = "model",
) -> tuple[ToolExecutionOutcome, OwnedJson]:
    cancelled = threading.Event()

    async def stop() -> None:
        await context.signal.wait()
        cancelled.set()

    watcher = asyncio.create_task(stop())

    async def commit(snapshot: OwnedJson) -> None:
        async def save(tx: TaskTx, current: Tree) -> None:
            nonlocal snapshot
            _same(current, previous)
            document = await tx.doc(PROGRESS_DOC)
            new = cast(Tree, snapshot.thaw())
            if any(
                document[k] != new[k] for k in ("call", "key", "attempts", "restarts")
            ):
                refuse()
            document.update(new)
            # The guarded document update owns the detached candidate now.
            # The commit Task still owns the transaction through backend
            # completion/adoption; this handoff is not a persistence ACK.
            del snapshot

        await runtime.commit(save)

    reporter = RetainedToolProgress(
        initial, commit, runtime._reporting_preflight, window_for(limits)
    )
    flusher = asyncio.create_task(reporter.flush())
    api = tool_api(
        runtime,
        call.provider_correlation_id,
        reporter.report_details,
        cancelled,
        agent,
        previous,
    )
    api._nested = nested
    started = runtime._scheduler._now()
    failure: FailureCategory | None = None
    seconds: float | None = None
    outcome: ToolExecutionOutcome | None = None
    try:
        env = await _environment(runtime, call)
        if env is NO_ENV:
            # The call fails as a raising tool does; what it would have
            # used ends unused.
            failure = "invocation_exception"
            if nested is not None:
                nested.end()
            api.end()
        else:
            tool_context = DurableToolContext(
                workspace,
                cancel_event=cancelled,
                call_key=key,
                _reporter=reporter,
                _bash_guard=runtime._scheduler._owner.bash_invocation()
                if call.tool_name in SHELL_TOOLS
                else None,
                nested_tools=nested,
                api=api,
                env=cast("ExecutionEnv | None", env),
                caller=caller,
                _signal=context.signal,
            )
            outcome, failure, seconds = await _invoked(
                executor, call, tool_context, arguments, reporter
            )
    finally:
        try:
            # API calls a thread of the tool still has under way end first.
            await api.join()
        finally:
            await _join_reporter(reporter, flusher, watcher)
    retained, domain_failure = reporter.result()
    parked = api._parked
    if context.signal.cancelled:
        lose_park(runtime, parked)
        raise ProgressEnded()
    category = domain_failure or failure
    if category is not None:
        raise _ToolDomainFailure(
            category,
            retained,
            seconds if outcome is None else outcome.execution_seconds,
        )
    assert outcome is not None
    check_parked(parked, retained, started)
    if outcome.result.details is NO_TOOL_DETAILS:
        details = detail_value(cast(Tree, retained.thaw())["details"])
        outcome = replace(outcome, result=replace(outcome.result, details=details))
    return outcome, retained


def support_tree(workspace: Path, registrations: Mapping[str, _Registration]) -> Tree:
    """A tool task's support descriptor over ``registrations``."""
    return {
        "family": "model_tool",
        "version": 1,
        "workspace": str(workspace),
        "tools": {
            name: {
                "descriptor": value.descriptor.thaw(),
                "advertised": encode_canonical(value.port.definition),
                "supported": value.supported,
                # Only when set, so a catalog without per-round presenters
                # is the one stored before (DE44zj).
                **({"presented": True} if value.presentable else {}),
            }
            for name, value in registrations.items()
        },
    }


@dataclass(frozen=True, slots=True, repr=False)
class _Tool:
    registrations: Mapping[str, _Registration]
    workspace: Path
    catalog: RecoveryCatalog | None = None
    # Extensions whose hooks run when no agent selects any (B38).
    own: tuple[Extension[Any], ...] = ()

    async def _hooks(self, runtime: TaskRuntime, context: TaskContext) -> HookRunner:
        """The phase's hooks, from the scheduler's agent source (DE23b); the
        registry snapshot is taken once at the phase's start."""
        source = scheduler_source(runtime)
        return await phase_hooks(source, runtime, context, TOOL_NAME, self.own)

    def _parent(self, hooks: HookRunner, record: Tree) -> None:
        """A nested call's hooks see its caller's call (Pi ``readCall``)."""
        if is_nested(record):
            value = record["input"]
            hooks.parent = ToolHookParent(value["parent"], value["parentCallId"])

    def support(self) -> ExecutionSupport:
        return ExecutionSupport(support_tree(self.workspace, self.registrations))

    async def abort(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        """Pi's tool ``abort`` handler, with this registry's output limits."""
        from .tool_abort import abort_tool_task

        await abort_tool_task(record, runtime, context, self)

    async def call(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        previous = checkpoint(record["state"]["checkpoint"])
        captured = []
        nested = is_nested(record)

        async def read(tx: TaskTx, current: Tree) -> None:
            _same(current, previous)
            captured.append(
                await (tx.nested_tool_call() if nested else tx.model_tool_call())
            )
            # DE44i: the ordinary binding's stored budget (none: Pi).
            captured.append(None if nested else await over_budget(tx, current))
            # DE44ze: what the answered request's hooks withheld.
            captured.append(
                await withheld_names(tx._tx, current) if nested else frozenset()
            )

        await runtime.commit(read)
        model, budget, withheld = captured
        # One restart-limit decision per phase (ending and hook salvage).
        ending = runtime.restart_ending(record)
        hooks = await self._hooks(runtime, context)
        self._parent(hooks, record)
        if ending is not None:
            await self.end_cut_off(
                record, runtime, previous, model.call, hooks, ending == "salvage"
            )
            return
        if budget is not None:
            # DE44i: over the ordinary budget, settled without running.
            await self._unavailable(
                runtime, previous, record, hooks, model.call, budget
            )
            return
        if not nested and unoffered(record["input"]):
            # Pi 1.5 U46: a call its request did not offer never resolves
            # its name and settles ``tool_unavailable`` through afterTool.
            await self._unavailable(runtime, previous, record, hooks, model.call)
            return
        model = await self._arrived(runtime, previous, record, hooks, model)
        if model is None:
            return
        registration = resolve(self, hooks.agent, model.call.tool_name, nested=nested)
        _resolved(runtime, registration)
        if isinstance(registration, Unavailable) or model.call.tool_name in withheld:
            # Not among the tools the agent lets this caller call (Pi 1.5
            # ``resolveTool``, DE24e1), or withheld by the answered
            # request's hooks (the ordinary eligibility, DE44ze).
            await self._unavailable(runtime, previous, record, hooks, model.call)
            return
        if self._not_found(model, registration, nested):
            await self._unavailable(runtime, previous, record, hooks, model.call)
            return
        if not nested and (
            registration is None
            or not registration.supported
            or model.snapshot.request.cwd != self.workspace
        ):
            await self.block(runtime, previous, None, "incompatible", record["input"])
            return
        # A nested call without one settled above.
        assert registration is not None
        if not nested and not self._offered(model, registration):
            await self.block(runtime, previous, None, "incompatible", record["input"])
            return
        await self._prepared(
            record, runtime, context, previous, model, registration, hooks
        )

    async def _arrived(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        record: Tree,
        hooks: HookRunner,
        model: Any,
    ) -> Any | None:
        """The call as it runs: one of a namespace whose tools may still
        arrive is named after its tool. ``None`` when that is missing and the
        call sleeps until it arrives, or settled ``tool_unavailable``
        (``pending_tools``)."""
        namespace, agent = input_namespace(record["input"]), hooks.agent
        if namespace is None or agent is None:
            return model
        call = model.call
        name = late_name(agent, namespace, call.tool_name)
        if name is not None:
            return replace(model, call=replace(call, tool_name=name))
        found = await missing_tool(runtime, agent, namespace, call.tool_name)
        reason = (
            found
            if isinstance(found, str)
            else await park_at_gate(runtime, previous, GateSleep(wait_state(found)))
        )
        if reason is not None:
            await self._unavailable(
                runtime, previous, record, hooks, call, reason=reason
            )
        return None

    def _not_found(
        self, model: Any, registration: _Registration | None, nested: bool
    ) -> bool:
        """Whether the call settles ``tool_unavailable``: a nested call with
        nothing supported to run, or a model-issued call whose tool the
        product catalog withdrew since its run was bound (DE44p: the current
        catalog does not cover the run's and nothing runs the tool as it was
        offered, with its implementation and revision; Pi ``resolveTool``
        finds none)."""
        missing = registration is None or not registration.supported
        if nested:
            return missing
        if self.catalog is None or self.catalog.covers:
            return False
        return (
            missing
            or not self.catalog.same(model.call.tool_name)
            or not self._offered(model, cast(_Registration, registration))
        )

    def _offered(self, model: Any, registration: _Registration) -> bool:
        offered = next(
            (
                tool
                for tool in model.snapshot.request.available_tools
                if tool.name == model.call.tool_name
            ),
            None,
        )
        own = registration.port.definition
        if offered is not None and registration.presentable:
            # Declared with its round's presentation (DE44zj): only the
            # description (and its oversized foreign copy) may differ.
            offered = unpresented(offered, own)
        return not (
            offered is None
            or _model_declaration(offered) != _model_declaration(own)
            or offered.schema_mode != own.schema_mode
        )

    async def _unavailable(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        record: Tree,
        hooks: HookRunner,
        call: Any,
        budget: int | None = None,
        reason: str | None = None,
    ) -> None:
        """A nested call to a tool that cannot be called, or a model-issued
        call flagged ``unoffered``, settles ``tool_unavailable`` without
        running (Pi ``resolveTool``, ``isUnoffered``); a model-issued call
        over the ordinary ``budget`` settles ``budget_exhausted`` (DE44i)."""
        key = await runtime.memo("pi.tool.call-key", "pipy-tool-" + uuid4().hex)
        if type(key) is not str:
            refuse()
        text, code = (
            (
                reason
                or unavailable_text(
                    call.tool_name, None if is_nested(record) else hooks.agent
                ),
                "tool_unavailable",
            )
            if budget is None
            else (budget_text(budget), BUDGET_CODE)
        )
        result = ToolExecutor({}).error_result(call, text)
        outcome = ToolExecutionOutcome(result, malformed_arguments=budget is None)
        await self._reject(
            runtime,
            previous,
            record,
            key,
            hooks,
            call,
            outcome,
            code,
            raw_arguments(call),
        )

    async def _prepared(
        self,
        record: Tree,
        runtime: TaskRuntime,
        context: TaskContext,
        previous: Tree,
        model: Any,
        registration: _Registration,
        hooks: HookRunner,
    ) -> None:
        executor = HarnessExecutor(
            MappingProxyType({model.call.tool_name: registration.port})
        )
        prepared = await owned_call(lambda: executor.validated_arguments(model.call))
        key = await runtime.memo("pi.tool.call-key", "pipy-tool-" + uuid4().hex)
        if type(key) is not str:
            refuse()
        decided = await decide_arguments(hooks, executor, model.call, prepared)
        if context.signal.cancelled:
            return
        if type(decided) is GateSleep:
            invalid = await park_at_gate(runtime, previous, decided)
            if invalid is None:
                return
            text = f"Tool call cannot wait at its gates: {invalid}"
            failed = ToolExecutionOutcome(executor.error_result(model.call, text))
            decided = failed, "invalid_park", raw_arguments(model.call)
        if type(decided) is tuple:
            outcome, code, seen = decided
            await self._reject(
                runtime, previous, record, key, hooks, model.call, outcome, code, seen
            )
            return
        final = intent(
            {
                "call": record["input"],
                "key": key,
                "definition": registration.descriptor.thaw(),
                "arguments": decided,
                "workspace": str(self.workspace),
                **named_tool(record["input"], model.call.tool_name),
            }
        )
        execute = {"phase": "execute", "version": 1, "intent": final}

        async def admit(tx: TaskTx, current: Tree) -> Tree:
            _same(current, previous)
            saved = initial_progress(
                record["input"], key, attempts=1, restarts=current.get("restarts", 0)
            )
            (await tx.doc(PROGRESS_DOC)).update(cast(Tree, saved.thaw()))
            return {"status": "running", "checkpoint": execute}

        await runtime.commit(admit)
        # This fresh acknowledged continuation may execute unsafe exactly once.
        await self.run(
            record,
            runtime,
            context,
            execute,
            model.call,
            registration,
            fresh=True,
            hooks=hooks,
        )

    async def _reject(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        record: Tree,
        key: str,
        hooks: HookRunner | None,
        call: Any,
        outcome: ToolExecutionOutcome,
        code: str,
        arguments: Callable[[], object],
        final: Tree | None = None,
        reported: Sequence[Tree] = (),
    ) -> None:
        """Store an error result the Harness decided, after afterTool: in the
        call phase, or, with the intent ``final``, for a call that parked
        and what it ``reported``.

        ``outcome`` carries the Harness's message as its text. The stored
        result has no output and the message as one coded ``error``
        diagnostic (Pi ``harnessError``, DE24e2d), which stays while every
        hook leaves it an error: native hooks cannot change diagnostics, and
        a hook that made a success dropped it (a later error is the hook's
        own). A nested call's output also records the diagnostic as its
        ``rejection`` while it applies, for a calling script (DE37b).
        """
        diagnostic = harness_error_diagnostic(code, outcome.result.content.value)
        cause = _cause(diagnostic) if is_nested(record) else None
        empty = replace(outcome.result, content=ProductContent(""))
        outcome, output = await after_tool(
            hooks,
            call,
            arguments,
            replace(outcome, result=empty),
            code,
            lambda value, erred: native_tool_output(
                value,
                datetime.now(timezone.utc),
                diagnostics=[*reported, *([diagnostic] if erred else [])] or None,
                rejection=cause if erred else None,
            ),
            message=diagnostic["message"],
        )
        await self.receive(
            runtime, previous, final, record["input"], key, outcome, output=output
        )

    async def refuse_intended(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        record: Tree,
        hooks: HookRunner | None,
        call: Any,
        code: str,
        text: str,
        reported: Sequence[Tree] = (),
    ) -> None:
        """End a call whose intent is stored with the Harness's error."""
        final = previous["intent"]
        await self._reject(
            runtime,
            previous,
            record,
            final["key"],
            hooks,
            call,
            ToolExecutionOutcome(ToolExecutor({}).error_result(call, text)),
            code,
            stored_arguments(final["arguments"]),
            final,
            reported,
        )

    async def execute(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        from .tool_recovery import classify, counter

        previous = checkpoint(record["state"]["checkpoint"])
        replay = []
        # An interrupted call's result, built after the hooks and stored in
        # a second commit, so they run before the commit that consumes them.
        ending: list[Any] = []
        left: list[bool] = []
        # Checked when the phase starts, before any replay decision (R15-2b).
        sampled = runtime.restart_ending(record)
        limited = sampled is not None
        salvage = sampled != "end"
        hooks = await self._hooks(runtime, context)
        self._parent(hooks, record)

        nested, woken = is_nested(record), "wake" in previous
        # What a replay runs: the registration the call resolves to now.
        resolved: list[_Registration | None] = []

        async def recover(tx: TaskTx, current: Tree) -> Tree | None:
            _same(current, previous)
            model = await (tx.nested_tool_call() if nested else tx.model_tool_call())
            await self._current_catalog(tx, current, previous, model)
            saved_doc = await tx.doc(RECEIPT_DOC)
            raw_saved = saved_doc.snapshot().thaw()
            retained = (
                (await tx.doc(PROGRESS_DOC)).snapshot().thaw()
                if type(raw_saved) is dict and not raw_saved
                else {}
            )
            if type(raw_saved) is dict and not raw_saved and "restarts" in current:
                counter(current["restarts"])
            support, registration = current_support(
                self, hooks.agent, model.call.tool_name, nested=nested
            )
            resolved[:] = [registration]
            _resolved(runtime, registration)
            try:
                decision = classify(
                    current,
                    model.call,
                    None if nested else model.snapshot,
                    support,
                    raw_saved,
                    retained,
                    None
                    if self.catalog is None or nested
                    else self.catalog.row(model.call.tool_name),
                )
            except (ValueError, TypeError, KeyError, IndexError):
                # Invalid receipt/progress is a hold, never permission to
                # synthesize a replacement or to retry an effect.
                return _held(previous)
            # At the restart limit a call that would run again or end
            # interrupted ends with a restart_limit error result instead; a
            # valid receipt still wins unchanged.
            cut_off = limited and decision.disposition in ("replay", "interrupted")
            if decision.disposition == "replay" and not cut_off:
                # A woken call recorded the revision it runs again as (B31).
                if not woken:
                    self._covered()
                replay.append(model.call)
                return None
            final = previous["intent"]
            # A call that ends without running again first ends the nested
            # calls it left; an unsafe caller's are abandoned (DE24c).
            if model.has_descendants and (cut_off or _ends_interrupted(decision)):
                held = await _end_below(tx, current, previous, left)
                if held is not None or left:
                    return held
            if decision.disposition == "interrupted" or cut_off:
                assert decision.retained is not None
                result = (
                    model.call,
                    cast(Tree, decision.retained.thaw()),
                    decision.restarts,
                    cut_off,
                )
                if salvage and (hooks.has("afterTool") or "wake" in previous):
                    # Built after the hooks, in a second commit.
                    ending.append(result)
                    return None
                saved = _interrupted_receipt(
                    previous, current["input"], *result, pi_limits(registration)
                )
                saved_doc.update(saved)
            # A valid existing receipt is the first winner. No payload rewrite.
            return {
                "status": "running",
                "checkpoint": {"phase": "settle", "version": 1, "key": final["key"]},
            }

        await _decided(runtime, recover, left)
        await self._recovered(
            runtime,
            context,
            record,
            previous,
            ending,
            replay,
            salvage,
            hooks,
            resolved[0] if resolved else None,
        )

    async def _current_catalog(
        self, tx: TaskTx, current: Tree, previous: Tree, model: Any
    ) -> None:
        """The product catalog admits this model-issued call's recovery."""
        if self.catalog is None or is_nested(current):
            return
        actual = (await tx.doc(HEADER)).snapshot().thaw()
        self.catalog.next_snapshot(actual, current["conversationId"], model.snapshot)
        self.catalog.validate_intent(
            previous["intent"], model.call.tool_name, woken="wake" in previous
        )

    def _covered(self) -> None:
        if self.catalog is not None and not self.catalog.covers:
            refuse()

    async def _recovered(
        self,
        runtime: TaskRuntime,
        context: TaskContext,
        record: Tree,
        previous: Tree,
        ending: list[Any],
        replay: list[Any],
        salvage: bool,
        hooks: HookRunner,
        registration: _Registration | None,
    ) -> None:
        """Store an interrupted result, or run the call again, after recovery."""
        for call, retained, restarts, cut_off in ending:
            # A woken run may have restarted outside work nothing collects.
            await cancel_parked(self, runtime, hooks.agent, record, call)
            await self._interrupted(
                runtime,
                previous,
                record,
                call,
                retained,
                restarts,
                cut_off,
                hooks if salvage else None,
                pi_limits(registration),
            )
        for call in replay:
            # A replay decision needs the resolved registration (classify).
            assert registration is not None
            await self.run(
                record,
                runtime,
                context,
                previous,
                call,
                registration,
                hooks=hooks,
            )

    async def _interrupted(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        record: Tree,
        call: Any,
        retained: Tree,
        restarts: int | None,
        cut_off: bool,
        hooks: HookRunner | None,
        limits: Tree | None = None,
    ) -> None:
        """Store an interrupted call's error result after afterTool.

        Past the restart limit (``hooks`` is ``None``) the hooks may be what
        cuts the task off, so they do not run (Pi ``salvageable``).
        """
        final = previous["intent"]
        saved = await _interrupted_receipt_after(
            previous, record["input"], call, retained, restarts, cut_off, hooks, limits
        )

        async def store(tx: TaskTx, current: Tree) -> Tree:
            _same(current, previous)
            document = await tx.doc(RECEIPT_DOC)
            if document.snapshot().thaw():
                refuse()  # A committed receipt is the first winner.
            document.update(saved)
            return {
                "status": "running",
                "checkpoint": {"phase": "settle", "version": 1, "key": final["key"]},
            }

        await runtime.commit(store)

    async def run(
        self,
        record: Tree,
        runtime: TaskRuntime,
        context: TaskContext,
        previous: Tree,
        call: Any,
        registration: _Registration,
        *,
        fresh: bool = False,
        hooks: HookRunner | None = None,
    ) -> None:
        """Run the tool and store its result, or let its call sleep."""
        if "wake" in previous:
            await adopt(runtime)
        try:
            await self._run(
                record,
                runtime,
                context,
                previous,
                call,
                registration,
                fresh=fresh,
                hooks=hooks,
            )
        except ToolParked as parked:
            started = first_started(previous, record, fresh)
            if started is not None:
                parked.started = started
            invalid = await park_call(runtime, previous, parked)
            if invalid is None:
                return
            text = f"Tool {call.tool_name} returned an invalid park: {invalid}"
            reported = cast(Tree, parked.retained.thaw())["diagnostics"]
            await self.refuse_intended(
                runtime, previous, record, hooks, call, "invalid_park", text, reported
            )

    async def _run(
        self,
        record: Tree,
        runtime: TaskRuntime,
        context: TaskContext,
        previous: Tree,
        call: Any,
        registration: _Registration,
        *,
        fresh: bool,
        hooks: HookRunner | None,
    ) -> None:
        final = previous["intent"]
        started = first_started(previous, record, fresh)
        admitted: list[OwnedJson] = []
        withheld: list[frozenset[str]] = []
        # The port returned a valid result, not an argument refusal (DE37a).
        completed = False

        async def attempt(tx: TaskTx, current: Tree) -> None:
            _same(current, previous)
            withheld.append(await withheld_names(tx._tx, current))
            document = await tx.doc(PROGRESS_DOC)
            raw = document.snapshot().thaw()
            old = cast(Tree, progress(raw).thaw()) if raw else None
            if fresh:
                if (
                    old is None
                    or old["call"] != record["input"]
                    or old["key"] != final["key"]
                ):
                    refuse()
                captured = progress(old)
            else:
                count = None if old is None else old["attempts"]
                captured = initial_progress(
                    record["input"],
                    final["key"],
                    attempts=None if count is None else count + 1,
                    restarts=current.get("restarts"),
                )
                captured = kept_progress(captured, old, previous)
                document.update(cast(Tree, captured.thaw()))
            admitted.append(captured)

        await runtime.commit(attempt)
        if context.signal.cancelled:
            return
        nested = nested_calls(
            runtime,
            call,
            callable_infos(self, None if hooks is None else hooks.agent),
            abandon=final["definition"]["replay"] != "safe",
            withheld=withheld[-1],
            explicit="wake" in previous,
        )
        try:
            executor = CommittedExecutor(
                MappingProxyType({call.tool_name: registration.port})
            )
            try:
                outcome, retained = await _transport(
                    executor,
                    call,
                    final["arguments"],
                    self.workspace,
                    final["key"],
                    context,
                    runtime,
                    previous,
                    admitted[0],
                    nested,
                    None if hooks is None else hooks.agent,
                    registration.limits,
                    caller="tools" if is_nested(record) else "model",
                )
            finally:
                # Calls a thread of the tool still has under way end first.
                await nested.join()
            if context.signal.cancelled:
                return
            reported = cast(Tree, retained.thaw())["diagnostics"]
            try:
                match_result(outcome.result, call)
                outcome = whole_span(outcome, started, runtime.now())
                outcome = without_unstorable(outcome)
                output = native_tool_output(
                    outcome, datetime.now(timezone.utc), diagnostics=reported
                )
            except (ValueError, TypeError, KeyError, IndexError):
                raise _ToolDomainFailure(
                    "invalid_result", retained, outcome.execution_seconds
                ) from None
            completed = not outcome.malformed_arguments
            # A nested call's argument refusal raised by its port records the
            # executor's text while the result stays an error (DE37b).
            refused = (
                _cause(
                    harness_error_diagnostic(
                        "invalid_arguments", outcome.result.content.value
                    )
                )
                if outcome.malformed_arguments and is_nested(record)
                else None
            )
            outcome, output = await after_tool(
                hooks,
                call,
                stored_arguments(final["arguments"]),
                outcome,
                None,
                lambda value, erred: native_tool_output(
                    value,
                    datetime.now(timezone.utc),
                    diagnostics=reported,
                    rejection=refused if erred else None,
                ),
            )
            outcome, output = _structured(
                runtime, record, registration, outcome, output, reported, hooks
            )
        except _ToolDomainFailure as error:
            retained = error.retained
            category = error.category
            tree = cast(Tree, retained.thaw())
            result = executor.error_result(call, tree["output"])
            outcome = ToolExecutionOutcome(
                replace(result, details=detail_value(tree["details"])),
                execution_seconds=error.seconds,
            )
            outcome = whole_span(outcome, started, runtime.now())
            # Under Pi's limits the window says what it dropped (DE33f),
            # while the hooks keep it.
            limits = registration.limits
            outcome, output = await after_tool(
                hooks,
                call,
                stored_arguments(final["arguments"]),
                outcome,
                None,
                lambda value, _erred: native_tool_output(
                    value,
                    datetime.now(timezone.utc),
                    diagnostics=[
                        *tree["diagnostics"],
                        *slot_truncation(
                            limits, tree, value.result.content.value == tree["output"]
                        ),
                    ],
                    failure=category,
                ),
            )
            outcome, output = _structured(
                runtime,
                record,
                registration,
                outcome,
                output,
                [
                    *tree["diagnostics"],
                    *slot_truncation(
                        limits, tree, outcome.result.content.value == tree["output"]
                    ),
                ],
                hooks,
                failure=category,
            )
        except ProgressEnded:
            if context.signal.cancelled:
                return
            # No handled failure permission follows from lost reporting/commit authority.
            await self.block(
                runtime, previous, final, "invalid_result", record["input"]
            )
            return
        await self.receive(
            runtime,
            previous,
            final,
            record["input"],
            final["key"],
            outcome,
            output=output,
            on_receipt=registration.on_receipt,
            completed=completed,
        )

    async def receive(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        final: Tree | None,
        call_input: Tree,
        key: str,
        outcome: ToolExecutionOutcome,
        *,
        output: Tree | None = None,
        on_receipt: Callable[[TaskTx, bool], Awaitable[None]] | None = None,
        completed: bool = False,
    ) -> None:
        saved = {
            "version": 1 if output is None else output["version"],
            "intent": final,
            "call": call_input,
            "key": key,
            "nativeToolOutput": output
            if output is not None
            else native_tool_output(outcome, datetime.now(timezone.utc)),
        }
        receipt(saved)

        async def received(tx: TaskTx, current: Tree) -> Tree:
            _same(current, previous)
            output = await tx.doc(RECEIPT_DOC)
            if output.snapshot().thaw():
                refuse()  # A committed receipt is the first winner, never overwritten.
            output.update(saved)
            if on_receipt is not None:
                await on_receipt(tx, completed)
            return {
                "status": "running",
                "checkpoint": {"phase": "settle", "version": 1, "key": key},
            }

        await runtime.commit(received)

    async def settle(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        previous = checkpoint(record["state"]["checkpoint"])

        nested = is_nested(record)
        await end_left_behind(runtime)
        subject = await self.subject(record, runtime) if nested else None

        async def settled(tx: TaskTx, current: Tree) -> Tree:
            _same(current, previous)
            if REFERENCE in current.get("memos", {}) or "failure" in previous:
                from .verified_settlement import settle

                return await settle(tx, current)
            model = await (tx.nested_tool_call() if nested else tx.model_tool_call())
            raw = (await tx.doc(RECEIPT_DOC)).snapshot().thaw()
            try:
                saved, outcome = receipt(raw)
                if saved["call"] != record["input"] or saved["key"] != previous["key"]:
                    refuse()
                called = model.call
                if nested:
                    # The settle checkpoint has no intent to name the tool.
                    name = result_name(record["input"], outcome.result.tool_name)
                    called = replace(called, tool_name=name)
                match_result(outcome.result, called)
            except (ValueError, TypeError, KeyError, IndexError):
                return {
                    "status": "pending",
                    "checkpoint": {
                        "phase": "blocked",
                        "version": 1,
                        "intent": None,
                        "reason": "incompatible",
                        "call": record["input"],
                    },
                }
            full = saved["nativeToolOutput"]
            # Nested calls an earlier attempt made and this one did not make
            # again end before their caller (Pi ``settle``, DE24c).
            if not await end_nested(tx, current, restart=False, settling=True):
                refuse()
            result = (
                await _store_nested(tx, current, saved, subject)
                if nested
                else await _append_saved(tx, saved, outcome)
            )
            terminal: Tree = {
                "status": "terminal",
                "outcome": {"status": "completed", "result": result},
            }
            if full["version"] == 2 and full["ending"] in ("failed", "interrupted"):
                terminal["outcome"].update(status="failed", error=ending_error(full))
                if full["ending"] == "interrupted":
                    # The receipt holds the recovery's decision: its reason
                    # and restart count (the row's count is gone by now).
                    from .scheduler_reports import interrupted

                    recovery = full["recovery"]
                    text = ending_text(full)
                    interrupted(
                        tx, runtime, text, recovery["reason"], recovery["restarts"]
                    )
            return terminal

        await runtime.commit(settled)

    async def subject(self, record: Tree, runtime: TaskRuntime) -> Tree | None:
        """What this nested call acted on, as its tool's ``subject()`` says
        (Pi 1.11): from the recorded intent, off the line, with what a saved
        receipt says it came to, also when an abort settles it. ``None``
        before an intent, for a tool without ``subject`` or one that no
        longer resolves: the call settles regardless."""
        frame = checkpoint(record["state"]["checkpoint"])
        found: list[Tree] = []

        async def read(tx: TaskTx, current: Tree) -> None:
            _same(current, frame)
            found.append((await tx.doc(RECEIPT_DOC)).snapshot().thaw())

        name = called_name(record)
        if input_namespace(record["input"]) is not None and frame.get("intent") is None:
            await runtime.commit(read)
            name = _receipt_name(found[0]) or name
        source = scheduler_source(runtime)
        agent = None
        try:
            if not self._may_have_subject(source, name):
                return None  # most tools: nothing to read
            agent = await phase_agent(source, runtime)
            registration = resolve(self, agent, name, nested=True)
        except Exception:  # noqa: BLE001 - the call settles regardless
            return None
        if not isinstance(registration, _Registration):
            return None
        if not found:
            await runtime.commit(read)
        try:
            arguments, outcome = _subject_inputs(frame.get("intent"), found[0])
        except (ValueError, TypeError, KeyError, IndexError):
            return None  # the settling commit judges an unreadable receipt
        if arguments is None:
            return None
        return call_subject(runtime, registration, agent, arguments, outcome)

    def _may_have_subject(self, source: AgentSource | None, name: str) -> bool:
        """Whether a registration called ``name`` declares ``subject``, or an
        extension wraps the tool and may add one."""
        if source is None:
            return _declares_subject(self.registrations.get(name))
        snapshot = source.registry.snapshot()
        key = identity(name)
        return any(
            type(wrap) is WrapTool and identity(wrap.tool) == key
            for extension in snapshot.installed()
            for wrap in extension.wraps
        ) or any(
            _declares_subject(tool.registration or self.registrations.get(name))
            for _, tool in snapshot.tools()
            if identity(tool.name) == key
        )

    async def end_cut_off(
        self,
        record: Tree,
        runtime: TaskRuntime,
        previous: Tree,
        call: Any,
        hooks: HookRunner,
        salvage: bool,
    ) -> None:
        """End a call phase cut off at the restart limit with an error result.

        No intent exists yet, so the result has no retained output; the tool is
        neither resolved nor validated (Pi durable 1.5 ``endCutOff``).
        """
        from .tool_recovery import counter

        key = await runtime.memo("pi.tool.call-key", "pipy-tool-" + uuid4().hex)
        if type(key) is not str:
            refuse()
        result = ToolExecutor({}).error_result(call, "")
        outcome = ToolExecutionOutcome(result, execution_seconds=None)
        restarts = counter(record["restarts"])
        # Past the limit the hooks may be what cuts the task off (Pi).
        outcome, output = await after_tool(
            hooks if salvage else None,
            call,
            raw_arguments(call),
            outcome,
            "restart_limit",
            lambda value, _erred: native_tool_output(
                value,
                datetime.now(timezone.utc),
                diagnostics=[],
                interrupted={
                    "reason": "restart_limit",
                    "attempts": None,
                    "restarts": restarts,
                },
            ),
        )
        await self.receive(
            runtime, previous, None, record["input"], key, outcome, output=output
        )

    async def block(
        self,
        runtime: TaskRuntime,
        previous: Tree,
        final: Tree | None,
        reason: str,
        call_input: Tree,
    ) -> None:
        blocked = {"phase": "blocked", "version": 1, "intent": final, "reason": reason}
        if final is None:
            blocked["call"] = call_input
        checkpoint(blocked)

        def blocked_state(tx: TaskTx, current: Tree) -> Tree:
            _same(current, previous)
            return {"status": "pending", "checkpoint": blocked}

        await runtime.commit(blocked_state)


def _held(previous: Tree) -> Tree:
    """The hold of a call recovery cannot decide on."""
    return {
        "status": "pending",
        "checkpoint": {
            "phase": "blocked",
            "version": 1,
            "intent": previous["intent"],
            "reason": "incompatible",
        },
    }


async def _decided(runtime: TaskRuntime, recover: Any, left: list[bool]) -> None:
    """Commit the recovery, again after the calls in its way cleaned up."""
    await runtime.commit(recover)
    while left:
        left.clear()
        await end_left_behind(runtime)
        await runtime.commit(recover)


async def _end_below(
    tx: TaskTx, current: Tree, previous: Tree, left: list[bool]
) -> Tree | None:
    """End the nested calls an interrupted call leaves, or say in ``left``
    that some slept: they clean up first, then recovery decides again. The
    hold when it owns other work."""
    if await slept_below(tx._tx, current["id"]):
        left.append(True)
        return None
    return None if await end_nested(tx, current, restart=True) else _held(previous)


def _ends_interrupted(decision: Any) -> bool:
    """Whether recovery ends the call interrupted, now or by its receipt."""
    if decision.disposition == "interrupted":
        return True
    saved = None if decision.saved is None else cast(Tree, decision.saved.thaw())
    return (
        saved is not None and saved["nativeToolOutput"].get("ending") == "interrupted"
    )


def _cause(diagnostic: Tree) -> Tree:
    """A Harness diagnostic as a stored output's ``rejection`` (DE37b)."""
    return {"code": diagnostic["code"], "message": diagnostic["message"]}


def _structured(
    runtime: TaskRuntime,
    record: Tree,
    registration: _Registration,
    outcome: ToolExecutionOutcome,
    output: Tree,
    reported: list[Tree],
    hooks: Any = None,
    *,
    failure: str | None = None,
) -> tuple[ToolExecutionOutcome, Tree]:
    """An executed call's result after its hooks, with its structured output
    checked against the tool's schema (Pi ``finalResult``, DE24d)."""
    descriptor = cast(Tree, registration.descriptor.thaw())
    checked, harness, broken = final(
        registration.port.definition.name,
        descriptor["output_schema"],
        outcome,
        reported,
        nested=is_nested(record),
        limits=registration.limits,
    )
    if broken is not None:
        # The model never reads structured output, so a model-issued call
        # stands; the host learns of the broken tool (Pi reports it).
        # Pi names the extension whose tool it resolved to, when known.
        from .agent import tool_extension

        agent = None if hooks is None else hooks.agent
        name = registration.port.definition.name
        extension = None if agent is None else tool_extension(agent, name)
        runtime.report(
            StructuredOutputBroken(broken), ReportFrom("extension", extension=extension)
        )
    if not is_nested(record):
        checked = without_unread(checked)
    if checked is outcome and not harness and registration.limits is None:
        return outcome, output
    return checked, native_tool_output(
        checked,
        datetime.now(timezone.utc),
        diagnostics=[*reported, *harness],
        failure=failure,
        limits=registration.limits,
        # Kept while the result stays an error (DE37b).
        rejection=output.get("rejection") if checked.result.is_error else None,
    )


def _interrupted_outcome(
    call: Any,
    retained: Tree,
    restarts: int | None,
    cut_off: bool,
    limits: Tree | None = None,
) -> tuple[ToolExecutionOutcome, str, Any]:
    """An interrupted call's error result, its code and its output builder."""
    result = ToolExecutor({}).error_result(call, retained["output"])
    outcome = ToolExecutionOutcome(
        replace(result, details=detail_value(retained["details"])),
        execution_seconds=None,
    )
    reason = "restart_limit" if cut_off else "interrupted"

    def build(value: ToolExecutionOutcome, _erred: bool = True) -> Tree:
        return native_tool_output(
            value,
            datetime.now(timezone.utc),
            diagnostics=[
                *retained["diagnostics"],
                *harness_result_diagnostics(
                    limits,
                    retained,
                    value.result.content == outcome.result.content,
                    value.result.content.value,
                ),
            ],
            interrupted={
                "reason": reason,
                "attempts": retained["attempts"],
                "restarts": restarts,
            },
            # Pi's limits bound the retained window by Pi's rule (DE33f).
            limits=limits,
        )

    return outcome, reason, build


def _saved(previous: Tree, call_input: Tree, output: Tree) -> Tree:
    final = previous["intent"]
    saved = {
        "version": 2,
        "intent": final,
        "call": call_input,
        "key": final["key"],
        "nativeToolOutput": output,
    }
    receipt(saved)
    return saved


def _interrupted_receipt(
    previous: Tree,
    call_input: Tree,
    call: Any,
    retained: Tree,
    restarts: int | None,
    cut_off: bool,
    limits: Tree | None = None,
) -> Tree:
    """The interrupted receipt without hooks, stored in the recovery commit."""
    outcome, _, build = _interrupted_outcome(call, retained, restarts, cut_off, limits)
    return _saved(previous, call_input, build(outcome))


async def _interrupted_receipt_after(
    previous: Tree,
    call_input: Tree,
    call: Any,
    retained: Tree,
    restarts: int | None,
    cut_off: bool,
    hooks: HookRunner | None,
    limits: Tree | None = None,
) -> Tree:
    """The interrupted receipt after the ``afterTool`` hooks."""
    outcome, reason, build = _interrupted_outcome(
        call, retained, restarts, cut_off, limits
    )
    _, output = await after_tool(
        hooks,
        call,
        stored_arguments(previous["intent"]["arguments"]),
        outcome,
        reason,
        build,
    )
    return _saved(previous, call_input, output)


def _safe(handler: Any) -> Any:
    async def invoke(record: Tree, runtime: TaskRuntime, context: TaskContext) -> None:
        try:
            if (
                REFERENCE in record.get("memos", {})
                and record["state"]["checkpoint"].get("phase") != "settle"
            ):
                refuse()
            await handler(record, runtime, context)
        except UnadaptedHook:
            # Names only host extensions and hooks: safe to persist.
            raise
        except Exception:  # noqa: BLE001 - faults are persisted and must be payload-free
            refuse()

    return invoke


async def _append_saved(tx: TaskTx, saved: Tree, outcome: ToolExecutionOutcome) -> Tree:
    full = saved["nativeToolOutput"]
    message = project_tool_output(full, outcome)
    draft = message_entry(message)
    draft["data"] = (
        {"nativeToolReceipt": saved}
        if saved["version"] == 2
        else {"nativeToolOutput": full, "call": saved["call"], "key": saved["key"]}
    )
    entry = await tx.append_entry(draft)
    if message.usage is not None:
        # Pi ``appendToolResult``: the execution's own spend is charged to
        # ``pi.usage.tools`` under the tool's name in the result's commit.
        ledger = await tx.doc(USAGE_DOC)
        add_usage(ledger, message.tool_name, usage_tree(message.usage), "tools")
    return {"kind": "model", "entryId": entry.id}


def _subject_inputs(
    intent: Tree | None, raw: Tree
) -> tuple[Tree | None, ToolOutcome | None]:
    """What ``subject()`` is asked with: the recorded arguments (``None``
    before an intent) and what a saved receipt says a completed call gave."""
    outcome = None
    if raw:
        saved, executed = receipt(raw)
        intent = saved["intent"]
        ending = saved["nativeToolOutput"].get("ending", "completed")
        if not (executed.result.is_error or ending != "completed"):
            outcome = ToolOutcome(
                executed.result.structured_content, executed.result.details
            )
    if intent is None:
        return None, outcome
    return cast(Tree, stored_arguments(intent["arguments"])()), outcome


def _receipt_name(raw: Tree) -> str | None:
    """The tool a saved receipt's call ran, ``None`` without one. A late
    tool's call may spell it otherwise, and past its intent only the receipt
    holds the name."""
    try:
        return cast(str, receipt(raw)[0]["intent"]["tool"])
    except (ValueError, TypeError, KeyError, IndexError):
        return None


def _declares_subject(registration: object) -> bool:
    port = getattr(registration, "port", None)
    own = port.port if type(port) is _RegistryPort else port
    return any(getattr(one, "subject", None) is not None for one in (registration, own))


async def _store_nested(
    tx: TaskTx, current: Tree, saved: Tree, subject: Tree | None = None
) -> Tree:
    """Write a nested call's result into its caller's document (Pi
    ``settle``). A caller ends its live nested calls before it settles
    (DE24c), so this refuses unless the caller still lists this task under
    the key without a result. The execution's spend, as the stored result
    holds it, is added to ``pi.usage.tools`` in the same commit under the
    name the call was made with (Pi ``settle``'s ``call.name``), never a
    name the stored result claims (DE38b4); the caller's own result never
    carries it."""
    value = current["input"]
    document = await tx._tx.doc(
        NESTED_CALL_DOC, task_id=value["parent"], key=value["key"], seed=None
    )
    state = cast(Tree, document.snapshot().thaw())
    if state.get("taskId") != current["id"] or "result" in state:
        refuse()
    document.update({"result": nested_result(current, saved, subject)})
    _, outcome = read_native_tool_output(saved["nativeToolOutput"])
    if outcome.result.usage is not None:
        ledger = await tx.doc(USAGE_DOC)
        add_usage(
            ledger,
            result_name(value, outcome.result.tool_name),
            usage_tree(outcome.result.usage),
            "tools",
        )
    return {"kind": "nested"}


def nested_calls(
    runtime: TaskRuntime,
    call: Any,
    callable: tuple[ToolInfo, ...],
    *,
    abandon: bool,
    withheld: frozenset[str] = frozenset(),
    explicit: bool = False,
) -> Any:
    """The running call's ``ToolContext.nested_tools`` (DE24b) listing
    ``callable`` (DE24e1) without the request's ``withheld`` tools (DE44ze);
    a caller that cannot rerun flags its calls ``abandonOnRestart``
    (DE25d)."""
    return bound(
        runtime,
        call.provider_correlation_id,
        callable,
        abandon=abandon,
        withheld=withheld,
        explicit=explicit,
    )


def _capture_tool(
    registrations: Mapping[str, ToolRegistration],
    *,
    workspace_root: Path,
    own: tuple[Extension[Any], ...] = (),
) -> _Tool:
    """Fixed current model-callable registry; live reload belongs to DE21/23."""
    if (
        type(registrations) not in (dict, MappingProxyType)
        or type(workspace_root) is not type(Path())
        or not workspace_root.is_absolute()
    ):
        refuse()
    try:
        owned = MappingProxyType(
            {name: _capture(name, raw) for name, raw in registrations.items()}
        )
        return _Tool(owned, workspace_root, own=own)
    except (TypeError, ValueError):
        refuse()


def _tool_definition(driver: _Tool) -> Task[Any, Any, Any]:
    return define_task(
        TOOL_NAME,
        TOOL_VERSION,
        _initial,
        {
            "call": _safe(driver.call),
            "execute": _safe(driver.execute),
            "parked": _safe(partial(resume_parked, driver)),
            "settle": _safe(driver.settle),
        },
        driver.abort,
        support=driver.support(),
        migrate=migrate_tool,
    )


def define_tool_task(
    registrations: Mapping[str, ToolRegistration],
    *,
    workspace_root: Path,
) -> Task[Any, Any, Any]:
    """Fixed current model-callable registry without a product catalog binding.

    On a scheduler with an agent source the conversation's agent selects
    ``beforeTool``/``afterTool`` hooks (DE22b, DE23b).
    """
    return _tool_definition(_capture_tool(registrations, workspace_root=workspace_root))
