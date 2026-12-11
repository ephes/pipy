"""The host's registration of the native paid model transports (DE38b2).

:func:`host_model_operations` builds DE38b1's
:class:`~pipy_harness.native.model_operations.ModelOperations` port from the
host's catalog state: auth availability from
``ProviderCatalogState.provider_configured`` (DE38a2) and, per provider, the
operations pipy implements natively. Pi's ``openrouterProvider`` registers
``classifiers: {"typesafe-system-one"}`` (DE38b2, :mod:`providers.system_one`)
and ``images: {"openrouter-images"}`` (DE38b3,
:mod:`providers.openrouter_images`). Every other provider has neither, so
the port answers ``Provider <name> does not support classification`` (or
``image generation``) without a request.

:func:`catalog_request_auth` resolves a row's credential at each call with
the existing request-auth resolution (``auth_store.resolve_request_auth``:
the runtime ``--api-key`` for its own provider, the stored credential, the
environment, then ``models.json``'s ``apiKey``, ``headers`` and
``authHeader``; the row's own headers). Like the typed catalog's reads
(DE38a2 decision 8) it reads the auth store from the call's thread; the
store replaces whole mappings when it reloads. A ``models.json`` entry for
the provider that sets ``baseUrl`` moves the typed row's endpoint too, as
it moves the provider's chat rows (Pi's provider override), so a key or
header configured for a gateway is only ever sent to that gateway (review
round 1). c1 binds the result into the durable host. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b2, DE38b3).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, TypeVar

from pipy_harness.native.auth_store import (
    ProviderAuthRequestConfig,
    ResolvedRequestAuth,
    resolve_request_auth,
)
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.catalog_types import (
    NativeClassifierModelSpec,
    NativeImageModelSpec,
)
from pipy_harness.native.client_identity import ClientIdentity
from pipy_harness.native.model_operation_http import OperationHTTP, UrllibOperationHTTP
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperations
from pipy_harness.native.providers.openrouter_images import OpenRouterImages
from pipy_harness.native.providers.system_one import SystemOneClassifier

_Row = TypeVar("_Row", NativeClassifierModelSpec, NativeImageModelSpec)
_Transport = TypeVar("_Transport", SystemOneClassifier, OpenRouterImages)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _provider_entry(state: ProviderCatalogState, provider: str) -> Any:
    """The provider's merged entry, as the catalog merges it for its rows
    and request configs: an injected provider, then the ``models.json``
    entry, then a dynamically registered provider (Pi
    ``registerProvider``; review round 3). Each input is replaced whole
    when it changes, so one call reads one snapshot of each."""

    catalog = state.catalog
    combine = getattr(catalog, "_combine_inputs", None)
    if combine is None:
        return None
    config = combine(
        getattr(catalog, "_config", None),
        getattr(catalog, "extra_providers", None),
        getattr(catalog, "_registered", None) or {},
    )
    providers = getattr(config, "providers", None)
    return providers.get(provider) if isinstance(providers, Mapping) else None


def _request_config(entry: Any) -> ProviderAuthRequestConfig | None:
    """What ``ProviderCatalogState._models_json_auth`` derives, from the
    same entry the endpoint comes from."""

    if entry is None or not (entry.api_key or entry.headers or entry.auth_header):
        return None
    return ProviderAuthRequestConfig(
        api_key=entry.api_key, headers=entry.headers, auth_header=entry.auth_header
    )


def _base_url(entry: Any) -> str | None:
    base_url = getattr(entry, "base_url", None)
    return base_url if isinstance(base_url, str) and base_url else None


def configured_base_url(state: ProviderCatalogState, provider: str) -> str | None:
    """The provider's ``models.json`` ``baseUrl``, if it sets one."""

    return _base_url(_provider_entry(state, provider))


def _resolve(state: ProviderCatalogState, row: Any, entry: Any) -> ResolvedRequestAuth:
    provider = row.provider_name
    store = state.auth_store
    if store is None:
        return ResolvedRequestAuth(
            ok=False, error=f"No API key for provider: {provider}"
        )
    return resolve_request_auth(
        provider,
        store=store,
        env=state._env(),
        runtime_api_key=state.runtime_api_key_for(provider),
        models_json_config=_request_config(entry),
        model_headers=row.headers,
    )


def catalog_request_auth(
    state: ProviderCatalogState,
) -> Callable[[Any], ResolvedRequestAuth]:
    """A resolver for a typed row's request auth (key and headers)."""

    def resolve(row: Any) -> ResolvedRequestAuth:
        return _resolve(state, row, _provider_entry(state, row.provider_name))

    return resolve


@dataclass(frozen=True, slots=True)
class _ConfiguredEndpoint:
    """The transports of one provider, each row's base URL following the
    provider's ``models.json`` ``baseUrl``. The endpoint and the
    configured credentials come from one snapshot of the provider's entry
    per call, so a reload in between cannot pair a new gateway's key with
    the old endpoint (DE38b2 review round 2); both operations share it
    (DE38b3)."""

    state: ProviderCatalogState
    classifier: SystemOneClassifier
    images: OpenRouterImages

    def _bind(self, model: _Row, transport: _Transport) -> tuple[_Row, _Transport]:
        entry = _provider_entry(self.state, model.provider_name)
        base_url = _base_url(entry)
        if base_url is not None:
            model = replace(model, base_url=base_url)
        return model, replace(
            transport, auth=lambda row: _resolve(self.state, row, entry)
        )

    def classify(
        self,
        model: NativeClassifierModelSpec,
        context: dict[str, Any],
        options: ModelCallOptions,
    ) -> Any:
        model, classifier = self._bind(model, self.classifier)
        return classifier.classify(model, context, options)

    def generate_images(
        self,
        model: NativeImageModelSpec,
        context: dict[str, Any],
        options: ModelCallOptions,
    ) -> Any:
        model, images = self._bind(model, self.images)
        return images.generate_images(model, context, options)


def host_model_operations(
    state: ProviderCatalogState,
    *,
    http: OperationHTTP | None = None,
    identity: ClientIdentity | None = None,
    clock: Callable[[], int] = _now_ms,
) -> ModelOperations:
    """The port with the native transports registered per provider."""

    transport = http if http is not None else UrllibOperationHTTP()
    auth = catalog_request_auth(state)
    openrouter = _ConfiguredEndpoint(
        state,
        SystemOneClassifier(auth=auth, http=transport, identity=identity, clock=clock),
        OpenRouterImages(auth=auth, http=transport, identity=identity, clock=clock),
    )
    return ModelOperations(
        provider_configured=state.provider_configured,
        classifiers={"openrouter": openrouter},
        images={"openrouter": openrouter},
        clock=clock,
    )


__all__ = ["catalog_request_auth", "configured_base_url", "host_model_operations"]
