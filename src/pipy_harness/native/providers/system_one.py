"""TypeSafe System One classification, the native classifier transport
(DE38b2).

Pi pi-ai (pin ``f9a26365``) ``src/api/typesafe-system-one.ts`` (the
transport: URL ``<baseUrl>/systemone``, body ``{model, ...request}``,
OpenRouter detected by provider id or host), ``src/api/system-one-shared.ts``
(``classifySystemOne``, ``wireRequest``, ``addImages``, ``parseAnswers``),
``src/api/classifier-shared.ts`` (``postClassifierRequest``,
``parseClassifierUsage``) and ``src/utils/error-body.ts``
(``formatProviderError``). OpenRouter serves this protocol at
``/api/v1/systemone`` (``src/providers/openrouter.ts``,
``classifiers: {"typesafe-system-one"}``).

:class:`SystemOneClassifier` is a
:class:`~pipy_harness.native.model_operations.ClassifierImplementation`:

- Public ``bool`` questions go out as System One ``noul`` and come back as
  ``{"type": "bool", "probability"}``; choice and score pass unchanged.
  Images go out in the row's form (``compat.imageInput``, else detected:
  OpenRouter's ``image_url`` parts before the state, TypeSafe's ``assets``
  with the opt-in header, Clef's ``images`` data URLs).
- The credential comes from the host's auth (``auth``, the existing
  request-auth resolution) at each call, never from the script. The
  endpoint is the trusted row's base URL.
- One POST through the injected :class:`OperationHTTP`, never retried and
  never redirected; a 3xx is the error ``System One API error (<status>):
  redirect refused``.
- Every failure is an error result (``aborted`` once the call's ``cancel``
  is set), with Pi's texts. No resolved credential value (the key or a
  configured header's value) appears in any result: a provider error body
  that echoes one is withheld, a successful reply that echoes one is an
  error.

Declared differences: no retry (Pi ``postClassifierRequest`` retries
twice); a 300-second socket timeout per operation (Pi sets none); a token count must be a whole number (Pi keeps any positive
number), anything else counts 0 as Pi's malformed counts do; body text is
cut by code points (Pi by UTF-16 units). See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b2).
"""

from __future__ import annotations

import json
import math
import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urljoin

from pipy_harness.capture import sanitize_text
from pipy_harness.native.auth_store import ResolvedRequestAuth
from pipy_harness.native.cancellation import ProviderCancelledError
from pipy_harness.native.catalog import NativeModelCost
from pipy_harness.native.catalog_types import NativeClassifierModelSpec
from pipy_harness.native.client_identity import ClientIdentity, identity_headers
from pipy_harness.native.model_operation_http import (
    OperationHTTP,
    OperationTransportError,
    UrllibOperationHTTP,
    cancel_token_for,
)
from pipy_harness.native.model_operations import ModelCallOptions

SYSTEM_ONE_API: Final = "typesafe-system-one"
LABEL: Final = "System One API"
# Pi ``IMAGE_OPT_IN_HEADERS``: TypeSafe's opt-in for its experimental images.
IMAGE_OPT_IN_HEADER: Final = ("TypeSafe-Danger-Zone-Images", "true")
# Pi ``MAX_PROVIDER_ERROR_BODY_CHARS``.
MAX_ERROR_BODY_CHARS: Final = 4000
# Pi ``MAX_DATA_URL_IMAGES``: Clef's limit.
MAX_DATA_URL_IMAGES: Final = 4
ASSET_FORMATS: Final[Mapping[str, str]] = {"image/png": "png", "image/jpeg": "jpeg"}
DATA_URL_TYPES: Final = frozenset({"image/png", "image/jpeg", "image/webp"})
IMAGE_INPUTS: Final = frozenset({"assets", "images", "state-image-urls"})
ABORTED_MESSAGE: Final = "This operation was aborted"
REDACTED: Final = "[REDACTED]"
# A configured or model header value counts as a credential from this
# length; shorter ones (``on``, ``true``) would match ordinary text. The
# API key always counts (review round 2).
_HEADER_SECRET_LENGTH: Final = 8
ECHO_MESSAGE: Final = f"{LABEL} returned a reply that echoes a request credential"
# The default per-operation socket timeout: Pi sets none, but a connect or
# TLS handshake that stalls before the socket is registered for
# cancellation would otherwise hold the paid call forever (declared
# difference, review round 1).
DEFAULT_TIMEOUT_SECONDS: Final = 300.0


class _Failure(Exception):
    """A failure whose text becomes the result's ``errorMessage``."""


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True, slots=True)
class SystemOneClassifier:
    """The System One classifier for one provider (OpenRouter in the
    host's registration)."""

    auth: Callable[[NativeClassifierModelSpec], ResolvedRequestAuth]
    http: OperationHTTP = UrllibOperationHTTP()
    identity: ClientIdentity | None = None
    # Per socket operation (connect, each read); see DEFAULT_TIMEOUT_SECONDS.
    timeout_seconds: float | None = DEFAULT_TIMEOUT_SECONDS
    clock: Callable[[], int] = _now_ms

    def classify(
        self,
        model: NativeClassifierModelSpec,
        context: dict[str, Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]:
        output: dict[str, Any] = {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "answers": {},
            "stopReason": "stop",
            "timestamp": self.clock(),
        }
        secrets: list[str] = []
        try:
            request, extra = _request(model, context)
            url = _url(model)
            headers = self._headers(model, url, extra, secrets)
            body = json.dumps(
                {"model": model.model_id, **request},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            with cancel_token_for(options.cancel) as token:
                reply = self.http.post(
                    url,
                    headers=headers,
                    body=body,
                    timeout_seconds=self.timeout_seconds,
                    cancel_token=token,
                )
            result = _reply_object(reply.status, reply.body, secrets)
            # Set before parsing answers: a request with malformed answers
            # was still billed. Usage that carries a credential (a numeric
            # header value as a token count) is not kept (review round 3).
            usage = _usage(result.get("usage"), model.cost)
            if usage is not None and not _echoes(json.dumps(usage).encode(), secrets):
                output["usage"] = usage
            # A reply that echoes a credential in any form is refused whole,
            # so none reaches the durable result (review rounds 1 to 3).
            if _echoes(reply.body, secrets):
                raise _Failure(ECHO_MESSAGE)
            answers = _answers(result.get("answers"), context)
            # A parsed number can spell a credential its wire form does not
            # (``7.3915824e7``), so the answers are checked as kept (round 4).
            if _echoes(json.dumps(answers).encode(), secrets):
                raise _Failure(ECHO_MESSAGE)
            output["answers"] = answers
            return output
        except Exception as error:  # noqa: BLE001 - Pi: classify never rejects
            cancelled = options.cancel is not None and options.cancel.is_set()
            output["stopReason"] = "aborted" if cancelled else "error"
            output["errorMessage"] = _error_text(error, self, secrets)
            return output

    def _headers(
        self,
        model: NativeClassifierModelSpec,
        url: str,
        extra: Mapping[str, str],
        secrets: list[str],
    ) -> dict[str, str]:
        """Pi ``requestHeaders``: identity, bearer auth and content type,
        then the image opt-in, then the configured and model headers. The
        resolved credential values go to ``secrets`` for scrubbing."""

        resolved = self.auth(model)
        if not resolved.ok:
            raise _Failure(
                resolved.error or f"No API key for provider: {model.provider_name}"
            )
        secrets.extend(_secrets(resolved))
        api_key = resolved.api_key
        if not api_key:
            raise _Failure(f"No API key for provider: {model.provider_name}")
        return _merge(
            identity_headers(self.identity, model.provider_name, target_url=url),
            {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            extra,
            resolved.headers,
        )


# -- the request -----------------------------------------------------------------------


def _request(
    model: NativeClassifierModelSpec, context: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """The System One request without the model, and the extra headers its
    images need."""

    if model.api != SYSTEM_ONE_API:
        raise _Failure(f"Unsupported classifier API: {model.api}")
    request = _wire_request(context)
    extra: dict[str, str] = {}
    images = context.get("images") or []
    if images:
        if "image" not in model.input:
            raise _Failure(f"{LABEL} does not support image input for {model.model_id}")
        image_input, opt_in = _image_settings(model)
        _add_images(model, image_input, images, request)
        if opt_in:
            extra[IMAGE_OPT_IN_HEADER[0]] = IMAGE_OPT_IN_HEADER[1]
    return request, extra


def _wire_request(context: Mapping[str, Any]) -> dict[str, Any]:
    """Pi ``wireRequest``: public ``bool`` questions as wire ``noul``."""

    return {
        "state": context.get("state"),
        "questions": {
            question_id: (
                {**question, "type": "noul"}
                if question.get("type") == "bool"
                else question
            )
            for question_id, question in context["questions"].items()
        },
    }


def _image_settings(model: NativeClassifierModelSpec) -> tuple[str, bool]:
    """Pi ``detectCompat`` with ``model.compat`` winning per field."""

    openrouter = model.provider_name == "openrouter" or "openrouter.ai" in (
        model.base_url or ""
    )
    image_input, opt_in = (
        ("state-image-urls", False) if openrouter else ("assets", True)
    )
    compat = model.compat if isinstance(model.compat, Mapping) else {}
    configured = compat.get("imageInput")
    if configured in IMAGE_INPUTS:
        image_input = configured
    flag = compat.get("sendImageOptInHeader")
    if isinstance(flag, bool):
        opt_in = flag
    return image_input, opt_in


def _add_images(
    model: NativeClassifierModelSpec,
    image_input: str,
    images: list[Mapping[str, Any]],
    request: dict[str, Any],
) -> None:
    """Pi ``addImages``."""

    model_id = model.model_id
    if image_input == "images":
        if len(images) > MAX_DATA_URL_IMAGES:
            raise _Failure(
                f"{LABEL} accepts at most {MAX_DATA_URL_IMAGES} images for "
                f"{model_id}, got {len(images)}"
            )
        urls = []
        for image in images:
            if image["mimeType"] not in DATA_URL_TYPES:
                raise _Failure(
                    f"{LABEL} accepts PNG, JPEG, and WebP images for {model_id}, "
                    f"got {image['mimeType']}"
                )
            urls.append(f"data:{image['mimeType']};base64,{image['data']}")
        request["images"] = urls
        return
    if image_input == "state-image-urls":
        parts = [
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{image['mimeType']};base64,{image['data']}"
                },
            }
            for image in images
        ]
        request["state"] = [*parts, request["state"]]
        return
    assets: dict[str, Any] = {}
    for index, image in enumerate(images):
        image_format = ASSET_FORMATS.get(image["mimeType"])
        if image_format is None:
            raise _Failure(
                f"{LABEL} accepts PNG and JPEG images for {model_id}, "
                f"got {image['mimeType']}"
            )
        assets[f"<image-{index + 1}>"] = {
            "type": "image",
            "format": image_format,
            "data_base64": image["data"],
        }
    request["assets"] = assets
    request["state"] = [*assets, request["state"]]


def _url(model: NativeClassifierModelSpec) -> str:
    """Pi ``new URL("systemone", <baseUrl without trailing slashes>/)``."""

    if not model.base_url:
        raise _Failure(f"{LABEL} has no base URL for {model.model_id}")
    return urljoin(model.base_url.rstrip("/") + "/", "systemone")


def _merge(*sources: Mapping[str, str]) -> dict[str, str]:
    """Later sources win; names compare without case and the winning
    spelling is kept (Pi ``providerHeadersToRecord``)."""

    merged: dict[str, tuple[str, str]] = {}
    for source in sources:
        for name, value in source.items():
            merged.pop(name.lower(), None)
            merged[name.lower()] = (name, value)
    return dict(merged.values())


def _secrets(resolved: ResolvedRequestAuth) -> list[str]:
    """The resolved key and every configured or model header value of
    :data:`_HEADER_SECRET_LENGTH` characters or more, with each such
    whitespace-separated part (the token of a ``Bearer`` override, review
    round 3)."""

    found: set[str] = set()
    for value in (*resolved.headers.values(), *resolved.configured_headers.values()):
        for part in (value, *value.split()):
            if len(part) >= _HEADER_SECRET_LENGTH:
                found.add(part)
    if resolved.api_key:
        # A padded key can be accepted trimmed (review round 4).
        found.update(key for key in (resolved.api_key, resolved.api_key.strip()) if key)
    return list(found)


def _scrubbed(text: str, secrets: list[str]) -> str:
    """The last guard on an error text: every credential replaced."""

    # Longest first, so a value containing another is replaced whole.
    for secret in sorted(set(secrets), key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    return text


# A run of ``\uXXXX`` escapes (decoded together, so surrogate pairs join)
# or one short escape; scanning left to right, an escaped backslash is
# consumed before the text after it, as a JSON parser reads it.
_JSON_ESCAPES = re.compile(r'(?:\\u[0-9a-fA-F]{4})+|\\["\\/bfnrt]')
_UNESCAPE_LEVELS = 4


def _unescaped(text: str) -> str:
    return _JSON_ESCAPES.sub(lambda match: json.loads(f'"{match.group()}"'), text)


def _echoes(body: bytes, secrets: list[str]) -> bool:
    """Whether a reply carries a credential, literally or behind JSON
    escapes. The escapes are decoded wherever they stand, not by parsing
    the body, so a duplicate field, a body that is not JSON or a twice
    escaped spelling hides nothing (review round 3)."""

    if not secrets:
        return False
    text = body.decode("utf-8", "replace")
    # The credentials' own JSON spellings, which a long backslash run
    # before them can keep from the bounded decoding (review round 4).
    for secret in secrets:
        spellings = (
            json.dumps(secret)[1:-1],
            json.dumps(secret, ensure_ascii=False)[1:-1],
        )
        if any(spelling in text for spelling in spellings):
            return True
    for _ in range(_UNESCAPE_LEVELS):
        if any(secret in text for secret in secrets):
            return True
        decoded = _unescaped(text)
        if decoded == text:
            return False
        text = decoded
    return any(secret in text for secret in secrets)


# -- the reply -------------------------------------------------------------------------


def _status_message(status: int, body: bytes, secrets: list[str]) -> str:
    """Pi ``formatProviderError`` for ``httpError``: the trimmed body, cut
    at :data:`MAX_ERROR_BODY_CHARS`, else the bare status text. A body that
    echoes a credential in any form is withheld whole (review rounds 1 and
    2)."""

    if _echoes(body, secrets):
        return (
            f"{LABEL} error ({status}): response body withheld, it echoes a "
            "request credential"
        )
    text = body.decode("utf-8", "replace").strip()
    if not text:
        return f"{LABEL} error ({status}): {LABEL} returned {status}"
    if len(text) > MAX_ERROR_BODY_CHARS:
        text = (
            f"{text[:MAX_ERROR_BODY_CHARS]}... "
            f"[truncated {len(text) - MAX_ERROR_BODY_CHARS} chars]"
        )
    return f"{LABEL} error ({status}): {text}"


def _reply_object(status: int, body: bytes, secrets: list[str]) -> dict[str, Any]:
    """The reply's System One output object, or the failure Pi reports:
    a redirect is refused, any other non-2xx is ``formatProviderError``."""

    if 300 <= status < 400:
        raise _Failure(f"{LABEL} error ({status}): redirect refused")
    if not 200 <= status < 300:
        raise _Failure(_status_message(status, body, secrets))
    return _output(_decoded(body))


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _decoded(body: bytes) -> Any:
    """``JSON.parse``: bare ``NaN`` and ``Infinity`` are not JSON (review
    round 1)."""

    try:
        return json.loads(body.decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _Failure(f"{LABEL} returned invalid JSON") from None


def _output(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _Failure(f"{LABEL} returned an unexpected response")
    return body


def _number(value: Any, field: str) -> float | int:
    """Pi ``requiredNumber``: a finite number. An integer too large for a
    float is JavaScript's ``Infinity`` there, so it is invalid too."""

    if not isinstance(value, bool) and isinstance(value, (int, float)):
        number: float | int = value
        try:
            finite = math.isfinite(number)
        except OverflowError:
            finite = False
        if finite:
            return number
    raise _Failure(f"{LABEL} returned an invalid {field}")


def _probabilities(value: Any, question_id: str) -> dict[str, float | int]:
    if not isinstance(value, dict):
        raise _Failure(f"{LABEL} returned invalid probabilities for {question_id}")
    return {
        key: _number(probability, f"probability for {question_id}.{key}")
        for key, probability in value.items()
    }


def _answers(value: Any, context: Mapping[str, Any]) -> dict[str, Any]:
    """Pi ``parseAnswers``: one answer per question, in question order."""

    if not isinstance(value, dict):
        raise _Failure(f"{LABEL} returned an unexpected response")
    answers: dict[str, Any] = {}
    for question_id, question in context["questions"].items():
        answer = value.get(question_id)
        if not isinstance(answer, dict):
            raise _Failure(f"{LABEL} did not return an answer for {question_id}")
        kind = question.get("type")
        if kind == "choice":
            if answer.get("type") != "choice" or not isinstance(
                answer.get("choice"), str
            ):
                raise _Failure(
                    f"{LABEL} did not return a choice answer for {question_id}"
                )
            answers[question_id] = {
                "type": "choice",
                "choice": answer["choice"],
                "probabilities": _probabilities(
                    answer.get("probabilities"), question_id
                ),
                "confidence": _number(
                    answer.get("confidence"), f"confidence for {question_id}"
                ),
            }
        elif kind == "score":
            if answer.get("type") != "score":
                raise _Failure(
                    f"{LABEL} did not return a score answer for {question_id}"
                )
            answers[question_id] = {
                "type": "score",
                "score": _number(answer.get("score"), f"score for {question_id}"),
                "confidence": _number(
                    answer.get("confidence"), f"confidence for {question_id}"
                ),
            }
        else:
            if answer.get("type") != "noul":
                raise _Failure(
                    f"{LABEL} did not return a bool answer for {question_id}"
                )
            answers[question_id] = {
                "type": "bool",
                "probability": _number(
                    answer.get("noul"), f"probability for {question_id}"
                ),
            }
    return answers


def _token_count(value: Any) -> int:
    """Pi ``tokenCount``: a positive count, else 0. Pipy's usage counts are
    whole numbers, so a fractional count is 0 too (declared difference)."""

    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        # Pi: a count beyond a float's range is ``Infinity``, not finite.
        return value if 0 < value <= sys.float_info.max else 0
    if isinstance(value, float) and math.isfinite(value) and value > 0:
        return int(value) if value.is_integer() else 0
    return 0


def _usage(value: Any, cost: NativeModelCost) -> dict[str, Any] | None:
    """Pi ``parseClassifierUsage`` priced by ``calculateCost``: no usage
    without either token field."""

    if not isinstance(value, dict) or (
        "input_tokens" not in value and "output_tokens" not in value
    ):
        return None
    tokens_in = _token_count(value.get("input_tokens"))
    tokens_out = _token_count(value.get("output_tokens"))
    rates: Any = cost
    matched = -1.0
    for tier in cost.tiers:
        if tokens_in > tier.input_tokens_above > matched:
            rates = tier
            matched = tier.input_tokens_above
    cost_in = rates.input / 1_000_000 * tokens_in
    cost_out = rates.output / 1_000_000 * tokens_out
    return {
        "input": tokens_in,
        "output": tokens_out,
        "cacheRead": 0,
        "cacheWrite": 0,
        "totalTokens": tokens_in + tokens_out,
        "cost": {
            "input": cost_in,
            "output": cost_out,
            "cacheRead": 0.0,
            "cacheWrite": 0.0,
            "total": cost_in + cost_out,
        },
    }


def _error_text(
    error: Exception, classifier: SystemOneClassifier, secrets: list[str]
) -> str:
    """The error's text, withheld when it carries a credential in any
    spelling (a transport error can quote a provider's status line, review
    round 4); ``_scrubbed`` stays the last literal guard."""

    text = _message(error, classifier)
    if not isinstance(error, _Failure) and _echoes(text.encode(), secrets):
        return (
            f"{LABEL} request failed: reason withheld, it echoes a request credential"
        )
    return _scrubbed(text, secrets)


def _message(error: Exception, classifier: SystemOneClassifier) -> str:
    if isinstance(error, _Failure):
        return str(error)
    if isinstance(error, ProviderCancelledError):
        return ABORTED_MESSAGE
    if isinstance(error, OperationTransportError):
        return f"{LABEL} request failed: {error}"
    if isinstance(error, TimeoutError) and classifier.timeout_seconds is not None:
        return f"Request timed out after {round(classifier.timeout_seconds * 1000)}ms"
    if isinstance(error, OSError):
        return f"{LABEL} request failed: {sanitize_text(str(error)) or type(error).__name__}"
    text = str(error)
    return text or type(error).__name__


__all__ = [
    "LABEL",
    "SYSTEM_ONE_API",
    "SystemOneClassifier",
]
