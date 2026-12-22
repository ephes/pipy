"""Ordinary print, stdin and ``--mode json`` on the durable product (DE44d).

``pipy -p``/``--print`` and ``--mode json`` (with the prompt as an argument
or on stdin) read ``PIPY_DURABLE_DEFAULT`` once and ask the DE44a selector
(``select_session``) which session the run binds, before any executor or
session file exists:

* a SQLite selection (a new session under the durable policy: ``1`` or,
  since DE44h, the variable absent; or an existing durable store under
  either value) runs on the durable product: a new session is
  published with ``create_session_store`` and opened like any store, with
  ``expected_binding`` checked under the writer lease;
* ``--no-session`` under ``1`` runs on Memory;
* a JSONL selection, ``--no-session`` under ``0`` and, under ``0``, a request
  the selector refuses keep the ordinary executor unchanged
  (:func:`run_headless_durable` returns ``None``).

The run uses the DE44c product binding (``DurableBackedProductSession``):
one input is admitted and driven until it settles. Print writes the final
answer to stdout; JSON writes the session header, the committed events
through the ordinary automation serializer and one ``agent_settled``.
Diagnostics go to stderr.

Tools (DE44i, DE44l): the run binds the ordinary catalog
(``ordinary_catalog.cli_catalog``): the built-in tools, the tools of the
extensions the command line activates (``-e``, ``-ne``) and of its MCP
servers, narrowed by ``--tools``, ``--exclude-tools``,
``--no-builtin-tools``, ``--no-tools`` and ``defaultTools`` as the ordinary
session narrows them. The store keeps the ordinary loop's tool stops
(``tool_stops``).

Settings and resources (DE44m): each run composes the ordinary start
(``product_durable.ordinary_start``) under the settings and project trust
the ordinary startup resolves: the system prompt from the prompt flags,
context files, skills and ``--skill``, the ``--tool-budget``, the prompt
templates and skills a ``/name`` prompt expands into, and ``--api-key`` as
the starting model's runtime key (never stored). The prompt and budget
are stored at the open boundary, also when continuing a store, as Pi's
``configure`` stores ``instructions`` and ``maxTurns``.

What the binding cannot keep is refused by name before any session write
or provider call (:class:`DurableOrdinaryUnsupported`, status 2):
``codemode`` under ``codemode.mode`` ``"only"`` (durable code mode is
bound since DE38c1), extensions with event hooks, an
extension command and file references in the prompt. JSON for a store whose history the event
projection cannot show refuses ``json_events`` once the writer has applied
its open-time repairs, before the activity marker, any admission or
provider call. Limits are listed in the DE44 work order.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from pipy_harness.durable_product_api import HistoryNotProjectable, ModelSwitch
from pipy_harness.exit_signals import watch_interrupts
from pipy_harness.native.agent.messages import AgentAssistantMessage
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
)
from pipy_harness.native.session_policy import read_durable_default
from pipy_harness.native.session_selection import (
    Selection,
)
from pipy_harness.native.session_tree import CURRENT_SESSION_VERSION
from pipy_harness.product_durable import (
    DurableBackedProductSession,
    DurableOrdinaryUnsupported,
)

if TYPE_CHECKING:
    from pipy_harness.native.extensions.contracts import ExtensionActivationBatch
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.ordinary_catalog import OrdinaryCatalog
    from pipy_harness.product_durable import OrdinaryInput, OrdinaryStart

_NEXT = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"


def _refuse(capability: str, action: str) -> DurableOrdinaryUnsupported:
    return DurableOrdinaryUnsupported(capability, f"{action}, {_NEXT}")


def run_headless_durable(
    args: Any,
    *,
    app_mode: str,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> int | None:
    """Run one print/JSON invocation durably, or ``None`` for the ordinary
    executor. Raises ``ValueError`` (status 2) for every refusal before any
    session write."""
    durable = read_durable_default()
    selection = _select(args, durable, sessions_root, stdin_is_tty)
    if selection is None or selection.kind in ("jsonl", "none"):
        return None
    _check_tool_budget(args)
    if not selection.workspace.is_dir():
        raise ValueError(f"cwd is not a directory: {selection.workspace}")
    _check_input_runtime(args, selection.workspace.resolve())
    prompt = _prompt(args, app_mode)
    with watch_interrupts(leaving=True):
        return _run(args, app_mode, selection, prompt)


def _select(
    args: Any,
    durable: bool,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> Selection | None:
    from pipy_harness.tui_durable import select_startup

    return select_startup(args, durable, sessions_root, stdin_is_tty)


def _check_tool_budget(args: Any) -> None:
    """The ordinary range check, so an invalid value fails as it does there;
    the start stores the budget (DE44m)."""
    from pipy_harness.native.agent.loop_policy import MAX_AGENT_TOOL_BUDGET

    if args.tool_budget < 1 or args.tool_budget > MAX_AGENT_TOOL_BUDGET:
        raise ValueError(
            "--tool-budget must be in "
            f"[1, {MAX_AGENT_TOOL_BUDGET}]; got {args.tool_budget}"
        )


def _check_input_runtime(args: Any, workspace: Path) -> None:
    """The ordinary startup check of an explicit ``--input-runtime``, against
    the selected session's workspace."""
    from pipy_harness.native.repl_input import validate_native_repl_input_runtime

    validate_native_repl_input_runtime(
        input_stream=sys.stdin,
        error_stream=sys.stderr,
        input_runtime=args.input_runtime,
        workspace=workspace,
    )


def _prompt(args: Any, app_mode: str) -> str:
    prompt = args.prompt
    if prompt is None and not sys.stdin.isatty():
        # Verbatim, as the ordinary modes read it: one multiline input.
        prompt = sys.stdin.read()
    if not prompt or not prompt.strip():
        flag = "--mode json" if app_mode == "json" else "--print"
        raise ValueError(f"{flag} requires a prompt argument")
    return str(prompt)


def _settings(
    args: Any, workspace: Path, app_mode: str, *, interactive_tty: bool = False
) -> tuple[SettingsManager, ExtensionActivationBatch | None]:
    """The layered settings an ordinary start reads, under the project
    trust its startup resolves: the saved decision, ``--approve``/
    ``--no-approve``, a global extension's ``project_trust`` decision (DE44l:
    extensions are bound now, so their decision applies as in the ordinary
    run), ``defaultProjectTrust`` and, on a terminal (``interactive_tty``,
    the durable terminal), the ordinary startup question (DE44u). Also the
    batch the ``project_trust`` decision activated, for the route's
    catalog to finalize (``cli_catalog(preloaded=...)``), which the caller
    passes to :func:`release` once the catalog is bound or the start failed."""
    from pipy_harness.cli import _parse_models_flag, _resource_options_from_args

    return trusted_settings(
        workspace,
        app_mode,
        _resource_options_from_args(args),
        getattr(args, "trust_override", None),
        # ``--models`` overrides ``enabledModels`` as in the ordinary start.
        _parse_models_flag(getattr(args, "scoped_models", None)),
        interactive_tty=interactive_tty,
    )


def trusted_settings(
    workspace: Path,
    app_mode: str,
    resources: RuntimeResourceOptions,
    trust_override: bool | None = None,
    scoped_models: list[str] | None = None,
    *,
    interactive_tty: bool = False,
) -> tuple[SettingsManager, ExtensionActivationBatch | None]:
    """The layered settings under the project trust the ordinary startup
    resolves for ``app_mode`` (asking only with ``interactive_tty``, as the
    ordinary TUI asks on a terminal), and the pending extension batch the
    ``project_trust`` hooks ran in (``None`` when no decision was asked of
    the extensions): the ordinary start finalizes it instead of activating
    the global extensions again, and so does the durable catalog (DE44u)."""
    from types import SimpleNamespace

    from pipy_harness.cli import (
        _build_runtime_settings,
        _resolve_runtime_project_trust_startup,
    )

    resolution, pending = _resolve_runtime_project_trust_startup(
        SimpleNamespace(trust_override=trust_override),
        workspace,
        interactive_tty=interactive_tty,
        app_mode=app_mode,
        resource_options=resources,
    )
    try:
        settings = _build_runtime_settings(
            workspace, scoped_models=scoped_models, project_trusted=resolution.trusted
        )
    except BaseException:
        release(pending)
        raise
    return settings, pending


def resolved_settings(
    workspace: Path,
    app_mode: str,
    resources: RuntimeResourceOptions,
    trust_override: bool | None = None,
    scoped_models: list[str] | None = None,
) -> SettingsManager:
    """:func:`trusted_settings` without the pending batch, which is disposed
    (``migrate stage``: its catalog activates the extensions again, DE44u
    limit 2)."""
    settings, pending = trusted_settings(
        workspace, app_mode, resources, trust_override, scoped_models
    )
    release(pending)
    return settings


def release(pending: ExtensionActivationBatch | None) -> None:
    """Dispose what a catalog did not take of a ``project_trust`` decision's
    batch: everything when no catalog was bound, nothing after one
    finalized it (a claimed activation is empty). Idempotent."""
    if pending is None:
        return
    from pipy_harness.native.extensions.activation import (
        _dispose_activation_results,
        _report_activation_cleanup,
    )

    _report_activation_cleanup(
        _dispose_activation_results(pending.activated),
        lambda line: print(f"pipy: {line}", file=sys.stderr),
    )


def headless_profile(
    args: Any, workspace: Path, settings: SettingsManager
) -> DurableProviderProfile:
    """The durable provider profile of the ordinary selection: the CLI's
    provider and model, else the settings' defaults; the thinking level as
    the ordinary startup resolves and clamps it. Tests replace this
    function to inject an offline transport."""
    from pipy_harness.cli import (
        _construction_options_for,
        _settings_str,
        _startup_thinking_level,
        _validated_thinking_level,
    )
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.repl.turn_leaves import pricing_from_cost
    from pipy_harness.native.thinking import clamp_thinking_level

    file_settings = settings.merged_file_settings()
    provider = args.native_provider or _settings_str(file_settings, "defaultProvider")
    model = args.native_model or _settings_str(file_settings, "defaultModel")
    environment = dict(os.environ)
    # ``--api-key`` is the starting model's runtime key, never stored (Pi
    # ``setRuntimeApiKey``; DE44m).
    api_key = getattr(args, "api_key", None)
    catalog = ProviderCatalogState(
        env=environment, runtime_api_key=api_key, runtime_api_key_provider=provider
    )
    spec = None
    if provider and model and provider != "fake":
        spec = catalog.find(provider, model)
    if catalog.error is not None or spec is None:
        raise _refuse(
            "provider",
            "pass --native-provider and --native-model of a catalog model, or "
            "set defaultProvider and defaultModel (the stored /model default "
            "and the fake provider are not bound)",
        )
    assert catalog.auth_store is not None
    owner = getattr(args, "api_key_owner", None)
    if owner is not None and spec.provider_name != owner:
        # Another provider's model (RPC ``set_model``/``cycle_model``): the
        # key belongs to the startup row's provider alone.
        api_key = None
    level = _startup_thinking_level(_validated_thinking_level(args.thinking), settings)
    return DurableProviderProfile(
        spec,
        auth_path=catalog.auth_store.path.absolute(),
        env=environment,
        runtime_api_key=api_key or None,
        config=catalog._models_json_auth(spec.provider_name),
        thinking=clamp_thinking_level(spec, level),
        options=_construction_options_for(settings),
        retry=_generation_retry(settings),
        pricing=pricing_from_cost(spec.cost),
        block_images=settings.get_block_images,
    )


def route_profile(
    args: Any,
    workspace: Path,
    settings: SettingsManager,
    catalog: OrdinaryCatalog,
    *,
    switched: bool = False,
) -> DurableProviderProfile:
    """The profile of an ordinary route over its bound ``catalog``: a model
    the ordinary startup resolves to an activated extension's row runs on
    the extension's provider (DE44zd: ``OrdinaryCatalog.extension_model``);
    every other model is :func:`headless_profile`'s, refused by name when
    the extension hides its built-in row (``OrdinaryCatalog.provider_profile``).
    ``switched`` (RPC ``set_model``, DE44zh): the selection names a row of
    an extension's provider ``CatalogModels`` proved selectable, taken as
    the ordinary switch takes it (``OrdinaryCatalog.switched_model``)."""
    from pipy_harness.cli import (
        _construction_options_for,
        _settings_str,
        _startup_thinking_level,
        _validated_thinking_level,
    )
    from pipy_harness.native.auth_store import default_auth_store_path
    from pipy_harness.native.thinking import clamp_thinking_level

    file_settings = settings.merged_file_settings()
    provider = args.native_provider or _settings_str(file_settings, "defaultProvider")
    model = args.native_model or _settings_str(file_settings, "defaultModel")
    spec = (
        catalog.switched_model(provider or "", model or "")
        if switched
        else catalog.extension_model(provider, model)
    )
    if spec is None:
        return catalog.provider_profile(headless_profile(args, workspace, settings))
    level = _startup_thinking_level(_validated_thinking_level(args.thinking), settings)
    # The factory reads its own environment; no key, no models.json auth.
    return DurableProviderProfile(
        spec,
        auth_path=default_auth_store_path().absolute(),
        env=dict(os.environ),
        thinking=clamp_thinking_level(spec, level),
        options=_construction_options_for(settings),
        retry=_generation_retry(settings),
        block_images=settings.get_block_images,
    )


def chosen_model(args: Any, provider: str, model: str) -> SimpleNamespace:
    """``args`` as :func:`route_profile` reads them, naming this model."""
    return SimpleNamespace(
        native_provider=provider,
        native_model=model,
        thinking=getattr(args, "thinking", None),
        api_key=getattr(args, "api_key", None),
    )


def stored_model(path: Path | None, workspace: Path) -> tuple[str, str] | None:
    """The provider and model stored with an existing store, read without
    a writer; ``None`` when it cannot be read (the open then reports)."""
    from pipy_harness.durable_viewer import open_durable_viewer

    if path is None:
        return None
    try:
        viewer = open_durable_viewer(path, workspace=workspace)
    except Exception:  # noqa: BLE001 - the open reports the store's refusal
        return None
    try:
        return viewer.model
    finally:
        viewer.close()


def named_model_switch(args: Any, selection: Selection) -> ModelSwitch:
    """A model named on the command line switches the session; a migrated one
    keeps the model it was migrated with, since a change would end the reverse
    migration before a prompt ran."""
    named = bool(args.native_provider or args.native_model)
    return "model" if named and selection.generation is None else "no"


def session_profile(
    args: Any,
    selection: Selection,
    workspace: Path,
    settings: SettingsManager,
    catalog: OrdinaryCatalog,
) -> tuple[DurableProviderProfile, ModelSwitch]:
    """The start's profile, and whether an existing store changes to it: a
    model the command line names does; without one the store's own model is
    taken, not the settings' default (as in the legacy session)."""
    explicit = bool(args.native_provider or args.native_model)
    migrated = selection.generation is not None
    stored = None
    if selection.action == "open" and not explicit:
        stored = stored_model(selection.path, workspace)
    if stored is None:
        profile = route_profile(args, workspace, settings, catalog)
        return profile, named_model_switch(args, selection)
    try:
        profile = route_profile(
            chosen_model(args, *stored), workspace, settings, catalog
        )
    except DurableOrdinaryUnsupported as refused:
        if refused.capability != "provider":
            raise
        raise StoredModelMissing(stored, switchable=not migrated) from None
    # A changed API of the same row in ``models.json`` is followed too.
    return profile, "no" if migrated else "api"


class StoredModelMissing(DurableOrdinaryUnsupported):
    """An existing store's model is in no catalog any more."""

    def __init__(self, model: tuple[str, str], *, switchable: bool) -> None:
        from pipy_harness.native.session_tree_commands import sanitize_label_text

        super().__init__(
            "provider",
            f"this session's model {sanitize_label_text('/'.join(model))} is not "
            "available; "
            + (
                "pass --native-provider and --native-model to continue the "
                "session with another model"
                if switchable
                else "configure it again to continue the session"
            ),
        )


def _generation_retry(settings: SettingsManager) -> GenerationRetry:
    """The ordinary run's resolved retry policy (``retry_policy_from_settings``:
    ``retry.enabled``, ``retry.provider.maxRetries`` over
    ``retry.maxRetries``, the base delay and its cap, with the ordinary
    bounds) as the durable generation's. The durable transport makes one
    attempt per request and leaves retries to the generation, so both make
    the same number of attempts."""
    from pipy_harness.native.settings import retry_policy_from_settings

    policy = retry_policy_from_settings(settings)
    retries = policy.max_attempts - 1
    return GenerationRetry(
        retries > 0,
        retries,
        round(policy.initial_delay_seconds * 1000),
        round(policy.max_delay_seconds * 1000),
    )


def start_composer(
    args: Any, workspace: Path, settings: SettingsManager
) -> Callable[[OrdinaryCatalog, DurableProviderProfile], OrdinaryStart]:
    """The ordinary start of a command line (DE44m): its system prompt
    flags, context files, skill and template flags, settings and
    ``--tool-budget``, composed over the bound catalog."""

    def compose(
        catalog: OrdinaryCatalog, profile: DurableProviderProfile
    ) -> OrdinaryStart:
        from pipy_harness.cli import _resource_options_from_args
        from pipy_harness.product_durable import ordinary_start

        return ordinary_start(
            workspace,
            profile,
            catalog,
            settings=settings,
            resources=_resource_options_from_args(args),
            load_context_files=not getattr(args, "no_context_files", False),
            system_prompt_source=getattr(args, "system_prompt", None),
            append_sources=getattr(args, "append_system_prompt", None),
            no_skills=bool(getattr(args, "no_skills", False)),
            tool_budget=args.tool_budget,
        )

    return compose


def _open(
    args: Any,
    selection: Selection,
    trusted: tuple[SettingsManager, ExtensionActivationBatch | None],
    observer: Any,
    prompt: str,
) -> tuple[DurableBackedProductSession, OrdinaryInput | None]:
    """The session and the input the prompt admits (DE44m: expanded, and
    refused by name, before any session write; DE44v: ``None`` when an
    extension command or an ``input`` hook handled it), under the settings
    and the ``project_trust`` decision's batch :func:`_settings` resolved."""
    from pipy_harness.durable_sync_api import create_memory_sync_session
    from pipy_harness.ordinary_catalog import cli_catalog
    from pipy_harness.product_durable import as_given, open_store

    workspace = selection.workspace.resolve()
    # DE44l: the ordinary catalog, bound before any session write; the
    # session closes its extensions and MCP servers.
    settings, pending = trusted
    catalog = cli_catalog(args, settings, workspace, _NEXT, preloaded=pending)
    try:
        # DE44zd: the profile over the bound catalog (an extension
        # provider's model runs on its extension's provider).
        profile, switch_model = session_profile(
            args, selection, workspace, settings, catalog
        )
        start = start_composer(args, workspace, settings)(catalog, profile)
        # DE44z: ``session_start`` before the prompt's command and hooks.
        catalog.start()
        # DE44za: ``/mcp``'s status and usage as in the ordinary prompt
        # mode, whose notices are dropped (no UI).
        expand = start.expander(
            _NEXT,
            _stderr_line,
            # A form that changes a server would run before the store
            # opened and validates, with no run boundary after it in this
            # process: refused (DE44za review round 1, DE44zh limit).
            mcp=lambda line: catalog.run_mcp(
                line, lambda _kind, _text: None, changes=False
            ),
        )
        # An extension command admits nothing and reads the session it runs
        # in, so it runs once the store is open; every other prompt is
        # expanded, and refused by name, before any session write.
        command = start.hooks is not None and start.hooks.command(prompt) is not None
        text = None if command else expand(prompt)
    except BaseException:
        catalog.close()
        raise
    if selection.kind == "memory":
        try:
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
        try:
            start.apply(sync.configure)
        except BaseException:
            try:
                sync.close()
            finally:
                catalog.close()
            raise
        memory = DurableBackedProductSession(
            sync,
            profile,
            observer,
            _stderr,
            tools=catalog.tools,
            catalog=catalog,
            expand=as_given,
        )
        named = _named(memory, args.session_name)
        return named, _expanded(named, expand, prompt) if command else text
    if selection.action in ("new", "fork"):
        from pipy_harness.native.session_children import publish_startup

        try:
            publish_startup(
                selection,
                profile,
                start.system_prompt,
                args.session_name,
                catalog.tools,
                catalog.agent,
            )
        except BaseException:
            catalog.close()
            raise
    session = open_store(
        selection,
        workspace=workspace,
        provider=profile,
        tools=catalog.tools,
        settings=None,
        resources=None,
        observer=observer,
        diagnostic_sink=_stderr,
        codemode=None,
        tool_search=False,
        mcp=None,
        require_projection=observer is not None,
        switch_model=switch_model,
        catalog=catalog,
        start=lambda _catalog, _profile: start,
        expand=as_given,
    )
    assert isinstance(session, DurableBackedProductSession)
    named = _named(session, args.session_name if selection.action == "open" else None)
    return named, _expanded(named, expand, prompt) if command else text


def _expanded(
    session: DurableBackedProductSession,
    expand: Callable[[str], OrdinaryInput | None],
    prompt: str,
) -> OrdinaryInput | None:
    try:
        return expand(prompt)
    except BaseException:
        session.close()
        raise


def _named(
    session: DurableBackedProductSession, name: str | None
) -> DurableBackedProductSession:
    if name is not None:
        try:
            session.set_session_name(name)
        except BaseException:
            session.close()
            raise
    return session


def _stderr(message: str) -> None:
    sys.stderr.write(message)


def _stderr_line(line: str) -> None:
    sys.stderr.write(f"{line}\n")


class _JsonEvents:
    """Committed ``AgentEvent`` values through the ordinary automation
    serializer, one JSON line each."""

    def __init__(self, writer: Any) -> None:
        from pipy_harness.native.automation.agent_events import (
            AutomationAgentEventAdapter,
        )
        from pipy_harness.native.automation.run_modes import JsonlEventSink

        self.sink = JsonlEventSink(writer)
        self._adapter = AutomationAgentEventAdapter(self.sink)

    def emit(self, event: Any) -> None:
        self._adapter.emit(event)


def _header(selection: Selection) -> dict[str, Any]:
    """The ordinary first JSON line. ``id`` is the outer session ID (a fresh
    one on Memory, ``None`` for a path-bound store); ``timestamp`` is when
    this run started."""
    session_id = selection.session_id
    if selection.kind == "memory":
        session_id = str(uuid.uuid4())
    return {
        "type": "session",
        "version": CURRENT_SESSION_VERSION,
        "id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "cwd": str(selection.workspace.resolve()),
    }


def _answer(messages: tuple[Any, ...]) -> str | None:
    for message in reversed(messages):
        if type(message) is AgentAssistantMessage:
            return message.content.value or None
    return None


def _run(args: Any, app_mode: str, selection: Selection, prompt: str) -> int:
    workspace = selection.workspace.resolve()
    settings, pending = _settings(args, workspace, app_mode)
    try:
        writer = None
        events: _JsonEvents | None = None
        if app_mode == "json":
            from pipy_harness.native.automation.jsonl import JsonlWriter

            writer = JsonlWriter(sys.stdout.buffer)
            events = _JsonEvents(writer)
        session, admitted = _open(args, selection, (settings, pending), events, prompt)
    except HistoryNotProjectable:
        raise _refuse(
            "json_events",
            "use --print for this session (its committed history has a shape "
            "the event projection cannot show yet, so no events would be "
            "written)",
        ) from None
    except DurableProductError as error:
        return _unavailable(error)
    finally:
        # DE44u: the catalog finalized it; a failed start disposes it.
        release(pending)
    try:
        with session:
            result = _submit(session, admitted, selection, writer, events)
    except DurableProductError as error:
        return _unavailable(error)
    except RuntimeError as error:
        print(f"pipy: {error}", file=sys.stderr)
        return 1
    if events is not None and not session.observing:
        # The projection refused a later committed shape: the stream is
        # incomplete although the input ran.
        print(
            "pipy: the committed events could not all be written; "
            "pipy durable resume --format json shows the run",
            file=sys.stderr,
        )
        return 1
    return _report(result, app_mode)


def _submit(
    session: DurableBackedProductSession,
    prompt: OrdinaryInput | None,
    selection: Selection,
    writer: Any,
    events: _JsonEvents | None,
) -> CodingSessionResultSnapshot | None:
    if writer is not None:
        writer.write_line(_header(selection))
    try:
        if prompt is None:
            # Handled before admission (DE44v): no run of its own, as in the
            # ordinary prompt mode; what the command or hooks queued runs
            # (DE44zg).
            return session.run_queued()
        return session.submit_input(prompt)
    finally:
        if writer is not None and events is not None and events.sink.run_started:
            writer.write_line({"type": "agent_settled"})


def _unavailable(error: DurableProductError) -> int:
    print(f"pipy: durable session unavailable: {error.detail}", file=sys.stderr)
    return 1


def _report(result: CodingSessionResultSnapshot | None, app_mode: str) -> int:
    if result is None:
        return 0
    failure = result.provider_failure
    if failure is not None:
        print(
            f"pipy: run failed with {failure.error_type}: {failure.message.value}",
            file=sys.stderr,
        )
        return 1
    if app_mode == "print":
        text = _answer(result.messages)
        if text is not None:
            print(text, file=sys.stdout)
    return 0


__all__ = ["headless_profile", "run_headless_durable"]
