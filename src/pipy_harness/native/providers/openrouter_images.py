"""OpenRouter image generation, the native image transport (DE38b3).

Pi pi-ai (pin ``f9a26365``) ``src/api/openrouter-images.ts``
(``generateImages``, ``buildParams``, ``parseUsage``; image generation over
OpenRouter's chat completions endpoint) and ``src/providers/openrouter.ts``
(``images: {"openrouter-images"}``).

:class:`OpenRouterImages` is a
:class:`~pipy_harness.native.model_operations.ImageImplementation`:

- The request is one user message whose content is the input in order,
  text as ``text`` parts (unpaired surrogates dropped) and images as
  ``image_url`` data URLs, with ``stream: false`` and ``modalities``
  ``["image", "text"]`` when the row can also return text, else
  ``["image"]``; posted to ``<baseUrl>/chat/completions`` of the trusted
  row with the host's key (``auth``, the existing request-auth
  resolution), never the script's.
- The output is the first choice's non-empty string ``content`` as a text
  block, then each ``images`` entry whose URL (a string or ``{url}``)
  matches ``data:<mime>;base64,<data>`` as an image block, in reply
  order; ``id`` becomes ``responseId``; ``usage`` is priced from the row
  (cached tokens as cache reads less the reported cache writes).
- Everything else is DE38b2's, shared through
  :mod:`~pipy_harness.native.model_operation_replies`: one POST, never
  retried and never redirected (a 3xx is ``OpenRouter Images API error
  (<status>): redirect refused``), the error texts, cancellation and the
  one credential-echo rule over every text the result keeps (the text,
  each image's MIME type and data, the response id, the usage).

Declared differences: no retry (Pi's ``retryProviderRequest`` retries);
a 600-second socket timeout per operation (the OpenAI SDK's default
request timeout); error texts carry the ``OpenRouter Images API`` label
and the trimmed body (Pi composes the SDK's error and body); a token
count must be a whole number; an ``images`` entry that is not an object or
a ``url`` that is not a string is skipped (Pi throws on a null entry and
on a non-string ``url``); a ``usage`` that is not an object is none. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b3).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from pipy_harness.native.auth_store import ResolvedRequestAuth
from pipy_harness.native.catalog import NativeModelCost
from pipy_harness.native.catalog_types import NativeImageModelSpec
from pipy_harness.native.client_identity import ClientIdentity
from pipy_harness.native.model_operation_http import (
    OperationHTTP,
    UrllibOperationHTTP,
)
from pipy_harness.native.model_operation_replies import (
    OperationFailure,
    carries,
    echo_message,
    error_text,
    post_json,
    refuse_echo,
    reply_object,
    request_headers,
    token_count,
)
from pipy_harness.native.model_operations import ModelCallOptions

OPENROUTER_IMAGES_API: Final = "openrouter-images"
LABEL: Final = "OpenRouter Images API"
# Per socket operation (connect, each read): the OpenAI SDK's default
# request timeout, which Pi's client keeps (declared difference: native
# bounds each socket operation, see DE38b2 decision 9).
DEFAULT_TIMEOUT_SECONDS: Final = 600.0
# Pi ``/^data:([^;]+);base64,(.+)$/``: ``.`` stops at a line break, ``$``
# is the end of the text.
_DATA_URL = re.compile(r"data:([^;]+);base64,(.+)")
_SURROGATES = re.compile("[\ud800-\udfff]")


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True, slots=True)
class OpenRouterImages:
    """OpenRouter's image generation for one provider (OpenRouter in the
    host's registration)."""

    auth: Callable[[NativeImageModelSpec], ResolvedRequestAuth]
    http: OperationHTTP = UrllibOperationHTTP()
    identity: ClientIdentity | None = None
    timeout_seconds: float | None = DEFAULT_TIMEOUT_SECONDS
    clock: Callable[[], int] = _now_ms

    def generate_images(
        self,
        model: NativeImageModelSpec,
        context: dict[str, Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]:
        output: dict[str, Any] = {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "output": [],
            "stopReason": "stop",
            "timestamp": self.clock(),
        }
        secrets: set[str] = set()
        try:
            if model.api != OPENROUTER_IMAGES_API:
                raise OperationFailure(f"Unsupported image API: {model.api}")
            if not model.base_url:
                raise OperationFailure(f"{LABEL} has no base URL for {model.model_id}")
            url = model.base_url.rstrip("/") + "/chat/completions"
            headers = request_headers(
                self.auth(model),
                model.provider_name,
                identity=self.identity,
                url=url,
                extra={},
                secrets=secrets,
            )
            reply = post_json(
                self.http,
                url,
                headers=headers,
                payload=_params(model, context),
                timeout_seconds=self.timeout_seconds,
                cancel=options.cancel,
            )
            result = reply_object(LABEL, reply, secrets)
            # Pi sets the response id and the usage before it reads the
            # choices, so a malformed choice keeps the billed usage. Each
            # is checked on its own: an echo in one keeps the other
            # (review rounds 1 and 2).
            response_id = result.get("id")
            kept = {
                "responseId": response_id if isinstance(response_id, str) else None,
                "usage": _usage(result.get("usage"), model.cost),
            }
            echoed = False
            for key, value in kept.items():
                if value is not None and carries(
                    json.dumps(value, ensure_ascii=False), secrets
                ):
                    echoed = True
                elif value is not None:
                    output[key] = value
            if echoed:
                raise OperationFailure(echo_message(LABEL))
            blocks = _blocks(result.get("choices"))
            for block in blocks:
                refuse_echo(LABEL, block, secrets)
            output["output"] = blocks
            return output
        except Exception as error:  # noqa: BLE001 - Pi: generateImages never rejects
            cancelled = options.cancel is not None and options.cancel.is_set()
            output["stopReason"] = "aborted" if cancelled else "error"
            output["errorMessage"] = error_text(
                LABEL, error, self.timeout_seconds, secrets
            )
            return output


def _params(model: NativeImageModelSpec, context: Mapping[str, Any]) -> dict[str, Any]:
    """Pi ``buildParams``."""

    content = [
        (
            {"type": "text", "text": _SURROGATES.sub("", item["text"])}
            if item["type"] == "text"
            else {
                "type": "image_url",
                "image_url": {"url": f"data:{item['mimeType']};base64,{item['data']}"},
            }
        )
        for item in context["input"]
    ]
    return {
        "model": model.model_id,
        "messages": [{"role": "user", "content": content}],
        "stream": False,
        "modalities": ["image", "text"] if "text" in model.output else ["image"],
    }


def _unexpected() -> OperationFailure:
    return OperationFailure(f"{LABEL} returned an unexpected response")


def _blocks(choices: Any) -> list[dict[str, Any]]:
    """The first choice's text, then its images, as Pi reads them; where
    Pi's read throws, the reply is unexpected."""

    if not isinstance(choices, list):
        raise _unexpected()
    choice = choices[0] if choices else None
    if not choice and not isinstance(choice, (dict, list)):
        # ``if (choice)``: no choice, or a falsy one, adds nothing.
        return []
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(message, dict):
        raise _unexpected()
    blocks: list[dict[str, Any]] = []
    content = message.get("content")
    if isinstance(content, str) and content:
        blocks.append({"type": "text", "text": content})
    images = message.get("images")
    if images is None or isinstance(images, str):
        # ``?? []``; a string iterates characters, none of them an image.
        return blocks
    if not isinstance(images, list):
        raise _unexpected()
    blocks.extend(block for block in map(_image_block, images) if block is not None)
    return blocks


def _image_block(image: Any) -> dict[str, str] | None:
    """One ``images`` entry as an image block, or none when its URL (a
    string or ``{url}``) is not a base64 data URL."""

    image_url = image.get("image_url") if isinstance(image, dict) else None
    if isinstance(image_url, dict):
        image_url = image_url.get("url")
    if not isinstance(image_url, str):
        return None
    matched = _DATA_URL.fullmatch(image_url)
    if matched is None:
        return None
    return {"type": "image", "mimeType": matched[1], "data": matched[2]}


def _usage(value: Any, cost: NativeModelCost) -> dict[str, Any] | None:
    """Pi ``parseUsage`` (no tiers: Pi prices image calls from the row's
    base rates)."""

    if not isinstance(value, dict):
        return None
    details = value.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    prompt = token_count(value.get("prompt_tokens"))
    cached = token_count(details.get("cached_tokens"))
    cache_write = token_count(details.get("cache_write_tokens"))
    cache_read = max(0, cached - cache_write) if cache_write > 0 else cached
    tokens_in = max(0, prompt - cache_read - cache_write)
    tokens_out = token_count(value.get("completion_tokens"))
    costs = {
        "input": cost.input / 1_000_000 * tokens_in,
        "output": cost.output / 1_000_000 * tokens_out,
        "cacheRead": cost.cache_read / 1_000_000 * cache_read,
        "cacheWrite": cost.cache_write / 1_000_000 * cache_write,
    }
    return {
        "input": tokens_in,
        "output": tokens_out,
        "cacheRead": cache_read,
        "cacheWrite": cache_write,
        "totalTokens": tokens_in + tokens_out + cache_read + cache_write,
        "cost": {
            **costs,
            "total": costs["input"]
            + costs["output"]
            + costs["cacheRead"]
            + costs["cacheWrite"],
            "totalFromProvider": False,
        },
    }


__all__ = [
    "LABEL",
    "OPENROUTER_IMAGES_API",
    "OpenRouterImages",
]
