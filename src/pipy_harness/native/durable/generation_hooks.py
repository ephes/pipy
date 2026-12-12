"""Generation hooks (DE22c, Pi 1.5.0 ``generation.ts`` ``beforeProviderRequest``).

``beforeProviderRequest({"model": spec, "payload": request}, api, context)``
runs before every new provider request of the request phase, including a
recovered or retried one; a poll of a deferred request builds no request
and runs no transform. Each handler gets detached copies. ``payload`` is the native provider seam's
``ProviderRequest`` (Pi passes the provider body pi-ai built); a handler
returns ``None`` or ``{"payload": ProviderRequest}``, which replaces the
request for that attempt only. The saved request snapshot, its offered
tools and the receipt are unchanged, so a call to a tool the hook added
still settles ``tool_unavailable``. A replacement for another provider or
model, one ``snapshot_provider_request`` refuses, or any other value, is
reported like a throw and the previous request is kept.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import fields, replace
from types import MappingProxyType
from typing import Any

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.models import ProviderRequest

from .canonical_codec import decode_canonical, encode_canonical
from .hooks import HookRunner


def _read_only(value: object) -> object:
    """A detached copy in which every mapping, nested ones included, is a
    read-only copy (catalog rows may hold ``MappingProxyType``, which a deep
    copy refuses)."""
    if isinstance(value, Mapping):
        return MappingProxyType({k: _read_only(v) for k, v in value.items()})
    if type(value) is list:
        return [_read_only(item) for item in value]
    if type(value) is tuple:
        return tuple(_read_only(item) for item in value)
    return copy.deepcopy(value)


def _detached_spec(spec: NativeModelSpec) -> NativeModelSpec:
    """The spec with detached copies of its mappings and sequences (``compat``
    may be a list or tuple), every mapping inside read-only."""
    changes: dict[str, Any] = {
        item.name: _read_only(value)
        for item in fields(spec)
        if isinstance(value := getattr(spec, item.name), Mapping)
        or type(value) in (list, tuple)
    }
    return replace(spec, **changes)


def _detached_request(
    request: ProviderRequest, saved: ProviderRequest
) -> ProviderRequest:
    """A copy through the canonical codec (as the saved request is stored),
    with the live identity and header callback the codec does not carry."""
    stored = replace(request, identity=saved.identity, provider_header_callback=None)
    copy_ = decode_canonical(encode_canonical(stored))
    assert type(copy_) is ProviderRequest
    return replace(
        copy_,
        identity=request.identity,
        provider_header_callback=request.provider_header_callback,
    )


async def before_provider_request(
    hooks: HookRunner,
    spec: NativeModelSpec,
    request: ProviderRequest,
    saved: ProviderRequest,
) -> ProviderRequest:
    """The request the ``beforeProviderRequest`` hooks leave, in order.

    ``saved`` is the prepared request: a replacement is validated with its
    client identity, and the outgoing identity, which the Harness owns,
    replaces whatever the replacement carries. A header callback the
    replacement carries is kept for this attempt (DE44z: the ordinary
    ``before_provider_headers`` hooks); none keeps the outgoing one. What
    the next handler and the dispatch get is the validated request,
    detached.
    """

    current = request
    if not hooks.has("beforeProviderRequest"):
        return current

    async def apply(handler: Callable[..., Any]) -> None:
        nonlocal current
        # Detached copies: a handler changes the attempt only by returning.
        value = await hooks.call(
            handler,
            {
                "model": _detached_spec(spec),
                "payload": _detached_request(current, saved),
            },
        )
        if value is None:
            return
        payload = value.get("payload") if type(value) is dict else None
        if (
            type(value) is not dict
            or set(value) != {"payload"}
            or type(payload) is not ProviderRequest
        ):
            raise TypeError("beforeProviderRequest returns None or {'payload': ...}")
        callback = payload.provider_header_callback
        if callback is not None and not callable(callback):
            raise TypeError("provider_header_callback must be callable")
        if (payload.provider_name, payload.model_id) != (
            current.provider_name,
            current.model_id,
        ):
            raise ValueError("beforeProviderRequest cannot change the model")
        # Validated before it is kept: an invalid request is reported.
        validated = snapshot_provider_request(
            replace(payload, identity=saved.identity, provider_header_callback=None)
        ).request
        current = _detached_request(
            replace(
                validated,
                identity=current.identity,
                # A header callback the replacement sets runs for this
                # attempt (never stored: the codec refuses one).
                provider_header_callback=callback or current.provider_header_callback,
            ),
            saved,
        )

    await hooks.each("beforeProviderRequest", apply)
    return current
