"""Central provider/model catalog state (built-in + models.json + auth).

Ties together the built-in catalog, the ``models.json`` overlay
(:class:`ModelCatalog`), and the :class:`AuthStore` so every user-facing
surface — ``--list-models``, the ``/model`` selector, ``--models`` cycling, and
initial-model selection — reads one catalog with one availability gate.

The pipy analogue of how Pi's ``ModelRegistry`` exposes
``getAll``/``getAvailable``/``find`` over a single merged model list.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from pipy_harness.native.auth_store import (
    AuthStatus,
    AuthStore,
    AuthStoreReloadValue,
    ProviderAuthRequestConfig,
    provider_auth_status,
)
from pipy_harness.native.auth_store import (
    provider_available as _auth_provider_available,
)
from pipy_harness.native.catalog import ContextWindowSource, NativeModelSpec
from pipy_harness.native.extension_types import RegisteredProvider
from pipy_harness.native.models_json import (
    ModelCatalog,
    ModelCatalogRefreshValue,
    ProviderConfig,
    _ModelRowsModifier,
    default_models_json_path,
)
from pipy_harness.native.oauth_providers import (
    PER_REQUEST_OAUTH_PROVIDERS,
    GitHubCopilotOAuthProvider,
    OAuthCredentialCache,
)

if TYPE_CHECKING:
    from pipy_harness.native.oauth_providers import _OAuthModelModifierProvider


def format_token_count(count: int) -> str:
    """Pi's ``formatTokenCount``: 200000 -> "200K", 1000000 -> "1M"."""

    if count >= 1_000_000:
        millions = count / 1_000_000
        return f"{int(millions)}M" if millions.is_integer() else f"{millions:.1f}M"
    if count >= 1_000:
        thousands = count / 1_000
        return f"{int(thousands)}K" if thousands.is_integer() else f"{thousands:.1f}K"
    return str(count)


def _fuzzy_match(haystack: str, needle: str) -> bool:
    """Case-insensitive subsequence match (Pi's fuzzyFilter analogue)."""

    haystack = haystack.lower()
    needle = needle.lower()
    pos = 0
    for char in needle:
        if char == " ":
            continue
        pos = haystack.find(char, pos)
        if pos == -1:
            return False
        pos += 1
    return True


def _default_first(
    models: tuple[str, ...], default_model: str | None
) -> tuple[str, ...]:
    if default_model is None or default_model not in models:
        return tuple(models)
    return (default_model, *(model for model in models if model != default_model))


def _derive_extension_provider_overlay_maps(
    providers: tuple[RegisteredProvider, ...],
    unregistered: tuple[str, ...],
) -> tuple[
    MappingProxyType[str, RegisteredProvider],
    MappingProxyType[str, RegisteredProvider],
]:
    """Purely derive immutable visible and OAuth provider overlay maps."""

    hidden = {name.lower() for name in unregistered}
    provider_map: dict[str, RegisteredProvider] = {}
    for registered in providers:
        name = registered.provider.name.lower()
        if name not in hidden:
            provider_map.setdefault(name, registered)
    oauth_provider_map = {
        name: registered
        for name, registered in provider_map.items()
        if registered.provider.oauth is not None
    }
    return MappingProxyType(provider_map), MappingProxyType(oauth_provider_map)


@dataclass(frozen=True, slots=True)
class ProviderCatalogReloadState:
    """Detached extension-provider overlay ready for assignment publication.

    This value covers only transient extension contributions layered over the
    catalog. It does not prepare or refresh ``ModelCatalog``, ``models.json``,
    ``AuthStore``, or built-in provider state.
    """

    providers: tuple[RegisteredProvider, ...]
    unregistered: tuple[str, ...]
    provider_map: Mapping[str, RegisteredProvider]
    oauth_provider_map: Mapping[str, RegisteredProvider]

    def __post_init__(self) -> None:
        # Copied maps are owned by this value. The publisher transfers them
        # wholesale; no mutable input container remains aliased.
        object.__setattr__(self, "providers", tuple(self.providers))
        object.__setattr__(self, "unregistered", tuple(self.unregistered))
        object.__setattr__(
            self, "provider_map", MappingProxyType(dict(self.provider_map))
        )
        object.__setattr__(
            self, "oauth_provider_map", MappingProxyType(dict(self.oauth_provider_map))
        )


@dataclass(slots=True)
class ProviderCatalogRefreshValue:
    """Detached owner-checked full catalog/auth refresh, consumed on publish."""

    expected_catalog_owner: ModelCatalog | None = field(repr=False)
    expected_auth_owner: AuthStore | None = field(repr=False)
    catalog: ModelCatalogRefreshValue = field(repr=False)
    auth: AuthStoreReloadValue = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.expected_catalog_owner) is not ModelCatalog:
            raise TypeError("expected_catalog_owner must be an exact ModelCatalog")
        if type(self.expected_auth_owner) is not AuthStore:
            raise TypeError("expected_auth_owner must be an exact AuthStore")
        if type(self.catalog) is not ModelCatalogRefreshValue:
            raise TypeError("catalog must be an exact ModelCatalogRefreshValue")
        if type(self.auth) is not AuthStoreReloadValue:
            raise TypeError("auth must be an exact AuthStoreReloadValue")


@dataclass
class ProviderCatalogState:
    """Merged catalog + auth availability gate."""

    models_json_path: Path | None = None
    auth_store: AuthStore | None = None
    env: Mapping[str, str] | None = None
    openai_codex_auth_path: Path | None = None
    runtime_api_key: str | None = None
    # The provider ``--api-key`` belongs to: that of the model the session
    # started with (Pi ``main.ts`` sets the key as that provider's runtime
    # key). Set once the startup model is known; ``None`` gives the key to no
    # provider outside model requests.
    runtime_api_key_provider: str | None = None
    extension_providers: tuple[RegisteredProvider, ...] = ()
    extension_unregistered_providers: tuple[str, ...] = ()
    extension_oauth_provider_map: Mapping[str, RegisteredProvider] = field(
        init=False, default_factory=dict
    )

    catalog: ModelCatalog = field(init=False)
    # Refreshed per-request OAuth credentials (github-copilot, openai). Holds no
    # ``AuthStore`` reference and owns its own lock, so a provider turn on a
    # worker thread can refresh without touching the single-thread store.
    oauth_credentials: OAuthCredentialCache = field(
        init=False, default_factory=OAuthCredentialCache
    )
    _extension_provider_map: Mapping[str, RegisteredProvider] = field(
        init=False, default_factory=dict
    )

    def __post_init__(self) -> None:
        if self.models_json_path is None:
            self.models_json_path = default_models_json_path(self.env)
        if self.auth_store is None:
            self.auth_store = AuthStore()
        # A rotated OAuth refresh token (Sign in with ChatGPT) is persisted to
        # this store's file under the auth-file lock, never through the store.
        self.oauth_credentials = OAuthCredentialCache(auth_path=self.auth_store.path)
        self.catalog = ModelCatalog(
            models_json_path=self.models_json_path,
            extra_providers=self._extra_providers(),
        )
        self._rebuild_extension_provider_overlay_maps()
        self._apply_oauth_modifiers()

    def _apply_oauth_modifiers(self) -> None:
        """Apply stored-OAuth modify-models hooks (e.g. Copilot baseUrl rewrite).

        Pi applies every OAuth provider's modifyModels during model loading when
        stored OAuth credentials exist (model-registry.ts).
        """

        from pipy_harness.native.oauth_providers import (
            _OAuthModelModifierProvider,
            get_oauth_provider,
            get_oauth_provider_ids,
        )

        auth_store = self.auth_store
        if auth_store is None:
            return
        modifiers: list[_ModelRowsModifier] = []
        for provider_id in get_oauth_provider_ids():
            cred = auth_store.get(provider_id)
            if not cred or cred.get("type") != "oauth":
                continue
            provider = get_oauth_provider(provider_id)
            if not isinstance(provider, _OAuthModelModifierProvider):
                continue
            modifiers.append(_bind_oauth_modifier(provider, cred))
        if modifiers:
            self.catalog.set_oauth_modifiers(modifiers)
            self.catalog.refresh()

    def _extra_providers(self) -> Mapping[str, ProviderConfig] | None:
        """Synthesized provider configs (currently the ds4 env-var shim)."""

        from pipy_harness.native.ds4 import synthesize_ds4_provider_config

        ds4 = synthesize_ds4_provider_config(self._env())
        return {"ds4": ds4} if ds4 is not None else None

    # -- read-through --------------------------------------------------------

    @property
    def error(self) -> str | None:
        return self.catalog.error

    def get_all(self) -> list[NativeModelSpec]:
        return self._rows_with_extension_providers()

    def find(self, provider: str, model_id: str) -> NativeModelSpec | None:
        lowered_provider = provider.lower()
        lowered_id = model_id.lower()
        for row in self.get_all():
            if (
                row.provider_name.lower() == lowered_provider
                and row.model_id.lower() == lowered_id
            ):
                return row
        return None

    def models_for(self, provider: str) -> list[NativeModelSpec]:
        lowered = provider.lower()
        return [row for row in self.get_all() if row.provider_name.lower() == lowered]

    def refresh(self) -> None:
        assert self.auth_store is not None, "auth_store is unavailable"
        self.catalog.refresh()
        self.auth_store.reload()
        self._rebuild_extension_provider_overlay_maps()

    def prepare_catalog_auth_refresh(self) -> ProviderCatalogRefreshValue:
        catalog_owner = self.catalog
        auth_owner = self.auth_store
        assert auth_owner is not None, "auth_store is unavailable"
        auth_expected = auth_owner.capture_reload_expected()
        catalog_expected = catalog_owner.capture_catalog_reload_expected()
        catalog = catalog_owner.prepare_catalog_reload_from_snapshot(catalog_expected)
        auth = auth_owner.prepare_reload_data_from_snapshot(auth_expected)
        prepared = ProviderCatalogRefreshValue(catalog_owner, auth_owner, catalog, auth)
        if not self.validate_prepared_catalog_auth_refresh(prepared):
            raise ValueError("invalid prepared catalog/auth replacement")
        return prepared

    def validate_prepared_catalog_auth_refresh(self, prepared: object) -> bool:
        return (
            type(prepared) is ProviderCatalogRefreshValue
            and type(prepared.expected_catalog_owner) is ModelCatalog
            and type(prepared.expected_auth_owner) is AuthStore
            and prepared.expected_catalog_owner.validate_prepared_catalog_reload(
                prepared.catalog
            )
            and prepared.expected_auth_owner.validate_prepared_reload_data(
                prepared.auth
            )
        )

    def catalog_auth_refresh_matches_expected(self, prepared: object) -> bool:
        return (
            type(prepared) is ProviderCatalogRefreshValue
            and type(prepared.expected_catalog_owner) is ModelCatalog
            and type(prepared.expected_auth_owner) is AuthStore
            and self.catalog is prepared.expected_catalog_owner
            and self.auth_store is prepared.expected_auth_owner
            and prepared.expected_catalog_owner.catalog_reload_matches_expected(
                prepared.catalog
            )
            and prepared.expected_auth_owner.reload_data_matches_expected(prepared.auth)
        )

    def publish_catalog_auth_refresh(
        self, prepared: ProviderCatalogRefreshValue
    ) -> None:
        if (
            prepared.expected_catalog_owner is None
            or prepared.expected_auth_owner is None
        ):
            return
        prepared.expected_catalog_owner.publish_catalog_reload(prepared.catalog)
        prepared.expected_auth_owner.publish_reload_data(prepared.auth)
        prepared.expected_catalog_owner = None
        prepared.expected_auth_owner = None

    def prepare_extension_provider_contributions(
        self,
        providers: tuple[RegisteredProvider, ...],
        unregistered: tuple[str, ...],
    ) -> ProviderCatalogReloadState:
        """Prepare only the detached extension-provider overlay.

        The live catalog, ``models.json`` state, and auth store are untouched.
        """

        detached_providers = tuple(providers)
        detached_unregistered = tuple(unregistered)
        provider_map, oauth_provider_map = _derive_extension_provider_overlay_maps(
            detached_providers, detached_unregistered
        )
        return ProviderCatalogReloadState(
            providers=detached_providers,
            unregistered=detached_unregistered,
            provider_map=provider_map,
            oauth_provider_map=oauth_provider_map,
        )

    def publish_extension_provider_contributions(
        self, prepared: ProviderCatalogReloadState
    ) -> None:
        """Publish only a prevalidated extension overlay by assignment.

        Publication never invokes a provider factory or OAuth callback.
        """

        self.extension_providers = prepared.providers
        self.extension_unregistered_providers = prepared.unregistered
        self._extension_provider_map = prepared.provider_map
        self.extension_oauth_provider_map = prepared.oauth_provider_map

    def set_extension_provider_contributions(
        self,
        providers: tuple[RegisteredProvider, ...],
        unregistered: tuple[str, ...],
    ) -> None:
        """Replace the transient extension-provider overlay for this runtime.

        Extension providers are per-run contributions. They are applied over the
        built-in/models.json catalog when read, and never written into
        ``models.json`` or package state.
        """

        self.extension_providers = tuple(providers)
        self.extension_unregistered_providers = tuple(unregistered)
        self._rebuild_extension_provider_overlay_maps()

    def extension_provider_for(self, provider: str) -> RegisteredProvider | None:
        return self._extension_provider_map.get(provider.lower())

    def runtime_api_key_for(self, provider: str) -> str | None:
        """The session's ``--api-key`` when it belongs to ``provider``.

        Pi gives the key to the starting model's provider alone
        (``setRuntimeApiKey``), so a credential sent for another provider
        (an MCP server's ``auth.provider``) is never the key.
        """

        key = self.runtime_api_key
        if key and provider == self.runtime_api_key_provider:
            return key
        return None

    def extension_default_model(self, provider: str) -> str | None:
        registered = self.extension_provider_for(provider)
        if registered is None:
            return None
        return registered.provider.default_model or registered.provider.models[0]

    def _rebuild_extension_provider_overlay_maps(self) -> None:
        provider_map, oauth_provider_map = _derive_extension_provider_overlay_maps(
            self.extension_providers, self.extension_unregistered_providers
        )
        self._extension_provider_map = provider_map
        self.extension_oauth_provider_map = oauth_provider_map

    def extension_oauth_provider_for(self, provider: str) -> RegisteredProvider | None:
        return self.extension_oauth_provider_map.get(provider.lower())

    def _rows_with_extension_providers(self) -> list[NativeModelSpec]:
        rows = self.catalog.get_all()
        if not self._extension_provider_map:
            return rows
        hidden_names = set(self._extension_provider_map)
        base_rows = [
            row for row in rows if row.provider_name.lower() not in hidden_names
        ]
        extension_rows: list[NativeModelSpec] = []
        for registered in self._extension_provider_map.values():
            provider = registered.provider
            model_ids = _default_first(provider.models, provider.default_model)
            for model_id in model_ids:
                # ExtensionProvider exposes only safe identity/model metadata in
                # this slice. These are catalog placeholder defaults until a
                # future provider-capabilities API can carry model-specific
                # context/output limits.
                extension_rows.append(
                    NativeModelSpec(
                        provider_name=provider.name,
                        model_id=model_id,
                        display_name=model_id,
                        api="extension-provider",
                        reasoning=False,
                        input=("text",),
                        context_window=128_000,
                        context_window_source=ContextWindowSource.EXTENSION_PLACEHOLDER,
                        max_tokens=16_384,
                    )
                )
        return [*base_rows, *extension_rows]

    # -- availability --------------------------------------------------------

    def _env(self) -> Mapping[str, str]:
        return self.env if self.env is not None else os.environ

    def _models_json_auth(self, provider: str) -> ProviderAuthRequestConfig | None:
        config = self.catalog.provider_request_configs.get(provider)
        if config is None:
            return None
        return ProviderAuthRequestConfig(
            api_key=config.api_key,
            headers=config.headers,
            auth_header=config.auth_header,
        )

    def provider_available(self, provider: str) -> bool:
        return self._provider_available(provider, scoped_runtime_key=False)

    def provider_configured(self, provider: str) -> bool:
        """:meth:`provider_available` with ``--api-key`` counted only for
        the provider it belongs to (:meth:`runtime_api_key_for`; Pi
        ``setRuntimeApiKey``): the typed catalog's availability (DE38a2)."""

        return self._provider_available(provider, scoped_runtime_key=True)

    def filter_account_models(
        self, rows: list[NativeModelSpec]
    ) -> list[NativeModelSpec]:
        """Pi ``filterModels`` alone, for rows whose provider auth is
        already known: a Copilot login limits Copilot to its models."""

        return self._filter_copilot_models(rows)

    def _provider_available(self, provider: str, *, scoped_runtime_key: bool) -> bool:
        auth_store = self.auth_store
        if auth_store is None:
            return False
        extension_provider = self.extension_provider_for(provider)
        if extension_provider is not None:
            if extension_provider.provider.oauth is None:
                return True
            cred = auth_store.get(extension_provider.provider.name)
            return bool(cred and cred.get("type") == "oauth")
        if provider == "fake":
            return True
        if provider == "openai-codex":
            if self._openai_codex_logged_in():
                return True
        if (
            self.runtime_api_key_for(provider)
            if scoped_runtime_key
            else self.runtime_api_key
        ):
            return True
        return _auth_provider_available(
            provider,
            store=auth_store,
            env=self._env(),
            models_json_config=self._models_json_auth(provider),
        )

    def is_using_subscription(self, provider: str) -> bool:
        """Pi ``ModelRuntime.isUsingSubscription`` (``model-runtime.ts:534-540``).

        True when the provider's stored credential is OAuth and the provider's
        OAuth definition is a subscription. Pi marks every built-in OAuth
        provider pipy has (anthropic, github-copilot, openai-codex, and the
        ``openai`` Sign in with ChatGPT login) as a subscription; an
        extension provider declares ``oauth.is_subscription``.
        pipy's Codex login lives in its own OAuth file.
        """

        from pipy_harness.native.oauth_providers import get_oauth_provider_ids

        auth_store = self.auth_store
        extension_provider = self.extension_provider_for(provider)
        if extension_provider is not None:
            oauth = extension_provider.provider.oauth
            if oauth is None or not oauth.is_subscription or auth_store is None:
                return False
            cred = auth_store.get(extension_provider.provider.name)
            return bool(cred and cred.get("type") == "oauth")
        if provider not in get_oauth_provider_ids():
            return False
        if provider == "openai-codex" and self._openai_codex_logged_in():
            return True
        if auth_store is None:
            return False
        cred = auth_store.get(provider)
        return bool(cred and cred.get("type") == "oauth")

    def availability_reason(self, provider: str) -> str | None:
        if self.provider_available(provider):
            return None
        if (
            provider in ("openai-codex", "github-copilot")
            or self.extension_oauth_provider_for(provider) is not None
        ):
            return "login-required"
        return "auth-missing"

    def auth_status(self, provider: str) -> AuthStatus:
        auth_store = self.auth_store
        assert auth_store is not None, "auth_store is unavailable"
        return provider_auth_status(
            provider,
            store=auth_store,
            env=self._env(),
            models_json_config=self._models_json_auth(provider),
            runtime_api_key=self.runtime_api_key,
        )

    def get_available(self) -> list[NativeModelSpec]:
        rows = [r for r in self.get_all() if self.provider_available(r.provider_name)]
        return self._filter_copilot_models(rows)

    def model_availability_reason(self, row: NativeModelSpec) -> str | None:
        """Why ``row`` cannot be selected, or ``None`` when it is available.

        Provider auth first (:meth:`availability_reason`), then Pi's
        ``filterModels``: a Copilot row outside the login's
        ``availableModelIds`` is ``not-in-account``.
        """

        reason = self.availability_reason(row.provider_name)
        if reason is not None:
            return reason
        if not self._filter_copilot_models([row]):
            return "not-in-account"
        return None

    def per_request_oauth_credential(self, provider: str) -> dict[str, object] | None:
        """Detached stored OAuth credential for a per-request OAuth provider.

        Owner-thread only (reads the ``AuthStore``). ``None`` when a runtime
        ``--api-key`` overrides stored auth, as in Pi's resolution order.
        """

        if provider not in PER_REQUEST_OAUTH_PROVIDERS or self.runtime_api_key:
            return None
        return self._stored_oauth_credential(provider)

    def _stored_oauth_credential(self, provider: str) -> dict[str, object] | None:
        if self.extension_provider_for(provider) is not None:
            return None
        auth_store = self.auth_store
        credential = auth_store.get(provider) if auth_store is not None else None
        if not credential or credential.get("type") != "oauth":
            return None
        return credential

    def _filter_copilot_models(
        self, rows: list[NativeModelSpec]
    ) -> list[NativeModelSpec]:
        """Pi ``filterModels``: an OAuth login limits Copilot to its models.

        Uses the newest known credential (a refresh replaces
        ``availableModelIds``) for the stored refresh token.
        """

        provider = GitHubCopilotOAuthProvider.id
        stored = self._stored_oauth_credential(provider)
        if stored is None:
            return rows
        credential = self.oauth_credentials.current(provider, stored)
        return GitHubCopilotOAuthProvider().filter_models(rows, credential)

    def _openai_codex_logged_in(self) -> bool:
        if self.openai_codex_auth_path is None:
            from pipy_harness.native.openai_codex_provider import (
                default_openai_codex_auth_path,
            )

            self.openai_codex_auth_path = default_openai_codex_auth_path()
        return self.openai_codex_auth_path.exists()


def _bind_oauth_modifier(
    provider: "_OAuthModelModifierProvider",
    credentials: Mapping[str, object],
) -> _ModelRowsModifier:
    # The bound callback captures credential data, never the AuthStore capability.
    def apply(rows: list[NativeModelSpec]) -> list[NativeModelSpec]:
        return provider.modify_models(rows, credentials)

    return apply


# --------------------------------------------------------------------------- #
# --list-models rendering (Pi's list-models.ts)
# --------------------------------------------------------------------------- #

_COLUMNS = ("provider", "model", "context", "max-out", "thinking", "images")


def format_list_models(
    rows: list[NativeModelSpec],
    *,
    search: str | None,
    load_error: str | None,
) -> str:
    lines: list[str] = []
    if load_error:
        lines.append(f"Warning: errors loading models.json:\n{load_error}")

    if not rows:
        lines.append(
            "No models available. Configure a provider (set an API key env var, "
            "run /login, or add a provider to models.json)."
        )
        return "\n".join(lines)

    filtered = rows
    if search:
        filtered = [
            r for r in rows if _fuzzy_match(f"{r.provider_name} {r.model_id}", search)
        ]
    if not filtered:
        lines.append(f'No models matching "{search}"')
        return "\n".join(lines)

    filtered = sorted(filtered, key=lambda r: (r.provider_name, r.model_id))

    table_rows = [
        (
            r.provider_name,
            r.model_id,
            format_token_count(r.context_window),
            format_token_count(r.max_tokens),
            "yes" if r.reasoning else "no",
            "yes" if "image" in r.input else "no",
        )
        for r in filtered
    ]

    widths = [
        max(len(_COLUMNS[col]), *(len(row[col]) for row in table_rows))
        for col in range(len(_COLUMNS))
    ]

    def _format_row(values: tuple[str, ...]) -> str:
        return "  ".join(value.ljust(widths[i]) for i, value in enumerate(values))

    lines.append(_format_row(_COLUMNS))
    for row in table_rows:
        lines.append(_format_row(row))
    return "\n".join(lines)
