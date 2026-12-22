"""Ordinary SDK sessions under the durable session policy (DE44c).

``create_product_session`` and ``open_product_session`` decide once, through
the DE44a selector, which executor their lifetime runs on. Under the durable
policy a new session without a tree is an ephemeral product session on
Memory; an existing durable store opens durably under either policy. This
module adapts the blocking durable facade (``DurableSyncSession``) to the
ordinary ``ProductSession`` contract: ``submit`` admits one input and drives
the product until it settles, returning a ``CodingSessionResultSnapshot``;
``snapshot`` reads the committed view (after a migrated store's imported
coding history, DE44j); the observer receives each committed
fact's ``AgentEvent`` values once (``CommittedEventProjection``); ``close``
releases the store.

Tools (DE44i): ``tools=None`` binds the built-in tools, a mapping of
``ToolRegistration`` values binds those (``{}``: none). Every session this
binding creates stores the ordinary loop's tool stops (``tool_stops``), so
its runs stop after the ordinary tool budget and on the third malformed
call in a row, also when another opener drives them; a store with tools
but without the stops (the explicit SDK's) refuses ``tools``.

Extensions and MCP (DE44l): the session binds the tools of the extensions
the ordinary SDK activates (the global ones, with ``resources``' extension
options) and, with ``mcp``, of the MCP servers it starts, through the
explicit durable host's adapters (``ordinary_catalog``); the selection is
the ordinary one (``defaultTools`` with ``tools=None``). With ``codemode``
(``CodemodeOptions``) durable code mode is installed where the ordinary
SDK registers its code mode (DE38c1, ``codemode.mode`` ``"only"``
refuses). The host is closed with the session.

What the durable product cannot bind yet is refused by name before any
effect (:class:`DurableOrdinaryUnsupported`), never approximated: a live
``ProviderPort`` (durable recovery reconstructs the provider from a
``DurableProviderProfile``), plain tool ports (they carry no recovery
identity), tool search, extension hooks, an extension command
and file references in a prompt. Limits are listed in the DE44 work order.

Settings and resources (DE44m): ``settings`` and every ``resources``
option are the ordinary SDK's; :class:`OrdinaryStart` composes the start
(system prompt, tool budget, the skills and prompt templates a ``/name``
prompt expands into) and stores its prompt and budget when a store opens,
as Pi's ``configure`` stores ``instructions`` and ``maxTurns``.
Session transitions (fork, clone, new session, switch, DE44a2) keep the
lifetime's tool registrations; a fork or clone child copies its parent's
tool stops.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import dataclasses
import threading
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Never

from pipy_harness.adapters.native import CodingSessionAdapter
from pipy_harness.durable_product_api import ModelSwitch, ToolCatalogNotBound
from pipy_harness.durable_sync_api import (
    DurableSyncSession,
    create_memory_sync_session,
    open_durable_sync_session,
)
from pipy_harness.native.agent import AgentEventSink, ProductContent
from pipy_harness.native.agent.content import ImageContent
from pipy_harness.native.agent.events import (
    AgentEvent,
    AgentRunSettled,
    AgentRunStarted,
)
from pipy_harness.native.agent.messages import (
    AgentSystemMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.results import AgentFailure
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.durable import event_projection
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.event_projection import (
    CommittedEventProjection,
    ProjectedEvent,
)
from pipy_harness.native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
)
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
)
from pipy_harness.native.file_references import (
    parse_file_references,
    resolve_file_references,
)
from pipy_harness.native.image_attachment import (
    parse_image_references,
    resolve_image_attachments,
)
from pipy_harness.native.repl.session_transition import ProductSessionTransitionResult
from pipy_harness.native.session_selection import Selection
from pipy_harness.native.settings import SettingsManager
from pipy_harness.native.workspace_context import (
    default_workspace_instruction_loader,
    empty_workspace_instruction_loader,
)
from pipy_harness.ordinary_catalog import CatalogChange, OrdinaryCatalog
from pipy_harness.ordinary_session_transition import (
    CLOSE_FAILED,
    Operation,
    prepare_transition,
    release_source,
)
from pipy_harness.product_api import ProductSession

if TYPE_CHECKING:
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.resources import WorkspaceResources
    from pipy_harness.native.session_tree import NativeSessionTree
    from pipy_harness.ordinary_events import OrdinaryEvents
    from pipy_harness.ordinary_hooks import OrdinaryHooks

_CREATE = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
_OPEN = "a durable store always opens durably"
STORE_TOOLS = (
    "a store the explicit durable SDK created with tools has no ordinary "
    "tool stops and keeps its catalog: open it with the durable SDK"
)


class DurableOrdinaryUnsupported(ValueError):
    """A capability a durable ordinary session cannot bind yet.

    ``capability`` names it; the message names the supported next action.
    Raised before any provider call, tool effect or store write.
    """

    def __init__(self, capability: str, next_action: str) -> None:
        super().__init__(
            f"{capability} is not supported by a durable ordinary session yet; "
            f"{next_action}"
        )
        self.capability = capability
        self.next_action = next_action


def _refuse(capability: str, action: str, suffix: str) -> Never:
    raise DurableOrdinaryUnsupported(capability, f"{action}, {suffix}")


def durable_arguments(
    *,
    provider: object,
    tools: object,
    settings: object,
    resources: object,
    codemode: object,
    tool_search: object,
    mcp: object,
    opening: bool,
) -> tuple[DurableProviderProfile, Mapping[str, ToolRegistration] | None]:
    """The profile and the tool registrations (``None``: the built-in
    tools), or a refusal by capability name. ``resources`` may carry
    extension options and ``mcp`` an ``McpOptions`` (DE44l); ``settings``
    is a ``SettingsManager`` and ``resources`` any ``RuntimeResourceOptions``
    (DE44m)."""
    from pipy_harness.native.resource_loading import RuntimeResourceOptions

    suffix = _OPEN if opening else _CREATE
    if type(provider) is not DurableProviderProfile:
        _refuse(
            "provider",
            "pass a DurableProviderProfile as provider (durable recovery "
            "reconstructs the provider; a live ProviderPort cannot be)",
            suffix,
        )
    if tools is not None and (
        not isinstance(tools, Mapping)
        or any(type(value) is not ToolRegistration for value in tools.values())
    ):
        _refuse(
            "tools",
            "pass tools=None for the built-in tools or ToolRegistration "
            "values (a plain tool port carries no recovery identity)",
            suffix,
        )
    if settings is not None and not isinstance(settings, SettingsManager):
        raise TypeError("settings must be a SettingsManager or None")
    if resources is not None and not isinstance(resources, RuntimeResourceOptions):
        raise TypeError("resources must be RuntimeResourceOptions or None")
    from pipy_harness.native.session_builtins import CodemodeOptions

    if codemode is not None and not isinstance(codemode, CodemodeOptions):
        raise TypeError("codemode must be CodemodeOptions or None")
    if tool_search is not False:
        _refuse("tool_search", "omit tool_search", suffix)
    from pipy_harness.native.mcp.options import McpOptions

    if mcp is not None and not isinstance(mcp, McpOptions):
        raise TypeError("mcp must be McpOptions or None")
    return provider, None if tools is None else dict(tools)


def sdk_catalog(
    workspace: Path,
    tools: Mapping[str, ToolRegistration] | None,
    resources: object,
    mcp: object,
    suffix: str,
    settings: SettingsManager | None = None,
    codemode: object = None,
) -> OrdinaryCatalog:
    """The ordinary SDK's catalog (DE44l): the built-in registrations as
    given (``None``: the production tools under ``defaultTools``), the
    extensions the ordinary SDK activates under ``settings`` (without them
    the global ones; the project is untrusted, DE44m), with ``mcp`` its
    MCP servers and with ``codemode`` (``CodemodeOptions``) durable code
    mode where the ordinary SDK registers its code mode (DE38c1). The
    scripts' ``models`` never get the profile's runtime key: the profile's
    endpoint is the caller's, the scripts resolve theirs from the catalog."""
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.session_builtins import CodemodeOptions
    from pipy_harness.native.tool_capabilities import ToolFilterOptions
    from pipy_harness.ordinary_catalog import bind_catalog

    options = (
        resources
        if isinstance(resources, RuntimeResourceOptions)
        else RuntimeResourceOptions.empty()
    )
    from pipy_harness.native.mcp.options import McpOptions

    if settings is None:
        settings = SettingsManager.for_workspace(workspace, project_trusted=False)
    catalog = bind_catalog(
        workspace,
        settings,
        ToolFilterOptions.empty(),
        options,
        suffix,
        builtins=tools,
        # The ordinary SDK starts MCP only when asked, whatever the
        # ``extensions`` settings say; ``no_mcp`` still turns it off.
        mcp=mcp is not None and not options.no_mcp,
        mcp_options=mcp if isinstance(mcp, McpOptions) else None,
        offer_tool_search=False,
        codemode=codemode if isinstance(codemode, CodemodeOptions) else None,
    )
    catalog.settings = settings
    return catalog


@dataclasses.dataclass(frozen=True)
class OrdinaryInput:
    """What one ordinary prompt admits (DE44m, DE44t): the ``text`` the
    session stores, the ``@image:`` images stored after it (DE44n/o) and,
    when an ``@path`` reference loaded, ``provider_text``: the text with its
    bounded excerpts, which every request of the input's run sends instead
    (stored privately with the submission, never shown). ``mark``: where an
    extension route took it (``NextTurnMessages.intake``, DE44zi), for its
    run's retained handoff."""

    text: str
    images: tuple[ImageContent, ...] = ()
    provider_text: str | None = None
    mark: int | None = None

    @property
    def content(self) -> str | AgentUserMessage:
        """The stored input: the text, or a user message with its images;
        text the product refuses refuses ``invalid_request`` here too."""
        if not self.images:
            return self.text
        try:
            return AgentUserMessage(ProductContent(self.text), self.images)
        except (TypeError, ValueError):
            raise DurableProductError("invalid_request") from None


def resolve_references(
    content: str, workspace: Path, diagnostic: Callable[[str], None] | None
) -> OrdinaryInput:
    """``content``'s ``@path`` and ``@image:`` references as the ordinary loop
    resolves an accepted prompt's (``CodingAcceptedInputPreparer``): the same
    resolvers under the same limits, the same diagnostic lines in the same
    order (a missing or unreadable file is skipped with its line), the
    excerpts as the provider text and the loaded images (DE44t)."""
    files = resolve_file_references(content, workspace_root=workspace)
    images = resolve_image_attachments(content, workspace_root=workspace)
    if diagnostic is not None:
        for line in (*files.diagnostics(), *images.diagnostics()):
            diagnostic(line)
    return OrdinaryInput(
        content,
        tuple(
            ImageContent(attachment.data_base64, attachment.media_type)
            for attachment in images.attachments()
        ),
        files.augmented_prompt(content) if files.used else None,
    )


def ordinary_resources(
    workspace: Path,
    settings: SettingsManager | None,
    options: RuntimeResourceOptions | None,
) -> WorkspaceResources:
    """The skills, prompt templates and custom commands the ordinary session
    discovers (``wiring``: package resources, the explicit paths, the
    defaults, the settings' enablement) and its theme registry (DE44m)."""
    from pipy_harness.native.package_runtime import compose_package_runtime
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.resources import WorkspaceResources

    options = options or RuntimeResourceOptions.empty()
    settings = settings or SettingsManager.for_workspace(
        workspace, project_trusted=False
    )
    package_roots = compose_package_runtime(
        settings,
        workspace,
        include_package_themes=not options.no_themes,
        explicit_theme_paths=options.theme_paths,
    )
    return WorkspaceResources.discover(
        workspace,
        package_roots=package_roots,
        explicit_skill_paths=options.skill_paths,
        explicit_prompt_template_paths=options.prompt_template_paths,
        include_skills_defaults=not options.no_skills,
        include_prompt_template_defaults=not options.no_prompt_templates,
        include_workspace_defaults=settings.project_trusted,
    ).with_enablement(
        skills_patterns=settings.get_skills_patterns(),
        prompts_patterns=settings.get_prompts_patterns(),
        enable_skill_commands=settings.get_enable_skill_commands(),
    )


def expand_prompt(
    content: str,
    resources: WorkspaceResources,
    commands: frozenset[str],
    suffix: str,
    diagnostic: Callable[[str], None] | None = None,
    hooks: OrdinaryHooks | None = None,
    *,
    workspace: Path,
    mcp: Callable[[str], bool] | None = None,
) -> OrdinaryInput | None:
    """The input an ordinary prompt admits (DE44m), as Pi's ``prompt`` and the
    ordinary automation modes resolve it (``dispatch_prompt``), ``None`` when
    it admits nothing. A ``/name`` naming an extension command runs it
    (DE44v, ``hooks``; its failure goes to ``diagnostic`` as the ordinary
    prompt mode reports it) and admits nothing; one ``hooks`` does not run
    (``/mcp``) refuses ``commands`` unless ``mcp`` ran it (DE44za). Then the
    ``input`` hooks see the typed
    text: one may change it or handle it (nothing is admitted). A skill
    command, prompt template or custom command in their text is expanded and
    its expansion is the input (the ordinary resource turn stores it as the
    user message and reads no reference in it); every other text, an unknown
    ``/name`` included, is the input as it stands with its references
    resolved (``resolve_references``, DE44t) from the hooks' text, as the
    ordinary loop resolves them after its ``input`` hooks. A resource's
    message and the references' lines go to ``diagnostic``."""
    from pipy_harness.native.resources import dispatch_resource_command

    if content.startswith("/") and _command(
        content, commands, suffix, diagnostic, hooks, mcp
    ):
        return None
    mark = None
    if hooks is not None:
        mark = hooks.intake()
        hooked = hooks.input(content)
        if hooked is None:
            return None
        content = hooked
    if content.startswith("/"):
        resource = dispatch_resource_command(content, resources, prompt=True)
        if resource is not None:
            if resource.message and diagnostic is not None:
                diagnostic(resource.message)
            if resource.is_run:
                return OrdinaryInput(resource.provider_text or "", mark=mark)
    admitted = resolve_references(content, workspace, diagnostic)
    return dataclasses.replace(admitted, mark=mark)


def _command(
    content: str,
    commands: frozenset[str],
    suffix: str,
    diagnostic: Callable[[str], None] | None,
    hooks: OrdinaryHooks | None,
    mcp: Callable[[str], bool] | None = None,
) -> bool:
    """Whether ``content`` ran an extension command (DE44v) or ``/mcp``
    (``mcp``, DE44za); a command neither runs refuses ``commands``."""
    if hooks is not None and hooks.command(content) is not None:
        report = hooks.run_command(content).report()
        if report is not None and diagnostic is not None:
            diagnostic(report)
        return True
    if mcp is not None and mcp(content):
        return True
    # The extension dispatcher's split: the name ends at the first space.
    name = content[1:].partition(" ")[0]
    if name in commands:
        raise DurableOrdinaryUnsupported(
            "commands",
            f"send the text without the command (/{name} is not run by a "
            "durable session), " + suffix,
        )
    return False


class _PromptOnly:
    """Names the profile's model for the ordinary prompt composition; never
    called."""

    supports_tool_calls = True

    def __init__(self, profile: DurableProviderProfile) -> None:
        self.name, self.model_id, _api = profile._selection

    def complete(self, *_args: object, **_kwargs: object) -> Never:
        raise RuntimeError("prompt composition only")


def ordinary_system_prompt(
    workspace: Path,
    profile: DurableProviderProfile,
    load_context_files: bool,
    *,
    tools: Mapping[str, ToolRegistration] | None,
    settings: SettingsManager | None = None,
    system_prompt_source: str | None = None,
    append_sources: list[str] | None = None,
    no_skills: bool = False,
    declared: Mapping[str, Any] | None = None,
    resources: RuntimeResourceOptions | None = None,
) -> str:
    """The system prompt the ordinary session composes with the same tools
    (``None``: the built-in tools), so a durable request carries the same
    one (preamble, tools and their rules, ``--system-prompt`` and
    ``--append-system-prompt`` sources, workspace instructions). Without
    ``settings`` project sources fail closed, as in the ordinary session
    without settings; the CLI passes the settings its trust decision
    built (DE44d). ``no_skills`` is the CLI's ``--no-skills``: with tools,
    the prompt lists no skills found by default (DE44i review round 1).
    ``declared`` are the ports of a bound catalog's declared tools (DE44l:
    built-in, extension and MCP tools), listed instead of ``tools``.
    ``resources`` are the start's resource options (DE44m: ``--skill``,
    ``--prompt-template``, ``--no-skills``, ...), as the ordinary
    composition reads them."""
    from pipy_harness.native.resource_loading import RuntimeResourceOptions

    options = resources or RuntimeResourceOptions.empty()
    if no_skills:
        options = dataclasses.replace(options, no_skills=True)

    adapter = CodingSessionAdapter(
        provider=_PromptOnly(profile),
        tool_registry=(
            dict(declared)
            if declared is not None
            else None
            if tools is None
            else {name: registration.port for name, registration in tools.items()}
        ),
        instruction_loader=(
            default_workspace_instruction_loader
            if load_context_files
            else empty_workspace_instruction_loader
        ),
        settings_manager=settings,
        system_prompt_source=system_prompt_source,
        append_system_prompt_sources=append_sources,
        resource_options=options,
    )
    return adapter.prepare_session_context(workspace).system_prompt


def as_given(content: str) -> OrdinaryInput:
    """An input expanded before the session existed: admitted as it is."""
    return OrdinaryInput(content)


def _text_only(content: str) -> OrdinaryInput:
    """Without an ordinary start: no command, no file reference."""
    if content.startswith("/"):
        raise DurableOrdinaryUnsupported(
            "commands", "send the text without a leading '/', " + _CREATE
        )
    if parse_file_references(content) or parse_image_references(content):
        raise DurableOrdinaryUnsupported(
            "file_references",
            "include the file's text instead of an @path or @image: "
            "reference (no ordinary start resolves it), " + _CREATE,
        )
    return OrdinaryInput(content)


def _open_run(events: tuple[ProjectedEvent, ...]) -> frozenset[str]:
    """The fact keys of the last run ``events`` start but do not settle."""
    keys: list[str] | None = None
    for projected in events:
        if isinstance(projected.event, AgentRunStarted):
            keys = []
        if keys is not None and projected.key not in keys:
            keys.append(projected.key)
        if isinstance(projected.event, AgentRunSettled):
            keys = None
    return frozenset(keys or ())


class _Discard:
    def emit(self, event: AgentEvent) -> None:
        return None


class _Observed:
    """The route's sink, then the extensions' lifecycle observers of each
    event it accepted (DE44z), as the ordinary emitter runs them after its
    sink."""

    def __init__(self, sink: AgentEventSink, observe: Callable[[AgentEvent], None]):
        self._sink = sink
        self._observe = observe

    def emit(self, event: AgentEvent) -> None:
        self._sink.emit(event)
        self._observe(event)


class _Guarded:
    """The caller's observer, remembering an error it raised itself, so a
    ``ValueError`` from ``emit`` propagates instead of reading as a shape
    the projection refuses."""

    def __init__(self, observer: AgentEventSink) -> None:
        self._observer = observer
        self.error: BaseException | None = None

    def emit(self, event: AgentEvent) -> None:
        try:
            self._observer.emit(event)
        except BaseException as exc:
            self.error = exc
            raise


def _result(
    completed: CompletedSnapshot,
    selection: tuple[str, str],
    failure: AgentFailure | None = None,
    imported: tuple[Any, ...] = (),
) -> CodingSessionResultSnapshot:
    """The ordinary result over the committed view: settled messages after
    a migrated store's ``imported`` coding history (DE44j, as an ordinary
    reopen holds its tree's history), the usage the loop accumulates, user
    turns, tool results and the failure of the last submission's run. The
    counters and usage count the committed rows only, as an ordinary reopen
    counts its own lifetime only."""
    settled = tuple(m for m in completed.messages if not m.intermediate)
    messages: tuple[Any, ...] = tuple(m.decode() for m in settled)
    return CodingSessionResultSnapshot(
        provider_name=selection[0],
        model_id=selection[1],
        messages=(*imported, *messages),
        usage=event_projection._usage(messages, settled),
        user_turn_count=sum(type(m) is AgentUserMessage for m in messages),
        tool_invocation_count=sum(type(m) is AgentToolResultMessage for m in messages),
        provider_failure=failure,
    )


def _run_failure(
    state: str, record: dict[str, Any], outcome: str | None
) -> AgentFailure | None:
    """A submission its run left without an answer (other than by abort), or
    a run that ended ``failed``/``faulted``, as the ordinary
    ``provider_failure``; only the fixed reason code, never provider or tool
    content."""
    reason = record.get("reason")
    if (
        outcome == "aborted"
        or reason == "aborted"
        or (state != "unanswered" and outcome not in ("failed", "faulted"))
    ):
        return None
    code = reason if isinstance(reason, str) and reason else outcome or "unanswered"
    return AgentFailure(
        "DurableRunFailed",
        ProductContent(f"durable run ended without an answer ({code})"),
        retryable=True,
    )


class DurableBackedProductSession(ProductSession):
    """The ordinary ``ProductSession`` contract over one durable product.

    Operations other than ``cancel`` run on the construction thread and
    refuse reentry, as the ordinary facade does.
    """

    def __init__(
        self,
        sync: DurableSyncSession,
        profile: DurableProviderProfile,
        observer: AgentEventSink | None,
        diagnostic_sink: Callable[[str], None] | None,
        *,
        tools: Mapping[str, ToolRegistration] | None,
        catalog: OrdinaryCatalog | None = None,
        expand: Callable[[str], OrdinaryInput | None] | None = None,
        start: OrdinaryStart | None = None,
    ) -> None:
        # The lifetime is the durable product's; no native lifetime is built.
        self._thread = threading.current_thread()
        # The input a prompt admits (DE44m, ``expand_prompt``).
        self._expand = expand or _text_only
        # The start a transition's replacement stores (DE44m).
        self._start = start
        # The extensions and MCP servers of the bound catalog (DE44l),
        # closed after the store.
        self._catalog = catalog
        # The binding's tool registrations (DE44i): a transition's child
        # binds them and its replacement opens with them (DE44a2).
        self._tools = tools
        self._entry_in_progress = False
        self._sync = sync
        self._closed = False
        self._diagnostic = diagnostic_sink
        self._selection = profile._selection[0], profile._selection[1]
        self._failure: AgentFailure | None = None
        # ``cancel`` acts only while this facade drives a submission and
        # never before its admission commits; an abort it requested settles
        # before the next admission. Phases: "idle", "admitting" (a cancel
        # is remembered), "driving".
        self._cancel_lock = threading.Lock()
        self._phase = "idle"
        self._cancelled = False
        self._guard: _Guarded | None = None
        self._abort_pending: concurrent.futures.Future[None] | None = None
        self._projection: CommittedEventProjection | None = None
        self._observer = observer
        if catalog is not None and catalog.hooks is not None:
            catalog.hooks.read_session = self._session_tree
        self._bind_view()
        if catalog is not None:
            # DE44z: the lifetime opened (a no-op when the route already
            # started it before its first prompt).
            try:
                catalog.start()
            except BaseException:
                self._shutdown()
                raise

    def _bind_view(self) -> None:
        sync = self._sync
        observer = self._observer
        self._guard = None
        self._projection = None
        self._failure = None
        try:
            # A migrated store's imported history (DE44j): its coding
            # messages lead every result, as the ordinary loop restores a
            # tree's history without its system messages. Rebuild this prefix
            # whenever the lifetime moves to another store.
            self._imported: tuple[Any, ...] = tuple(
                m for m in sync.imported_history() if type(m) is not AgentSystemMessage
            )
            completed = sync.completed()
            self._last = _result(completed, self._selection, imported=self._imported)
            # The extensions' lifecycle observers see what the observer sees
            # (DE44z); print has none and projects for them alone.
            observe = None if self._catalog is None else self._catalog.observe()
            if observer is not None or observe is not None:
                # Facts committed before this lifetime are not replayed, as
                # an ordinary reopen emits nothing for restored history;
                # only a run an earlier lifetime left open is projected
                # again from its start, so the observer sees it whole.
                baseline = CommittedEventProjection(
                    completed.conversation_id, _Discard()
                )
                shown = self._project(baseline, completed)
                if shown is not None:
                    self._guard = _Guarded(observer or _Discard())
                    sink: AgentEventSink = self._guard
                    if observe is not None:
                        sink = _Observed(sink, observe)
                    self._projection = CommittedEventProjection(
                        completed.conversation_id,
                        sink,
                        delivered=baseline.delivered - _open_run(shown),
                    )
        except BaseException:
            self._closed = True
            try:
                sync.close()
            finally:
                self._close_catalog()
            raise

    def _session_tree(self) -> NativeSessionTree:
        """The committed session for a command's ``ctx.session_manager`` and
        ``ctx.conversation``."""
        from pipy_harness.durable_product_api import MEMORY_PATH
        from pipy_harness.durable_tui_transfer import native_tree

        sync, completed = self._sync, self._sync.completed()
        product = sync._product
        store = None if product._path == MEMORY_PATH else product._path
        return sync._call(lambda: native_tree(product, completed, store)).tree

    def _close_catalog(self) -> None:
        if self._catalog is not None:
            self._catalog.close()

    def _project(
        self, projection: CommittedEventProjection, completed: CompletedSnapshot
    ) -> tuple[ProjectedEvent, ...] | None:
        """Apply ``projection`` and return what it emitted; a committed
        shape it cannot show (a fork's inherited history, entries a boundary
        placed) stops observer events with one diagnostic notice and returns
        ``None``, as ``pipy durable rpc`` does: no event is guessed, and
        reads keep working."""
        try:
            return projection.apply(completed)
        except ValueError:
            if self._guard is not None and self._guard.error is not None:
                raise
            self._projection = None
            if self._diagnostic is not None:
                self._diagnostic(
                    "pipy: committed history has a shape the event projection "
                    "cannot show yet; no further observer events\n"
                )
            return None

    @property
    def observing(self) -> bool:
        """Whether the observer still receives committed events (a refused
        projection stops them)."""
        return self._projection is not None

    def submit(self, content: str) -> CodingSessionResultSnapshot:
        """Admit ``content`` and drive the product until it settles.

        The text is read as Pi's SDK ``prompt`` reads it (``expand_prompt``,
        DE44m, DE44v): an extension command runs and admits nothing, the
        ``input`` hooks may change or handle the text, a skill command,
        prompt template or custom command is expanded; file references
        resolve from the hooks' text as in the ordinary loop (DE44t).
        What the command or hooks queued runs as the ordinary loop runs it
        (DE44zg, :meth:`run_queued`). Without an input or a queued one the
        last result is returned unchanged. An error closes the lifetime, as
        in the ordinary facade.
        """
        with self._entry():
            if self._closed:
                raise RuntimeError("product session is closed")
            if not isinstance(content, str):
                raise TypeError("content must be a str")
            if not content.strip():
                raise ValueError("content must be nonempty")
            admitted = self._expand(content)
        if admitted is None:
            return self.run_queued() or self._last
        return self.submit_input(admitted)

    def submit_input(self, admitted: OrdinaryInput) -> CodingSessionResultSnapshot:
        """``submit`` for an input already expanded (``expand_prompt``)."""
        result = self._submit_input(admitted)
        assert result is not None
        return result

    def run_queued(self) -> CodingSessionResultSnapshot | None:
        """Admit and drive the inputs the extensions queued (DE44zg: steers,
        follow-ups and prompts, ``admit_held_inputs``) until none waits; the
        last run's result, ``None`` when none was queued."""
        return self._submit_input(None)

    def _submit_input(
        self, admitted: OrdinaryInput | None
    ) -> CodingSessionResultSnapshot | None:
        with self._entry():
            if self._closed:
                raise RuntimeError("product session is closed")
            self._settle_abort()
            try:
                completed = self._drive(admitted)
                if completed is None:
                    return None
                self._last = self._snapshot_of(completed)
                return self._last
            except BaseException:
                self._shutdown()
                raise

    def _held(self) -> list[int]:
        """The submissions of the inputs the extensions queued (DE44zg),
        admitted now in the order the ordinary queue takes them."""
        product = self._sync._product
        return [
            admission.submission_id
            for admission in self._sync._call(product.admit_held_inputs)
        ]

    def _drive(self, admitted: OrdinaryInput | None) -> CompletedSnapshot | None:
        """Admit ``admitted`` and then the queued inputs (DE44zg), and drive
        each submission until it settles, projecting its run's events then
        (their ``agent_end`` hooks run before the next input is taken, as in
        the ordinary loop, DE44zi); the inputs queued meanwhile are admitted
        once the conversation is idle again. The last settled view, ``None``
        when nothing was admitted."""
        self._failure = None
        with self._cancel_lock:
            self._phase, self._cancelled = "admitting", False
        try:
            pending: list[int] = []
            if admitted is not None:
                admission = self._sync.submit(
                    admitted.content,
                    request_id=uuid.uuid4().hex,
                    provider_text=admitted.provider_text,
                    held_mark=admitted.mark,
                )
                pending.append(admission.submission_id)
            pending.extend(self._held())
            with self._cancel_lock:
                self._phase = "driving"
                if self._cancelled:
                    self._request_abort()
            completed = None
            while pending:
                completed = self._settled(pending.pop(0))
                if self._projection is not None:
                    self._project(self._projection, completed)
                if not pending:
                    pending.extend(self._held())
            return completed
        finally:
            with self._cancel_lock:
                self._phase = "idle"

    def _settled(self, submission_id: int) -> CompletedSnapshot:
        """Resume until ``submission_id`` settles; its run's view."""
        previous: tuple[int, str] | None = None
        while True:
            result = self._sync.resume()
            if result.status != "terminal":
                raise RuntimeError(
                    "durable run is held; resolve it with the durable SDK "
                    "(open_durable_sync_session)"
                )
            record = self._sync.submission_status(submission_id)
            tree = record.to_tree()
            state = str(tree["status"])
            if state in ("done", "unanswered"):
                # The run that answered (or ended without answering) the
                # submission is the last one ``resume`` executed.
                self._failure = _run_failure(state, tree, result.inspection.outcome)
                return result.completed
            # A recovered earlier run settled first; the input runs next.
            if previous == (result.task_id, state):
                raise RuntimeError("durable submission did not settle")
            previous = (result.task_id, state)

    def _settle_abort(self) -> None:
        """Wait for an abort a ``cancel`` requested, so it cannot reach the
        next submission."""
        with self._cancel_lock:
            pending, self._abort_pending = self._abort_pending, None
        if pending is not None:
            concurrent.futures.wait([pending])

    def cancel(self) -> None:
        """Abort the submission this facade drives, from any thread, without
        waiting for its cleanup; idle it is inert. No abort is requested
        before the admission commits: a cancel during the admission is
        remembered and requested right after it. Like Pi's abort it acts on
        the conversation's live work, including a recovered earlier run
        ``submit`` settles first, and withdraws the input queued behind it.
        An aborted submission reports no ``provider_failure``."""
        with self._cancel_lock:
            if self._phase == "admitting":
                self._cancelled = True
            elif self._phase == "driving":
                self._request_abort()

    def _request_abort(self) -> None:
        """At most one abort per submission (under ``_cancel_lock``)."""
        if self._abort_pending is None:
            self._abort_pending = self._sync.request_abort()

    def fork(self, entry_id: str | None = None) -> ProductSessionTransitionResult:
        if entry_id is not None and not isinstance(entry_id, str):
            raise TypeError("entry_id must be a str or None")
        if entry_id == "":
            raise ValueError("entry_id must be nonempty")
        return self._transition("fork", entry_id=entry_id)

    def clone(self) -> ProductSessionTransitionResult:
        return self._transition("clone")

    def set_session_name(self, name: str) -> None:
        from .ordinary_session_transition import name_product

        with self._entry():
            self._sync._call(lambda: name_product(self._sync._product, name))

    def new_session(self) -> ProductSessionTransitionResult:
        return self._transition("new")

    def switch_session(self, session_path: Path) -> ProductSessionTransitionResult:
        if not isinstance(session_path, Path):
            raise TypeError("session_path must be a Path")
        return self._transition("switch", path=session_path.expanduser().absolute())

    def _transition(
        self,
        operation: Operation,
        *,
        entry_id: str | None = None,
        path: Path | None = None,
    ) -> ProductSessionTransitionResult:
        with self._entry():
            if self._closed:
                raise RuntimeError("product session is closed")
            self._settle_abort()
            sync = self._sync
            released = [True]

            async def move() -> ProductSessionTransitionResult:
                source = sync._product
                replacement, result = await prepare_transition(
                    source,
                    operation,
                    tools=self._tools,
                    entry_id=entry_id,
                    path=path,
                    start=self._start,
                    events=self._events(),
                )
                if replacement is not source:
                    if sync._watch is not None:
                        sync._watch.stop()
                        sync._watch = None
                    sync._product = replacement
                    released[0] = await release_source(source)
                return result

            before = sync._product
            try:
                result = sync._call(move)
            finally:
                # The lifetime is on the replacement once it is installed,
                # also when the call is cancelled while the source closes.
                if sync._product is not before:
                    self._bind_view()
            if not released[0] and self._diagnostic is not None:
                # Best effort: the transition has completed either way.
                with contextlib.suppress(Exception):
                    self._diagnostic(f"pipy: {CLOSE_FAILED}\n")
            return result

    def _events(self) -> OrdinaryEvents | None:
        hooks = None if self._catalog is None else self._catalog.hooks
        return None if hooks is None else hooks.events

    def snapshot(self) -> CodingSessionResultSnapshot:
        """The committed view while open; the last one after close."""
        with self._entry():
            if not self._closed:
                self._last = self._snapshot_of(self._sync.completed())
            return self._last

    def _snapshot_of(self, completed: CompletedSnapshot) -> CodingSessionResultSnapshot:
        return _result(completed, self._selection, self._failure, self._imported)

    def close(self) -> None:
        with self._entry():
            self._shutdown()

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._last = self._snapshot_of(self._sync.completed())
        except DurableProductError:
            pass
        finally:
            try:
                self._settle_abort()
            finally:
                try:
                    self._sync.close()
                finally:
                    self._close_catalog()

    def __enter__(self) -> DurableBackedProductSession:
        with self._entry():
            if self._closed:
                raise RuntimeError("product session is closed")
            return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        with self._entry():
            self._shutdown()


@dataclasses.dataclass(frozen=True)
class OrdinaryStart:
    """What one ordinary start composed (DE44m): the system prompt the
    ordinary session would send, the ``--tool-budget`` of the process (None:
    the SDK names none, so a store keeps its budget, as Pi's ``configure``
    changes only what it is given), the resources its prompts may name and
    the extension commands they may not (``expand``). Every route stores the
    prompt and budget at its boundary (``configure``), before its first
    admission."""

    system_prompt: str
    tool_budget: int | None
    resources: WorkspaceResources
    commands: frozenset[str]
    # The directory ``@path`` and ``@image:`` references resolve in (DE44t).
    workspace: Path
    # The bound ``input`` hooks and extension commands (DE44v).
    hooks: OrdinaryHooks | None = None
    # DE44zh: makes the source of the catalog bound again after a ``/mcp``
    # form changed a server, with this start's prompt over it, one per
    # product session (``OrdinaryCatalog.follower``).
    catalog: Callable[[], Callable[[], CatalogChange | None]] | None = None

    def expander(
        self,
        suffix: str,
        diagnostic: Callable[[str], None] | None = None,
        *,
        mcp: Callable[[str], bool] | None = None,
    ) -> Callable[[str], OrdinaryInput | None]:
        """``mcp`` runs a ``/mcp`` prompt where the route binds it
        (DE44za: print and JSON), whether it ran."""
        return lambda text: expand_prompt(
            text,
            self.resources,
            self.commands,
            suffix,
            diagnostic,
            self.hooks,
            workspace=self.workspace,
            mcp=mcp,
        )

    def options(self) -> dict[str, Any]:
        """What every route configures before its first admission: the
        prompt and budget (stored) and, when an extension has
        ``before_agent_start`` hooks, those hooks (DE44zc, not stored); with
        extensions bound, their next-turn custom messages (DE44zf)."""
        options: dict[str, Any] = {
            "system_prompt": self.system_prompt,
            "tool_budget": self.tool_budget,
        }
        if self.hooks is not None:
            options["next_turn"] = self.hooks.messages
            if self.hooks.runs_before_run():
                options["before_run"] = self.hooks.before_run
        if self.catalog is not None:
            options["catalog"] = self.catalog()
        return options

    def apply(self, configure: Callable[..., object]) -> None:
        configure(**self.options())


def ordinary_start(
    workspace: Path,
    profile: DurableProviderProfile,
    catalog: OrdinaryCatalog,
    *,
    settings: SettingsManager | None,
    resources: RuntimeResourceOptions | None,
    load_context_files: bool = True,
    system_prompt_source: str | None = None,
    append_sources: list[str] | None = None,
    no_skills: bool = False,
    tool_budget: int | None = None,
) -> OrdinaryStart:
    """Compose an ordinary start over the bound ``catalog``: the ordinary
    system prompt under ``settings`` and ``resources`` and the resources
    and commands its prompts resolve against. ``profile`` is the route's,
    an extension provider's model bound to the catalog's extension
    (``OrdinaryCatalog.provider_profile``, DE44zd); one the catalog cannot
    run refuses ``extension_providers`` (DE44za)."""
    if catalog.provider_profile(profile) is not profile:
        raise DurableOrdinaryUnsupported(
            "extension_providers",
            "bind the profile to the route's catalog first",
        )
    catalog.refuse_agent_start(profile)

    def compose() -> str:
        # Over the catalog as it is bound now (DE44zh: also after a
        # rebinding within the lifetime).
        return ordinary_system_prompt(
            workspace,
            profile,
            load_context_files,
            tools=catalog.tools,
            declared=catalog.declared,
            settings=settings,
            system_prompt_source=system_prompt_source,
            append_sources=append_sources,
            no_skills=no_skills,
            resources=resources,
        )

    return OrdinaryStart(
        compose(),
        tool_budget,
        ordinary_resources(workspace, settings, resources),
        catalog.command_names(),
        workspace,
        catalog.hooks,
        catalog.follower(compose),
    )


def create_ephemeral(
    *,
    workspace: Path,
    provider: object,
    tools: object,
    settings: object,
    resources: object,
    observer: AgentEventSink | None,
    diagnostic_sink: Callable[[str], None] | None,
    load_context_files: bool,
    codemode: object,
    tool_search: object,
    mcp: object,
) -> ProductSession:
    """A new ephemeral durable session on Memory (selection ``memory``)
    with the ordinary tool stops (DE44i), the ordinary SDK's catalog
    (DE44l) and its settings and resources (DE44m)."""
    profile, registrations = durable_arguments(
        provider=provider,
        tools=tools,
        settings=settings,
        resources=resources,
        codemode=codemode,
        tool_search=tool_search,
        mcp=mcp,
        opening=False,
    )
    manager = settings if isinstance(settings, SettingsManager) else None
    catalog = sdk_catalog(
        workspace, registrations, resources, mcp, _CREATE, manager, codemode
    )
    profile = settings_images(profile, catalog)
    try:
        # DE44zd: an extension provider's model runs on its extension.
        profile = catalog.provider_profile(profile)
        start = ordinary_start(
            workspace,
            profile,
            catalog,
            settings=manager,
            resources=_options(resources),
            load_context_files=load_context_files,
        )
        sync = create_memory_sync_session(
            workspace=workspace,
            profile=profile,
            tools=catalog.tools,
            system_prompt=start.system_prompt,
            tool_stops=True,
            agent=catalog.agent,
        )
    except BaseException:
        catalog.close()
        raise
    hooked = {
        name: value
        for name, value in start.options().items()
        if name in ("before_run", "next_turn", "catalog")
    }
    if hooked:
        # The session was created with the start's prompt; only the
        # ``before_agent_start`` hooks (DE44zc), the next-turn messages
        # (DE44zf) and the catalog's rebinding (DE44zh) bind.
        try:
            sync.configure(**hooked)
        except BaseException:
            try:
                sync.close()
            finally:
                catalog.close()
            raise
    return DurableBackedProductSession(
        sync,
        profile,
        observer,
        diagnostic_sink,
        tools=catalog.tools,
        catalog=catalog,
        expand=start.expander(
            _CREATE,
            _diagnostic(diagnostic_sink),
            mcp=_sdk_mcp(catalog, diagnostic_sink),
        ),
        start=start,
    )


def settings_images(
    profile: DurableProviderProfile, catalog: OrdinaryCatalog
) -> DurableProviderProfile:
    """``profile`` under the catalog's settings' ``images.blockImages``, read
    at each request as the ordinary session reads it (DE44m)."""
    settings = catalog.settings
    if settings is None:
        return profile
    return profile._blocking_images(settings.get_block_images)


def _options(resources: object) -> RuntimeResourceOptions | None:
    from pipy_harness.native.resource_loading import RuntimeResourceOptions

    return resources if isinstance(resources, RuntimeResourceOptions) else None


def _diagnostic(
    sink: Callable[[str], None] | None,
) -> Callable[[str], None] | None:
    return None if sink is None else (lambda line: sink(f"{line}\n"))


def _sdk_mcp(
    catalog: OrdinaryCatalog, sink: Callable[[str], None] | None
) -> Callable[[str], bool]:
    """``/mcp`` in an SDK prompt (DE44zh), as the ordinary embedded
    session runs it: no UI (nothing to choose from, no browser), its notices
    as the session's diagnostics; a form that changes a server takes effect
    at the next run boundary."""
    from pipy_harness.native.session_tree_commands import sanitize_label_text

    def notify(_kind: str, message: str) -> None:
        if sink is not None:
            text = "\n".join(sanitize_label_text(s) for s in message.splitlines())
            sink(f"{text}\n")

    return lambda line: catalog.run_mcp(line, notify)


def open_store(
    selection: Selection,
    *,
    workspace: Path,
    provider: object,
    tools: object,
    settings: object,
    resources: object,
    observer: AgentEventSink | None,
    diagnostic_sink: Callable[[str], None] | None,
    codemode: object,
    tool_search: object,
    mcp: object,
    require_projection: bool = False,
    switch_model: ModelSwitch = "no",
    catalog: OrdinaryCatalog | None = None,
    load_context_files: bool = True,
    start: Callable[[OrdinaryCatalog, DurableProviderProfile], OrdinaryStart]
    | None = None,
    expand: Callable[[str], OrdinaryInput] | None = None,
) -> ProductSession:
    """Open the selected SQLite store, validating its binding under the
    lease (``expected_binding``). ``require_projection`` (DE44d's JSON
    mode) raises ``HistoryNotProjectable`` before the activity marker when
    the event projection cannot show the committed history.
    ``switch_model`` changes a store of another model to ``provider``'s
    instead of refusing ``incompatible``. ``catalog`` is
    a command line's bound catalog (DE44l, owned by the session from here
    on); without one the SDK's is bound. ``start`` composes a command
    line's start (DE44m); without one the SDK's is composed from
    ``settings``, ``resources`` and ``load_context_files``. The start's
    prompt and budget are stored before the session is returned.
    ``expand`` replaces the start's prompt expansion (a command line that
    expanded its prompt before any write admits it as it is)."""
    if selection.workspace.resolve() != workspace:
        raise ValueError("native session workspace does not match")
    profile, registrations = durable_arguments(
        provider=provider,
        tools=tools,
        settings=settings,
        resources=resources,
        codemode=codemode,
        tool_search=tool_search,
        mcp=mcp,
        opening=True,
    )
    assert selection.path is not None
    manager = settings if isinstance(settings, SettingsManager) else None
    if catalog is None:
        catalog = sdk_catalog(
            workspace, registrations, resources, mcp, _OPEN, manager, codemode
        )
    profile = settings_images(profile, catalog)
    try:
        # DE44zd: an extension provider's model runs on its extension.
        profile = catalog.provider_profile(profile)
        composed = (
            start(catalog, profile)
            if start is not None
            else ordinary_start(
                workspace,
                profile,
                catalog,
                settings=manager,
                resources=_options(resources),
                load_context_files=load_context_files,
            )
        )
        # Checked under the lease before any session write: a store with
        # tools but without the ordinary stops would run them without
        # (DE44i); an ordinary store bound with other tools takes this
        # catalog at its next run boundary (DE44p).
        sync = open_durable_sync_session(
            selection.path,
            workspace=workspace,
            profile=profile,
            tools=catalog.tools,
            agent=catalog.agent,
            expected_binding=selection.binding,
            _require_bound_tools=True,
            _history_agent=catalog.history_agent,
            _require_projection=require_projection,
            _switch_model=switch_model,
        )
    except ToolCatalogNotBound:
        catalog.close()
        _refuse("tools", STORE_TOOLS, _OPEN)
    except BaseException:
        catalog.close()
        raise
    try:
        # The start's prompt and budget, before any admission (DE44m).
        composed.apply(sync.configure)
    except BaseException:
        try:
            sync.close()
        finally:
            catalog.close()
        raise
    return DurableBackedProductSession(
        sync,
        profile,
        observer,
        diagnostic_sink,
        tools=catalog.tools,
        catalog=catalog,
        expand=expand
        or composed.expander(
            _OPEN, _diagnostic(diagnostic_sink), mcp=_sdk_mcp(catalog, diagnostic_sink)
        ),
        start=composed,
    )


__all__ = [
    "STORE_TOOLS",
    "OrdinaryInput",
    "OrdinaryStart",
    "as_given",
    "expand_prompt",
    "ordinary_resources",
    "ordinary_start",
    "DurableBackedProductSession",
    "DurableOrdinaryUnsupported",
    "create_ephemeral",
    "open_store",
    "ordinary_system_prompt",
    "resolve_references",
]
