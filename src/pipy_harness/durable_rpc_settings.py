"""The RPC configuration commands over the durable product (DE43c5).

``set_model``, ``cycle_model``, ``set_thinking_level``,
``cycle_thinking_level``, ``set_steering_mode``, ``set_follow_up_mode``,
``set_auto_compaction`` and ``set_auto_retry`` take the ordinary arguments,
answer the ordinary errors for a bad one and call the product's
``configure``: one commit, effective at the next boundary, prepare or failed
attempt, while a run executes and while idle. A model change rebinds the
header's selection and refuses ``busy`` while anything is live. Product
refusals answer their ``DurableProductError`` code.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol

from pipy_harness.native.durable.product_settings import QUEUE_MODES, THINKING_LEVELS
from pipy_harness.native.durable.product_values import DurableProviderProfile

if TYPE_CHECKING:
    from pipy_harness.native.automation.durable_args import DurableCommand
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.ordinary_catalog import OrdinaryCatalog

SETTINGS_COMMANDS = frozenset(
    {
        "set_model",
        "cycle_model",
        "set_thinking_level",
        "cycle_thinking_level",
        "set_steering_mode",
        "set_follow_up_mode",
        "set_auto_compaction",
        "set_auto_retry",
    }
)


class ModelSource(Protocol):
    """Where ``set_model`` and ``cycle_model`` find models: a profile for a
    provider/model (``None`` when unknown) and the available models, in
    catalog order."""

    def profile(self, provider: str, model: str) -> DurableProviderProfile | None: ...

    def available(self) -> list[tuple[str, str]]: ...


class CatalogModels:
    """The command line's catalog: the profile a ``set_model`` or
    ``cycle_model`` builds for a provider/model, and the catalog's models
    with configured auth. With the ordinary route's ``args`` and
    ``settings`` (DE44m) a profile is the ordinary startup's for that model
    (``--api-key`` for its provider only) and the models are scoped by the
    settings' ``enabledModels`` (``--models``) as the ordinary
    ``cycle_model`` scopes them (``scoped``)."""

    def __init__(
        self,
        command: DurableCommand,
        args: Any = None,
        settings: SettingsManager | None = None,
        key_owner: str | None = None,
        *,
        hidden: frozenset[str] = frozenset(),
        catalog: OrdinaryCatalog | None = None,
    ) -> None:
        self._command = command
        # The route's bound catalog: a model of an extension provider runs
        # on the extension's provider (DE44zd).
        self._bound = catalog
        # The providers (lower case) an extension registers: the ordinary
        # catalog has the extension's models in place of their built-in
        # rows, which a durable session cannot run (DE44za).
        self._hidden = hidden
        self._args = args
        self._settings = settings
        # The provider of the startup profile's row: ``--api-key`` is its
        # runtime key (DE44m).
        self._key_owner = key_owner
        self._catalog: ProviderCatalogState | None = None
        self.scoped = False

    def _state(self) -> ProviderCatalogState:
        if self._catalog is None:
            import os

            from pipy_harness.native.catalog_state import ProviderCatalogState

            # ``--api-key`` authenticates the starting provider's models, as
            # in the ordinary model list (DE44m).
            key = getattr(self._args, "api_key", None)
            runtime = None if self._bound is None else self._bound.host._runtime
            # On the ordinary route the activated extensions' providers
            # stand in place of the built-in rows of their names, as in the
            # ordinary catalog (DE44zh).
            self._catalog = ProviderCatalogState(
                env=dict(os.environ),
                runtime_api_key=key,
                runtime_api_key_provider=self._key_owner if key else None,
                extension_providers=() if runtime is None else runtime.providers,
                extension_unregistered_providers=(
                    () if runtime is None else runtime.unregistered_providers
                ),
            )
        return self._catalog

    def _selectable(self, row: NativeModelSpec) -> bool:
        """Whether the ordinary RPC lists ``row`` of configured auth
        (``_rpc_selectable_models``, DE44zh): the ordinary construction
        (``ModelRuntime.construct``: the row ``resolve_spec`` finds, an
        extension provider's port from its factory) builds a tool-capable
        port. The port is built and dropped, as the ordinary session builds
        a detached candidate per listed row. Only on the ordinary route;
        the explicit host lists by auth alone (DE43c5) and never an
        extension provider's model."""
        from pipy_harness.cli import _construction_options_for
        from pipy_harness.native.repl_state import ModelRuntime, NativeModelSelection

        if self._bound is None:
            return row.provider_name.lower() not in self._hidden
        try:
            port = ModelRuntime(self._state()).construct(
                NativeModelSelection(row.provider_name, row.model_id),
                thinking_level=None,
                options=_construction_options_for(self._settings),
            )
            return bool(getattr(port, "supports_tool_calls"))
        except Exception:  # noqa: BLE001 - provider capability boundary, as the ordinary
            return False

    def _row(self, provider: str, model: str) -> NativeModelSpec | None:
        """The catalog row of exactly ``provider``/``model`` (the ordinary
        ``set_model`` compares the selection with the listed ones)."""
        return next(
            (
                row
                for row in self._state().get_all()
                if (row.provider_name, row.model_id) == (provider, model)
            ),
            None,
        )

    def profile(self, provider: str, model: str) -> DurableProviderProfile | None:
        from pipy_harness import durable_cli
        from pipy_harness.native.automation.durable_args import DurableCLIError

        if provider.lower() in self._hidden:
            # A model of an extension's provider: only a listed one, as the
            # ordinary ``set_model`` (DE44zh).
            state, row = self._state(), self._row(provider, model)
            if (
                row is None
                or not state.provider_configured(row.provider_name)
                or not self._selectable(row)
            ):
                return None
        if self._args is not None and self._settings is not None:
            found = self._ordinary(provider, model)
            if (
                found is not None
                and not (provider and model)
                and found._selection[0].lower() in self._hidden
            ):
                # The settings' defaults filled an empty provider or model
                # with an extension's: the ordinary ``set_model`` compares
                # the selection it was given (DE44zd review round 5).
                return None
            return found
        try:
            return durable_cli.build_profile(
                replace(self._command, provider=provider, model=model)
            )
        except DurableCLIError:
            return None

    def _ordinary(self, provider: str, model: str) -> DurableProviderProfile | None:
        from types import SimpleNamespace

        from pipy_harness import headless_durable
        from pipy_harness.product_durable import DurableOrdinaryUnsupported

        args = self._args
        assert self._settings is not None and self._command.workspace is not None
        # Pi gives ``--api-key`` to the starting model's provider alone.
        key = getattr(args, "api_key", None)
        chosen = SimpleNamespace(
            native_provider=provider,
            native_model=model,
            thinking=getattr(args, "thinking", None),
            # The key goes to the row the profile resolves only when that
            # row is of the startup profile's provider (``headless_profile``).
            api_key=key,
            api_key_owner=self._key_owner,
        )
        try:
            if self._bound is not None:
                return headless_durable.route_profile(
                    chosen,
                    self._command.workspace.resolve(),
                    self._settings,
                    self._bound,
                    switched=provider.lower() in self._hidden,
                )
            return headless_durable.headless_profile(
                chosen, self._command.workspace.resolve(), self._settings
            )
        except DurableOrdinaryUnsupported:
            return None

    def listed(self) -> list[tuple[str, str]]:
        """The models the ordinary RPC lists, in catalog order: those of
        configured auth and, on the ordinary route, an extension provider's
        selectable ones (:meth:`_selectable`)."""
        state = self._state()
        # ``--api-key`` counts for its provider alone (``provider_configured``,
        # Pi ``setRuntimeApiKey``): another provider's models get no key.
        rows = [
            s
            for s in state.get_all()
            if state.provider_configured(s.provider_name) and self._selectable(s)
        ]
        return [
            (spec.provider_name, spec.model_id)
            for spec in state.filter_account_models(rows)
        ]

    def models(self, current: tuple[str, str]) -> list[tuple[str, str]]:
        """``get_available_models`` (DE44zh): :meth:`listed`, and the
        current model when it is no catalog row (a custom model id), as the
        ordinary ``_rpc_selectable_models``."""
        found = self.listed()
        if current not in found and self._row(*current) is None:
            found.append(current)
        return found

    def available(self) -> list[tuple[str, str]]:
        from pipy_harness.native.scoped_models import filter_scoped_references

        found = self.listed()
        patterns = [] if self._settings is None else self._settings.get_enabled_models()
        kept = set(filter_scoped_references([f"{p}/{m}" for p, m in found], patterns))
        self.scoped = bool(patterns) and bool(kept)
        return (
            [pm for pm in found if f"{pm[0]}/{pm[1]}" in kept] if self.scoped else found
        )


def argument_error(ctype: str, command: dict[str, Any]) -> str | None:
    """The ordinary RPC's error text for a bad argument, else ``None``."""
    if ctype == "set_steering_mode" and command.get("mode") not in QUEUE_MODES:
        return "invalid steering mode"
    if ctype == "set_follow_up_mode" and command.get("mode") not in QUEUE_MODES:
        return "invalid follow-up mode"
    if ctype == "set_auto_compaction" and type(command.get("enabled")) is not bool:
        return "enabled must be a boolean"
    if ctype == "set_auto_retry" and type(command.get("enabled")) is not bool:
        return "set_auto_retry requires an exact boolean enabled"
    if ctype == "set_thinking_level":
        level = command.get("level")
        if type(level) is not str or level not in THINKING_LEVELS:
            return f"unknown thinking level: {level}"
    if ctype == "set_model" and not (
        isinstance(command.get("provider"), str)
        and isinstance(command.get("modelId"), str)
    ):
        return "unknown provider/model"
    return None


def setting(ctype: str, command: dict[str, Any]) -> dict[str, Any]:
    """The ``configure`` option a plain setting command sets."""
    if ctype == "set_steering_mode":
        return {"steering_mode": command["mode"]}
    if ctype == "set_follow_up_mode":
        return {"follow_up_mode": command["mode"]}
    if ctype == "set_auto_compaction":
        return {"auto_compaction": command["enabled"]}
    if ctype == "set_auto_retry":
        return {"auto_retry": command["enabled"]}
    return {"thinking": command["level"]}


def next_level(spec: NativeModelSpec | None, current: str) -> str | None:
    """Pi ``cycleThinkingLevel``: ``None`` for a model without reasoning."""
    from pipy_harness.native.thinking import (
        available_thinking_levels,
        next_thinking_level,
    )

    if spec is None or not spec.reasoning:
        return None
    return next_thinking_level(available_thinking_levels(spec), current)


def switched(profile: DurableProviderProfile, thinking: str) -> dict[str, Any]:
    """The ``configure`` options of a model switch: the profile and, as Pi
    ``setModel`` re-applies it, the carried ``thinking`` level clamped to
    the new model, stored so the new profile's own startup level does not
    replace it (DE44zh review rounds 1 and 2)."""
    from pipy_harness.native.thinking import clamp_thinking_level

    return {
        "profile": profile,
        "thinking": clamp_thinking_level(profile._driver.spec, thinking),
    }


def next_model(
    available: list[tuple[str, str]], current: tuple[str, str]
) -> tuple[str, str] | None:
    """The model after ``current`` (the first when it is not listed);
    ``None`` with fewer than two."""
    if len(available) < 2:
        return None
    index = available.index(current) if current in available else -1
    return available[(index + 1) % len(available)]


def model(provider: str, model_id: str) -> dict[str, str]:
    return {"provider": provider, "id": model_id}
