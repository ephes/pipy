"""Extension providers in durable generations (DE44zd).

The ordinary session builds an extension provider's port from the live
factory an activated extension registered (``repl_state``: the catalog row
``api="extension-provider"``, ``try_build_extension_provider_port``). A
durable generation reconstructs its provider for every attempt, also after
a crash in another process, from the checkpoint it prepared
(``provider_checkpoint``). For an extension provider that checkpoint is
this family: the selection, the owning extension's name and the request
options, no credential material (the factory reads its own environment, as
in the ordinary session). The port is built again from the factory the
route's catalog bound for its lifetime: a route binds the provider
(:func:`bind`), which gives its catalog row a token in ``compat``
(the only JSON a spec carries), and unbinds it when the catalog closes.
Recovery in another process binds the provider of the extension it
activated; a checkpoint of another extension, or a spec no catalog binds,
refuses. The generation's intent, attempts and receipt are the built-in
families' (a committed answer is never requested again).
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any, cast
from uuid import uuid4

from pipy_harness.native.catalog import ContextWindowSource, NativeModelSpec
from pipy_harness.native.extension_types import RegisteredProvider
from pipy_harness.native.provider import ProviderPort

from .provider_settings import refuse

API = "extension-provider"
TRANSPORT = "extension-v1"
_KEY = "pipyExtensionProvider"

_bound: dict[str, RegisteredProvider] = {}
_lock = threading.Lock()


def bind(registered: RegisteredProvider, model_id: str) -> NativeModelSpec:
    """The catalog row of ``registered``'s ``model_id`` (the ordinary
    catalog's placeholder row, ``ProviderCatalogState``), bound to its
    factory until :func:`unbind`."""
    token = uuid4().hex
    with _lock:
        _bound[token] = registered
    provider = registered.provider
    return NativeModelSpec(
        provider_name=provider.name,
        model_id=model_id,
        display_name=model_id,
        api=API,
        reasoning=False,
        input=("text",),
        context_window=128_000,
        context_window_source=ContextWindowSource.EXTENSION_PLACEHOLDER,
        max_tokens=16_384,
        compat={_KEY: token},
    )


def unbind(spec: NativeModelSpec) -> None:
    token = _token(spec)
    if token is not None:
        with _lock:
            _bound.pop(token, None)


def _token(spec: NativeModelSpec) -> str | None:
    compat = spec.compat
    if not isinstance(compat, Mapping) or set(compat) != {_KEY}:
        return None
    token = compat[_KEY]
    return token if type(token) is str else None


def bound(spec: NativeModelSpec) -> RegisteredProvider | None:
    """The provider ``spec`` is bound to, ``None`` when no catalog binds it."""
    if spec.api != API:
        return None
    token = _token(spec)
    if token is None:
        return None
    with _lock:
        registered = _bound.get(token)
    if registered is None or registered.provider.name != spec.provider_name:
        return None
    return registered


def settings_tree(
    spec: NativeModelSpec,
    *,
    thinking: str | None,
    options: object,
    pricing: object,
    stream: object,
) -> dict[str, Any]:
    """The checkpoint of a request to ``spec``'s bound provider."""
    registered = bound(spec)
    if registered is None or spec.model_id not in registered.provider.models:
        refuse()
    tree: dict[str, Any] = {
        "version": 1,
        "provider": spec.provider_name,
        "model": spec.model_id,
        "api": API,
        "extension": registered.extension,
        "thinking": thinking,
        "transport_profile": TRANSPORT,
        "options": options,
        "pricing": pricing,
    }
    if stream is not None:
        tree["stream"] = stream
    return tree


SHAPE = {
    "version": int,
    "provider": str,
    "model": str,
    "api": str,
    "extension": str,
    "thinking": (str, type(None)),
    "transport_profile": str,
    "options": dict,
    "pricing": (dict, type(None)),
}


def reconstruct(
    tree: Mapping[str, Any], spec: NativeModelSpec, unused: tuple[object, ...]
) -> ProviderPort:
    """The port of the checkpoint ``tree``: built by the factory of the
    provider the route bound, which must be the same extension's provider
    of the same model. ``unused`` are the built-in families' key, client
    and models.json auth, which an extension provider never takes. A
    failing factory gives the ordinary session's failing port (the attempt
    fails with its diagnostic)."""
    from pipy_harness.native.provider_construction import (
        try_build_extension_provider_port,
    )
    from pipy_harness.native.repl_state import _FailedExtensionProvider

    registered = bound(spec)
    if (
        registered is None
        or any(unused)
        or tree["api"] != API
        or tree["transport_profile"] != TRANSPORT
        or (tree["provider"], tree["model"]) != (spec.provider_name, spec.model_id)
        or tree["extension"] != registered.extension
        or spec.model_id not in registered.provider.models
    ):
        refuse()
    built = try_build_extension_provider_port(registered, model_id=spec.model_id)
    if built.port is None:
        return _FailedExtensionProvider(
            provider_name=spec.provider_name,
            model_id=spec.model_id,
            error=(
                f"extension provider factory failed: {built.diagnostic}"
                if built.diagnostic
                else "extension provider factory failed"
            ),
        )
    return cast(ProviderPort, built.port)
