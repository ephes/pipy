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
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.models import ProviderRequest

from .hooks import HookRunner


async def before_provider_request(
    hooks: HookRunner,
    spec: NativeModelSpec,
    request: ProviderRequest,
    saved: ProviderRequest,
) -> ProviderRequest:
    """The request the ``beforeProviderRequest`` hooks leave, in order.

    ``saved`` is the prepared request: a replacement is validated with its
    client identity, and the outgoing identity, which the Harness owns,
    replaces whatever identity the replacement carries.
    """

    current = request
    if not hooks.has("beforeProviderRequest"):
        return current

    async def apply(handler: Callable[..., Any]) -> None:
        nonlocal current
        # Detached copies: a handler changes the attempt only by returning.
        value = await hooks.call(
            handler, {"model": copy.deepcopy(spec), "payload": copy.deepcopy(current)}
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
        if (payload.provider_name, payload.model_id) != (
            current.provider_name,
            current.model_id,
        ):
            raise ValueError("beforeProviderRequest cannot change the model")
        # Validated before it is kept: an invalid request is reported. The
        # client identity is the Harness's: the outgoing one is kept.
        snapshot_provider_request(replace(payload, identity=saved.identity))
        current = replace(payload, identity=current.identity)

    await hooks.each("beforeProviderRequest", apply)
    return current
