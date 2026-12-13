"""Model, sign-in and settings commands of the ordinary durable terminal
(DE44zk).

The ordinary editor's ``/model``, ``/login``, ``/logout`` and ``/settings``
and its model and thinking hotkeys act on a ``NativeReplProviderState``
(selection, catalog, credentials and the saved ``/model`` default). The
durable terminal keeps the same state for what it shows and resolves, and
applies every model or thinking change to the durable session the way RPC
``set_model`` does (``product.configure``: one commit, effective at the
next run boundary, stored with the store). Before the session's store
exists (a first start without a configured provider) a change only selects
the profile its first prompt opens the store with; nothing is written
before that prompt.

Startup takes the model as the ordinary interactive start does: the CLI's
provider and model, else the settings' defaults, else the saved ``/model``
default, else a provider the environment or a stored login makes
available; a reopened store without a CLI model runs on the model stored
with it (the ordinary resume restores the session's model). Without any,
a new session starts without a model.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.durable_rpc_settings import CatalogModels, next_level, switched
from pipy_harness.native.durable.product_values import DurableProviderProfile
from pipy_harness.native.repl.provider_selection import (
    RpcConfigurationResult,
    RpcConfigurationSnapshot,
)
from pipy_harness.native.repl_state import NativeModelSelection, NativeReplProviderState
from pipy_harness.native.ui.components.custom_editor import (
    HOTKEY_MODEL_CYCLE_NEXT,
    HOTKEY_MODEL_CYCLE_PREV,
    HOTKEY_MODEL_SELECT,
    HOTKEY_THINKING_CYCLE,
    HOTKEY_TOGGLE_THINKING,
    HOTKEY_TOGGLE_TOOLS,
)
from pipy_harness.sdk import DurableProductError, DurableProductSession

if TYPE_CHECKING:
    from pipy_harness.durable_tui import DurableTerminalSession
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.session_selection import Selection
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.native.tui import TerminalUi
    from pipy_harness.ordinary_catalog import OrdinaryCatalog
    from pipy_harness.product_durable import OrdinaryStart

# Shown at connect when no model is configured (the store is not created).
NO_MODEL = (
    "No model is configured yet: /login signs in to a provider and /model "
    "chooses a model. Nothing is stored until the first prompt runs."
)
# A prompt typed before a model is configured; nothing is sent or stored.
NO_MODEL_PROMPT = (
    "No model is configured, so the prompt was not sent: choose one with "
    "/model (after /login if needed)."
)
# A command that reads or changes the session's store before it exists.
NOT_STARTED = "Nothing is stored yet: this session starts with its first prompt."
COMMANDS = frozenset({"/model", "/login", "/logout", "/settings"})


@dataclass(slots=True)
class TerminalModels:
    """What the ordinary terminal's model commands act on (DE44zk).

    ``profile`` is the profile the session's store opens with (``None``:
    no model yet, the store is not created); ``thinking`` a level chosen
    before the store exists; ``start`` the ordinary start composed by the
    open. ``refuse`` is the route's refusal of a model its hooks cannot run
    on (``OrdinaryCatalog.refuse_agent_start``, raising ``ValueError``)."""

    state: NativeReplProviderState
    source: CatalogModels
    settings: SettingsManager
    refuse: Callable[[DurableProviderProfile], None]
    profile: DurableProviderProfile | None
    thinking: str | None = None
    start: OrdinaryStart | None = None

    def composed(
        self, compose: Callable[[DurableProviderProfile], OrdinaryStart]
    ) -> OrdinaryStart | None:
        """The start over the profile, composed once; ``None`` without a
        model."""
        if self.profile is not None and self.start is None:
            self.start = compose(self.profile)
        return self.start

    async def chosen_level(
        self, product: DurableProductSession
    ) -> DurableProductSession:
        """``product`` opened, with a level chosen before its store existed."""
        if self.thinking is not None:
            await product.configure(thinking=self.thinking)
            self.thinking = None
        return product


def startup_models(
    args: Any,
    selection: Selection,
    workspace: Path,
    settings: SettingsManager,
    catalog: OrdinaryCatalog,
) -> TerminalModels:
    """The ordinary interactive start's model over the bound ``catalog``;
    ``provider`` refusals only where the ordinary start would also fail or
    where a session file would be written without a model (a startup
    ``--fork``)."""
    from pipy_harness import headless_durable
    from pipy_harness.product_durable import DurableOrdinaryUnsupported

    stored = None
    if selection.action == "open" and not (args.native_provider or args.native_model):
        stored = _stored_model(selection, workspace)
    profile: DurableProviderProfile | None
    if stored is not None:
        chosen = _chosen(args, *stored)
        profile = headless_durable.route_profile(chosen, workspace, settings, catalog)
    else:
        try:
            profile = headless_durable.route_profile(args, workspace, settings, catalog)
        except DurableOrdinaryUnsupported as refused:
            if refused.capability != "provider" or args.native_provider == "fake":
                raise
            found = _ordinary_selection(args, settings, catalog)
            if found is None:
                raise
            if found.provider_name == "fake":
                # ``--api-key`` is the starting model's key (Pi
                # ``setRuntimeApiKey``): without one it belongs to no
                # provider, so the start still names the model.
                if selection.action not in ("new", "ephemeral") or getattr(
                    args, "api_key", None
                ):
                    raise
                profile = None
            else:
                chosen = _chosen(args, found.provider_name, found.model_id)
                profile = headless_durable.route_profile(
                    chosen, workspace, settings, catalog
                )
    source = CatalogModels(
        cast(Any, SimpleNamespace(workspace=workspace)),
        args,
        settings,
        None if profile is None else profile._selection[0],
        hidden=catalog.hidden_providers(),
        catalog=catalog,
    )
    rows = source._state()
    # ``--api-key`` is the starting provider's key in a durable profile
    # (DE44m): once the start chose that provider (with the ordinary
    # availability, above), the editor's availability (the resolver, the
    # selector, the cycle, the settings view and picker) counts the key for
    # it alone, where the ordinary one counts it for every provider.
    rows.provider_available = rows.provider_configured  # type: ignore[method-assign]
    state = _provider_state(args, settings, source)
    if profile is not None:
        state.replace_selection(NativeModelSelection(*profile._selection[:2]))
        state.assign_thinking_level(profile._driver.thinking or "off")
    return TerminalModels(state, source, settings, catalog.refuse_agent_start, profile)


def _chosen(args: Any, provider: str, model: str) -> SimpleNamespace:
    return SimpleNamespace(
        native_provider=provider,
        native_model=model,
        thinking=getattr(args, "thinking", None),
        api_key=getattr(args, "api_key", None),
    )


def _stored_model(selection: Selection, workspace: Path) -> tuple[str, str] | None:
    """The provider and model stored with an existing store, read without
    a writer; ``None`` when it cannot be read (the open then reports)."""
    from pipy_harness.durable_viewer import open_durable_viewer

    if selection.path is None:
        return None
    try:
        viewer = open_durable_viewer(selection.path, workspace=workspace)
    except Exception:  # noqa: BLE001 - the open reports the store's refusal
        return None
    try:
        return viewer.model
    finally:
        viewer.close()


def _ordinary_selection(
    args: Any, settings: SettingsManager, catalog: OrdinaryCatalog
) -> NativeModelSelection | None:
    """The ordinary terminal's startup selection without a CLI or settings
    model (``_tool_repl_adapter_for``): the saved ``/model`` default, else
    an available provider's default model, else ``fake`` (no model);
    ``None`` when the ordinary start would refuse the CLI's model."""
    from pipy_harness.cli import _fallback_default_selection, _settings_str
    from pipy_harness.native.repl_state import (
        NativeDefaultsStore,
        default_native_defaults_path,
        default_selection_for,
        normalize_repl_fake_selection,
    )

    source = CatalogModels(
        cast(Any, SimpleNamespace()), args, settings, catalog=catalog
    )
    state = _provider_state(args, settings, source)
    # The CLI's model over the settings' defaults, as the ordinary start
    # resolves them together (``eff_native_provider``/``eff_native_model``).
    file_settings = settings.merged_file_settings()
    provider = args.native_provider or _settings_str(file_settings, "defaultProvider")
    model = args.native_model or _settings_str(file_settings, "defaultModel")
    named = provider is not None or model is not None
    try:
        found = default_selection_for(
            native_provider=provider,
            native_model=model,
            defaults_store=(
                None if named else NativeDefaultsStore(default_native_defaults_path())
            ),
            rows=state._catalog.get_all(),
        )
    except ValueError:
        return None
    if named:
        return found
    if not state.provider_available(found.provider_name):
        found = _fallback_default_selection(state)
    return normalize_repl_fake_selection(found)


def _provider_state(
    args: Any, settings: SettingsManager, source: CatalogModels
) -> NativeReplProviderState:
    """The ordinary editor's provider state over the route's catalog (its
    rows, credentials and saved ``/model`` default)."""
    from pipy_harness.cli import (
        _construction_options_for,
        _startup_thinking_level,
        _validated_thinking_level,
    )
    from pipy_harness.native.repl_state import (
        ModelRuntime,
        NativeDefaultsStore,
        default_native_defaults_path,
    )

    return NativeReplProviderState(
        selection=NativeModelSelection("fake", "fake-tools"),
        construction_options=_construction_options_for(settings),
        defaults_store=NativeDefaultsStore(default_native_defaults_path()),
        device_id_provider=settings.get_or_create_device_id,
        model_runtime=ModelRuntime(catalog=source._state()),
        thinking_level=_startup_thinking_level(
            _validated_thinking_level(getattr(args, "thinking", None)), settings
        ),
    )


class Configuration:
    """``/model``, ``/login``, ``/logout``, ``/settings`` and the model and
    thinking hotkeys of one durable terminal session (DE44zk). Runs on the
    main thread between runs; product calls go through the session's loop
    thread."""

    def __init__(self, session: DurableTerminalSession, models: TerminalModels):
        from pipy_harness.native.prompt_history import PromptHistoryStore

        self._session = session
        self._models = models
        # The ordinary prompt recall store; the settings' toggle wins, as in
        # the ordinary composition (``repl/wiring``).
        self.history = PromptHistoryStore()
        if models.settings.get_prompt_history_enabled() and not self.history.enabled:
            self.history.set_enabled(True)

    def started(self, ui: TerminalUi) -> None:
        """The editor's saved thinking fold and prompt recall, as the
        ordinary editor starts with them."""
        components = ui.components
        components.transcript.set_thinking_hidden(
            self._models.settings.get_hide_thinking_block()
        )
        if self.history.enabled:
            components.input_editor.load_history(self.history.entries())

    async def opened(self) -> None:
        """The model and level the opened store keeps, shown by the
        selectors and the settings dialog (a reopened store's saved level)."""
        product = self._session._product
        assert product is not None
        configured = await product.configuration()
        state = self._models.state
        state.replace_selection(
            NativeModelSelection(configured.provider, configured.model)
        )
        state.assign_thinking_level(configured.thinking)

    # -- dispatch -------------------------------------------------------------

    def line(self, text: str) -> bool:
        """Run ``text`` if it is one of these commands; whether it was."""
        command, _, argument = text.strip().partition(" ")
        if command not in COMMANDS:
            return False
        argument = argument.strip()
        if command == "/model":
            self._model(argument)
        elif command == "/settings":
            self._settings()
        else:
            self._notice(self._auth(command[1:], argument))
        return True

    def hotkey(self, marker: str) -> bool:
        """Run an editor hotkey; whether it was one of these."""
        from pipy_harness.native.repl.view_actions import (
            cycle_thinking_level_action,
            toggle_view_fold,
        )

        ui = self._session._editor()
        if marker in (HOTKEY_TOGGLE_TOOLS, HOTKEY_TOGGLE_THINKING):
            toggle_view_fold(
                marker,
                terminal_ui=ui,
                error_stream=sys.stderr,
                settings=self._models.settings,
            )
        elif marker == HOTKEY_THINKING_CYCLE:
            cycle_thinking_level_action(
                self._models.state,
                terminal_ui=ui,
                error_stream=sys.stderr,
                cycle_thinking_level=self._cycle_thinking,
            )
        elif marker == HOTKEY_MODEL_SELECT:
            self._model("")
        elif marker in (HOTKEY_MODEL_CYCLE_NEXT, HOTKEY_MODEL_CYCLE_PREV):
            self._cycle_model(forward=marker == HOTKEY_MODEL_CYCLE_NEXT)
        else:
            return False
        return True

    # -- the durable side -----------------------------------------------------

    def _call(self, work: Callable[[], Any]) -> Any:
        return self._session._worker.schedule(work).result()

    async def _current(self) -> tuple[str, NativeModelSpec | None]:
        """The effective thinking level and the model's catalog row."""
        product = self._session._product
        if product is not None:
            configured = await product.configuration()
            profile = product._profile
            return configured.thinking, (
                None if profile is None else profile._driver.spec
            )
        models = self._models
        if models.profile is None:
            # No model yet: the startup level the first one is given.
            return models.thinking or models.state.thinking_level or "off", None
        driver = models.profile._driver
        return models.thinking or driver.thinking or "off", driver.spec

    async def _apply(self, profile: DurableProviderProfile, level: str | None) -> str:
        """The model switch of RPC ``set_model``: the new profile and the
        carried (or named) level clamped to it; the level it took."""
        thinking, _spec = await self._current()
        options = switched(profile, level or thinking)
        product = self._session._product
        if product is None:
            self._models.profile = options["profile"]
            self._models.thinking = options["thinking"]
        else:
            await product.configure(**options)
        return cast(str, options["thinking"])

    def switch(self, reference: str, *, persist: bool) -> tuple[bool, str]:
        """The ordinary model switch (``ProviderMutationEffects.switch_model``):
        the reference resolved as the ordinary editor resolves it, then the
        durable session's; ``persist`` also saves the ``/model`` default."""
        models = self._models
        state = models.state
        refused = self._read_only()
        if refused is not None:
            return False, refused
        selection, level, message = state._resolve_model_reference(reference)
        if selection is None:
            return False, message
        profile = models.source.profile(selection.provider_name, selection.model_id)
        if profile is None:
            return False, (
                f"pipy: {selection.reference} cannot run in a durable session; "
                "selection unchanged."
            )
        try:
            models.refuse(profile)
        except ValueError as error:
            return False, f"pipy: {error}; selection unchanged."
        try:
            thinking = self._call(lambda: self._apply(profile, level))
        except DurableProductError as error:
            return False, (
                f"pipy: durable session refused ({error.code}); selection unchanged."
            )
        state.replace_selection(selection)
        state.assign_thinking_level(thinking)
        if persist:
            state._save_default(selection)
            failed = state.flush_pending_default()
            if failed is not None:
                message = f"{message}\n{failed}"
        return True, message

    def _read_only(self) -> str | None:
        """Why the session takes no change: a store the terminal turned
        read-only (a history the view refuses), or a migrated one whose
        imported history cannot be seeded, known at the open before any
        prompt (its first write must be its seed)."""
        from pipy_harness.durable_tui import MIGRATED_READ_ONLY

        session = self._session
        product = session._product
        if product is None:
            return None
        if session._view_refused():
            return f"pipy: {session._read_only_reason}"
        if product.imported_refusal is not None:
            return "pipy: " + MIGRATED_READ_ONLY.format(reason=product.imported_refusal)
        return None

    def _cycle_thinking(self) -> RpcConfigurationResult | None:
        """Pi ``cycleThinkingLevel``: ``None`` for a model without reasoning."""
        refused = self._read_only()
        if refused is not None:
            return RpcConfigurationResult(
                False, diagnostic=refused.removeprefix("pipy: ")
            )
        try:
            level = self._call(self._next_level)
        except DurableProductError as error:
            return RpcConfigurationResult(False, diagnostic=error.code)
        if level is None:
            return None
        state = self._models.state
        state.assign_thinking_level(level)
        return RpcConfigurationResult(
            True, RpcConfigurationSnapshot(state.current_selection(), level), True
        )

    async def _next_level(self) -> str | None:
        thinking, spec = await self._current()
        level = next_level(spec, thinking)
        if level is None:
            return None
        product = self._session._product
        if product is None:
            self._models.thinking = level
        else:
            await product.configure(thinking=level)
        return level

    # -- the commands ---------------------------------------------------------

    def _notice(self, text: str) -> None:
        """A notice in the editor; in line mode stderr lines sanitized as the
        ordinary line REPL's ``emit_diagnostic`` (DE44zm review round 3:
        stored settings and model references never reach the terminal as
        control sequences)."""
        if self._session._editor() is None:
            from pipy_harness.native.session_tree_commands import (
                sanitize_label_text,
            )

            text = "\n".join(sanitize_label_text(line) for line in text.splitlines())
        self._session.notice(text)

    def _error(self, message: str) -> None:
        """Pi ``showError``: ``Error: …`` in the editor, the notice in line
        mode (the ordinary line REPL prints the message)."""
        if self._session._editor() is None:
            self._notice(message)
        else:
            self._session._transcript.add_error(
                f"Error: {message.removeprefix('pipy: ')}"
            )

    def _model(self, argument: str) -> None:
        """The ordinary ``/model``: in the editor an exact reference
        switches for the session, else the selector opens (its save key
        also saves the default); in line mode a reference switches and
        saves, a bare one prints the settings view."""
        from pipy_harness.native.model_resolver import find_exact_model_reference
        from pipy_harness.native.repl.selector_actions import (
            model_choice,
            scoped_model_specs,
            usable_model_specs,
        )
        from pipy_harness.native.ui.components.search_selectors import (
            ModelChoice,
            ModelSearchSelector,
        )

        ui = self._session._editor()
        state = self._models.state
        if ui is None:
            if argument:
                self._notice(self.switch(argument, persist=True)[1])
            else:
                self._settings_lines()
            return
        available = usable_model_specs(state)
        scoped = scoped_model_specs(
            self._models.settings.get_enabled_models(), available
        )
        if argument:
            match = find_exact_model_reference(argument, scoped or available)
            if match is not None:
                self._switched(match.provider_name, match.model_id, persist=False)
                return
        current = state.current_selection()
        default = state.saved_default_selection()
        selector = ModelSearchSelector(
            models=[model_choice(spec) for spec in available],
            scoped_models=[model_choice(spec) for spec in scoped],
            current=ModelChoice(current.provider_name, current.model_id, ""),
            default=(
                None
                if default is None
                else ModelChoice(default.provider_name, default.model_id, "")
            ),
            keys=ui.components.modals.selector_keys("app.models.save"),
            initial_search=argument,
        )
        closed = ui.components.modals.run_search_selector(selector)
        if isinstance(closed.value, ModelChoice):
            self._switched(
                closed.value.provider, closed.value.model_id, persist=closed.save
            )

    def _switched(self, provider: str, model: str, *, persist: bool) -> None:
        ok, message = self.switch(f"{provider}/{model}", persist=persist)
        if not ok:
            self._error(message)
            return
        self._notice(
            f"Default model: {provider}/{model}" if persist else f"Model: {model}"
        )
        for failed in message.splitlines()[1:]:
            # The default could not be saved (``flush_pending_default``).
            self._notice(failed)

    def _cycle_model(self, *, forward: bool) -> None:
        """Ctrl+P and Shift+Ctrl+P: the ordinary ``/scoped-models next`` and
        ``prev`` over the available models in the ``enabledModels`` scope,
        saved as the default."""
        from pipy_harness.native.scoped_models import (
            filter_scoped_references,
            next_reference,
        )

        state = self._models.state
        references = [
            option.selection.reference
            for option in state.model_options()
            if option.available
        ]
        scoped = filter_scoped_references(
            references, self._models.settings.get_enabled_models()
        )
        target = next_reference(
            scoped, state.current_selection().reference, forward=forward
        )
        if target is None:
            self._notice("pipy: no models available to cycle.")
            return
        self._notice(self.switch(target, persist=True)[1])

    def _auth(self, action: str, argument: str) -> str:
        """The ordinary ``apply_auth_change``: the sign-in on this terminal
        (the editor suspended around it); the durable session keeps its
        model, and without a store a logout of the selected provider leaves
        no model."""
        from pipy_harness.capture import sanitize_text
        from pipy_harness.native.repl_state import normalize_repl_fake_selection

        state = self._models.state
        provider = argument or "openai-codex"
        ui = self._session._editor()
        try:
            if action == "login":
                if ui is None:
                    _ok, message = state.login(
                        provider, input_stream=sys.stdin, output_stream=sys.stderr
                    )
                else:
                    with ui.components.screen.external_io_suspension():
                        _ok, message = state.login(
                            provider, input_stream=sys.stdin, output_stream=sys.stderr
                        )
            else:
                _ok, message = state.logout(provider)
        except Exception as exc:  # noqa: BLE001 - report, never crash the session
            message = (
                f"pipy: {provider} {action} failed with "
                f"{type(exc).__name__}: {sanitize_text(str(exc))}"
            )
        state.replace_selection(
            normalize_repl_fake_selection(state.current_selection())
        )
        models = self._models
        profile = models.profile if self._session._product is None else None
        if profile is not None and state.current_selection().provider_name == "fake":
            # A logout reset the selection the store would open with.
            models.profile, models.thinking = None, None
        elif self._session._product is not None:
            # The durable session keeps its model; the editor shows it.
            selected = self._call(self._selected)
            state.replace_selection(NativeModelSelection(*selected))
        failed = state.flush_pending_default()
        return message if failed is None else f"{message}\n{failed}"

    async def _selected(self) -> tuple[str, str]:
        product = self._session._product
        assert product is not None
        configured = await product.configuration()
        return configured.provider, configured.model

    def _settings(self) -> None:
        """The ordinary ``/settings``: the dialog in the editor, whose model,
        sign-in and thinking actions are this session's; the settings view
        in line mode."""
        from pipy_harness.native.repl.settings_actions import drive_settings_dialog

        ui = self._session._editor()
        if ui is None:
            self._settings_lines()
            return
        drive_settings_dialog(
            ui,
            self.history,
            provider=cast(Any, None),
            provider_state=self._models.state,
            apply_model_selection=lambda reference: self.switch(
                reference, persist=True
            ),
            apply_auth_change=self._auth,
            cycle_thinking_level=self._cycle_thinking,
            settings=self._models.settings,
            error_stream=sys.stderr,
        )

    def _settings_lines(self) -> None:
        from pipy_harness.native.repl.settings_actions import (
            tool_loop_settings_overlay_lines,
        )

        for line in tool_loop_settings_overlay_lines(
            self._models.settings,
            provider=cast(Any, None),
            provider_state=self._models.state,
        ):
            self._notice(line)


__all__ = [
    "NO_MODEL",
    "NO_MODEL_PROMPT",
    "NOT_STARTED",
    "Configuration",
    "TerminalModels",
    "startup_models",
]
