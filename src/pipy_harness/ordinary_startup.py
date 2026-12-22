"""How an ordinary command line starts a durable session.

The print and JSON, terminal and RPC routes (``headless_durable``,
``tui_durable``, ``rpc_durable``) resolve a start alike, before any session
write:

* the settings and the project trust the ordinary startup resolves
  (:func:`startup_settings`), with the extension batch a ``project_trust``
  decision activated, which the caller releases (:func:`release`);
* the provider profile of the ordinary selection (:func:`startup_profile`),
  over the bound catalog (:func:`route_profile`), and which model an existing
  store continues with (:func:`session_profile`);
* the start their flags compose (:func:`start_composer`);
* and, on the two routes that drive the asynchronous product, the selected
  store or Memory session opened with that start (:func:`open_selected`).

``migrate stage`` resolves its settings here too (:func:`resolved_settings`).
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from pipy_harness.durable_product_api import (
    DurableProductSession,
    create_memory_product_session,
    open_reporting_product_session,
)
from pipy_harness.durable_product_store import ModelSwitch, ToolCatalogNotBound
from pipy_harness.native.automation.durable_args import DurableCLIError
from pipy_harness.native.durable.agent_settings import HarnessSettings, SettingsSource
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.product_values import DurableProviderProfile
from pipy_harness.ordinary_start import LEGACY, DurableOrdinaryUnsupported

if TYPE_CHECKING:
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.durable.reports import OnReport
    from pipy_harness.native.extensions.contracts import ExtensionActivationBatch
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.session_selection import Selection
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.ordinary_catalog import OrdinaryCatalog
    from pipy_harness.ordinary_start import OrdinaryStart


def check_tool_budget(args: Any) -> None:
    """The ordinary range check, so an invalid value fails as it does there;
    the start stores the budget (DE44m)."""
    from pipy_harness.native.agent.loop_policy import MAX_AGENT_TOOL_BUDGET

    if args.tool_budget < 1 or args.tool_budget > MAX_AGENT_TOOL_BUDGET:
        raise ValueError(
            "--tool-budget must be in "
            f"[1, {MAX_AGENT_TOOL_BUDGET}]; got {args.tool_budget}"
        )


def check_input_runtime(args: Any, workspace: Path) -> None:
    """The ordinary startup check of an explicit ``--input-runtime``, against
    the selected session's workspace."""
    from pipy_harness.native.repl_input import validate_native_repl_input_runtime

    validate_native_repl_input_runtime(
        input_stream=sys.stdin,
        error_stream=sys.stderr,
        input_runtime=args.input_runtime,
        workspace=workspace,
    )


def startup_settings(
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
    from pipy_harness.durable_host_agent import diagnostic_line
    from pipy_harness.native.extensions.activation import (
        _dispose_activation_results,
        _report_activation_cleanup,
    )

    _report_activation_cleanup(
        _dispose_activation_results(pending.activated),
        lambda line: print(diagnostic_line(line), file=sys.stderr),
    )


def startup_profile(
    args: Any, workspace: Path, settings: SettingsManager
) -> DurableProviderProfile:
    """The durable provider profile of the ordinary selection: the CLI's
    provider and model, else the settings' defaults; the thinking level as
    the ordinary startup resolves and clamps it. Tests replace this
    function to inject an offline transport."""
    from pipy_harness.cli import _construction_options_for
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.repl.turn_leaves import pricing_from_cost

    provider, model = _selected_model(args, settings)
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
        raise DurableOrdinaryUnsupported(
            "provider",
            "pass --native-provider and --native-model of a catalog model, or "
            "set defaultProvider and defaultModel (the stored /model default "
            f"and the fake provider are not bound), {LEGACY}",
        )
    assert catalog.auth_store is not None
    owner = getattr(args, "api_key_owner", None)
    if owner is not None and spec.provider_name != owner:
        # Another provider's model (RPC ``set_model``/``cycle_model``): the
        # key belongs to the startup row's provider alone.
        api_key = None
    return DurableProviderProfile(
        spec,
        auth_path=catalog.auth_store.path.absolute(),
        env=environment,
        runtime_api_key=api_key or None,
        config=catalog._models_json_auth(spec.provider_name),
        thinking=_level(args, settings, spec),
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
    every other model is :func:`startup_profile`'s, refused by name when
    the extension hides its built-in row (``OrdinaryCatalog.provider_profile``).
    ``switched`` (RPC ``set_model``, DE44zh): the selection names a row of
    an extension's provider ``CatalogModels`` proved selectable, taken as
    the ordinary switch takes it (``OrdinaryCatalog.switched_model``)."""
    from pipy_harness.cli import _construction_options_for
    from pipy_harness.native.auth_store import default_auth_store_path

    provider, model = _selected_model(args, settings)
    spec = (
        catalog.switched_model(provider or "", model or "")
        if switched
        else catalog.extension_model(provider, model)
    )
    if spec is None:
        return catalog.provider_profile(startup_profile(args, workspace, settings))
    # The factory reads its own environment; no key, no models.json auth.
    return DurableProviderProfile(
        spec,
        auth_path=default_auth_store_path().absolute(),
        env=dict(os.environ),
        thinking=_level(args, settings, spec),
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


def _selected_model(
    args: Any, settings: SettingsManager
) -> tuple[str | None, str | None]:
    """The CLI's provider and model, else the settings' defaults."""
    from pipy_harness.cli import _settings_str

    defaults = settings.merged_file_settings()
    return (
        args.native_provider or _settings_str(defaults, "defaultProvider"),
        args.native_model or _settings_str(defaults, "defaultModel"),
    )


def _level(args: Any, settings: SettingsManager, spec: NativeModelSpec) -> str:
    """The thinking level the ordinary startup resolves, clamped to ``spec``."""
    from pipy_harness.cli import _startup_thinking_level, _validated_thinking_level
    from pipy_harness.native.thinking import clamp_thinking_level

    given = _validated_thinking_level(args.thinking)
    return clamp_thinking_level(spec, _startup_thinking_level(given, settings))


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


def harness_settings(settings: SettingsManager | None) -> SettingsSource:
    """The ``compaction.*`` settings (and ``retry.*`` for the summary
    request) of an ordinary session, read at each use, so ``/reload`` and
    ``/settings`` apply; without ``settings`` (an SDK caller's) their
    defaults, as the ordinary session has. An invalid budget value takes its
    default. No background compaction starts: like the ordinary run, a
    session compacts only when its next request needs the room."""

    def current() -> HarnessSettings:
        if settings is None:
            return HarnessSettings(compaction={"backgroundTokens": 0})
        reserve = settings.get_compaction_reserve_tokens()
        given = settings.effective().get("compaction")
        window = given.get("contextWindow") if isinstance(given, dict) else None
        retry = _generation_retry(settings)
        return HarnessSettings(
            compaction={
                "enabled": settings.get_compaction_enabled(),
                "reserveTokens": reserve if reserve >= 0 else None,
                "keepRecentTokens": max(
                    0, settings.get_compaction_keep_recent_tokens()
                ),
                "backgroundTokens": 0,
                "contextWindow": window if type(window) is int and window > 0 else None,
            },
            retry={
                "enabled": retry.enabled,
                "maxRetries": retry.max_retries,
                "baseDelayMs": retry.base_delay_ms,
                "maxAgentDelayMs": retry.max_agent_delay_ms,
            },
        )

    return current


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
        from pipy_harness.ordinary_start import ordinary_start

        return ordinary_start(
            workspace,
            profile,
            catalog,
            settings=settings,
            resources=_resource_options_from_args(args),
            load_context_files=not getattr(args, "no_context_files", False),
            system_prompt_source=getattr(args, "system_prompt", None),
            append_sources=getattr(args, "append_system_prompt", None),
            tool_budget=args.tool_budget,
        )

    return compose


async def open_selected(
    args: Any,
    selection: Selection,
    profile: DurableProviderProfile,
    start: OrdinaryStart,
    catalog: OrdinaryCatalog,
    on_report: OnReport,
    switch_model: ModelSwitch,
) -> DurableProductSession:
    """The selected session, opened over the bound ``catalog`` with the
    start's prompt and budget stored before any admission (DE44m): Memory, a
    new or forked store published first, or an existing one under its exact
    binding, changed to ``profile``'s model as ``switch_model`` allows. A refusal closes what it opened; the catalog stays the
    caller's."""
    from pipy_harness.native.session_children import publish_startup
    from pipy_harness.ordinary_session_transition import configured, named

    workspace = selection.workspace.resolve()
    if selection.kind == "memory":
        product = await create_memory_product_session(
            workspace=workspace,
            profile=profile,
            tools=catalog.tools,
            system_prompt=start.system_prompt,
            on_report=on_report,
            tool_stops=True,
            agent=catalog.agent,
            settings=harness_settings(catalog.settings),
        )
        return await named(await configured(product, start), args.session_name)
    assert selection.path is not None
    binding, name = selection.binding, None
    if selection.action == "open":
        name = args.session_name
    else:
        await asyncio.to_thread(
            publish_startup,
            selection,
            profile,
            start.system_prompt,
            args.session_name,
            catalog.tools,
            catalog.agent,
        )
        binding = (selection.session_id, None)
    try:
        product = await open_reporting_product_session(
            on_report,
            selection.path,
            workspace=workspace,
            profile=profile,
            tools=catalog.tools,
            agent=catalog.agent,
            expected_binding=binding,
            require_bound_tools=True,
            switch_model=switch_model,
            history_agent=catalog.history_agent,
            settings=harness_settings(catalog.settings),
        )
    except ToolCatalogNotBound:
        # A store bound with other tools, or with tools but without the
        # ordinary stops (the explicit SDK's).
        raise DurableCLIError("tools", exit_code=1) from None
    return await named(await configured(product, start), name)
