"""Generation hooks (DE22c, Pi 1.5.0 ``generation.ts`` ``beforeProviderRequest``).

``beforeProviderRequest({"model": spec, "payload": request}, api, context)``
runs before every provider request attempt of the request phase, including
a recovered or retried one. ``payload`` is the native provider seam's
``ProviderRequest`` (Pi passes the provider body pi-ai built); a handler
returns ``None`` or ``{"payload": ProviderRequest}``, which replaces the
request for that attempt only. The saved request snapshot, its offered
tools and the receipt are unchanged, so a call to a tool the hook added
still settles ``tool_unavailable``. A replacement for another provider or
model, or any other value, is reported like a throw and the previous
request is kept.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.models import ProviderRequest

from .hooks import HookRunner


async def before_provider_request(
    hooks: HookRunner, spec: NativeModelSpec, request: ProviderRequest
) -> ProviderRequest:
    """The request the ``beforeProviderRequest`` hooks leave, in order."""

    current = request
    if not hooks.has("beforeProviderRequest"):
        return current

    async def apply(handler: Callable[..., Any]) -> None:
        nonlocal current
        value = await hooks.call(handler, {"model": spec, "payload": current})
        if value is None:
            return
        payload = value.get("payload") if type(value) is dict else None
        if (
            type(value) is not dict
            or set(value) != {"payload"}
            or type(payload) is not ProviderRequest
        ):
            raise TypeError("beforeProviderRequest returns None or {'payload': ...}")
        if (payload.provider_name, payload.model_id) != (
            current.provider_name,
            current.model_id,
        ):
            raise ValueError("beforeProviderRequest cannot change the model")
        current = payload

    await hooks.each("beforeProviderRequest", apply)
    return current
