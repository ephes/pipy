"""The host's registration of the native paid model transports (DE38b2).

:func:`host_model_operations` builds DE38b1's
:class:`~pipy_harness.native.model_operations.ModelOperations` port from the
host's catalog state: auth availability from
``ProviderCatalogState.provider_configured`` (DE38a2) and, per provider, the
operations pipy implements natively. Pi's ``openrouterProvider`` registers
``classifiers: {"typesafe-system-one"}`` (DE38b2, :mod:`providers.system_one`)
and ``images: {"openrouter-images"}`` (DE38b3). Every other provider has
neither, so the port answers ``Provider <name> does not support
classification`` without a request.

:func:`catalog_request_auth` resolves a row's credential at each call with
the existing request-auth resolution (``auth_store.resolve_request_auth``:
the runtime ``--api-key`` for its own provider, the stored credential, the
environment, then ``models.json``'s ``apiKey``, ``headers`` and
``authHeader``; the row's own headers). Like the typed catalog's reads
(DE38a2 decision 8) it reads the auth store from the call's thread; the
store replaces whole mappings when it reloads. c1 binds the result into the
durable host. See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b2).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from pipy_harness.native.auth_store import ResolvedRequestAuth, resolve_request_auth
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.client_identity import ClientIdentity
from pipy_harness.native.model_operation_http import OperationHTTP, UrllibOperationHTTP
from pipy_harness.native.model_operations import ModelOperations
from pipy_harness.native.providers.system_one import SystemOneClassifier


def _now_ms() -> int:
    return int(time.time() * 1000)


def catalog_request_auth(
    state: ProviderCatalogState,
) -> Callable[[Any], ResolvedRequestAuth]:
    """A resolver for a typed row's request auth (key and headers)."""

    def resolve(row: Any) -> ResolvedRequestAuth:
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
            models_json_config=state._models_json_auth(provider),
            model_headers=row.headers,
        )

    return resolve


def host_model_operations(
    state: ProviderCatalogState,
    *,
    http: OperationHTTP | None = None,
    identity: ClientIdentity | None = None,
    clock: Callable[[], int] = _now_ms,
) -> ModelOperations:
    """The port with the native transports registered per provider."""

    transport = http if http is not None else UrllibOperationHTTP()
    return ModelOperations(
        provider_configured=state.provider_configured,
        classifiers={
            "openrouter": SystemOneClassifier(
                auth=catalog_request_auth(state),
                http=transport,
                identity=identity,
                clock=clock,
            )
        },
        clock=clock,
    )


__all__ = ["catalog_request_auth", "host_model_operations"]
