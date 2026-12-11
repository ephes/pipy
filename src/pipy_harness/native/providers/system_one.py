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
  configured header's value) appears in any result. One rule decides it:
  every text that would enter the result (an error message, the error
  body before its cut, the kept answers and usage) is compared with the
  credentials in one canonical form (:func:`_canonical`); a text that
  carries one is withheld whole or makes the call an error, never
  rewritten.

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
# A configured or model header value counts as a credential from this many
# letters and digits; shorter ones (``on``, ``true``) would match ordinary
# text. The API key always counts (review round 2).
_HEADER_SECRET_LENGTH: Final = 8
ECHO_MESSAGE: Final = f"{LABEL} returned a reply that echoes a request credential"
WITHHELD_MESSAGE: Final = (
    f"{LABEL} request failed: reason withheld, it echoes a request credential"
)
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
        secrets: set[str] = set()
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
            # was still billed. Usage and answers are checked as kept, so
            # a parsed number spells what it is stored as (review round 5).
            usage = _usage(result.get("usage"), model.cost)
            if usage is not None:
                if _carries(json.dumps(usage), secrets):
                    raise _Failure(ECHO_MESSAGE)
                output["usage"] = usage
            answers = _answers(result.get("answers"), context)
            if _carries(json.dumps(answers, ensure_ascii=False), secrets):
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
        secrets: set[str],
    ) -> dict[str, str]:
        """Pi ``requestHeaders``: identity, bearer auth and content type,
        then the image opt-in, then the configured and model headers. The
        resolved credentials' canonical forms go to ``secrets``."""

        resolved = self.auth(model)
        if not resolved.ok:
            raise _Failure(
                resolved.error or f"No API key for provider: {model.provider_name}"
            )
        secrets.update(_secrets(resolved))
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


def _secrets(resolved: ResolvedRequestAuth) -> set[str]:
    """The canonical forms of the resolved key and of every configured or
    model header value with :data:`_HEADER_SECRET_LENGTH` letters and
    digits or more, and of each such whitespace-separated part (the token
    of a ``Bearer`` override, review round 3)."""

    found: set[str] = set()
    for value in (*resolved.headers.values(), *resolved.configured_headers.values()):
        for part in (value, *value.split()):
            found.update(
                form for form in _canonical(part) if len(form) >= _HEADER_SECRET_LENGTH
            )
    if resolved.api_key:
        forms = {form for form in _canonical(resolved.api_key) if form}
        # A key without letters or digits is compared as it stands, padded
        # and trimmed (review round 5).
        found.update(
            forms
            or {key for key in (resolved.api_key, resolved.api_key.strip()) if key}
        )
    return found


_HEX_DIGITS: Final = frozenset("0123456789abcdefABCDEF")
_CONTROL_ESCAPES: Final = frozenset("bfnrt")
_NOT_ALNUM = re.compile(r"[\W_]+")


def _decoded_escapes(text: str, *, drop_controls: bool) -> str:
    """``text`` with every ``\\uXXXX`` escape decoded until none is left,
    however deep it is nested or however its backslash is itself spelled
    (``\\u005c``); surrogate pairs join. With ``drop_controls`` a control
    escape (``\\n``, also one that decoding produces) is dropped as the
    separator it stands for. An escape is found where it ends, on a stack,
    so the work stays linear in the text."""

    if "\\" not in text:
        return text
    out: list[str] = []
    for char in text:
        out.append(char)
        while True:
            if (
                drop_controls
                and len(out) >= 2
                and out[-2] == "\\"
                and out[-1] in _CONTROL_ESCAPES
            ):
                del out[-2:]
                break
            # A backslash, ``u`` and four hex digits on top. Backslashes
            # before it (a deeper escape's) stay: they are no letter or digit.
            if not (
                len(out) >= 6
                and out[-6] == "\\"
                and out[-5] == "u"
                and all(digit in _HEX_DIGITS for digit in out[-4:])
            ):
                break
            code = int("".join(out[-4:]), 16)
            del out[-6:]
            if 0xDC00 <= code <= 0xDFFF and out and 0xD800 <= ord(out[-1]) <= 0xDBFF:
                code = 0x10000 + ((ord(out.pop()) - 0xD800) << 10) + (code - 0xDC00)
            out.append(chr(code))
    return "".join(out)


def _canonical(text: str) -> tuple[str, str, str]:
    """The one form credentials and provider texts are compared in: only
    letters and digits, taken from the text as it stands, with every escape
    decoded and control escapes dropped, and with every escape decoded and
    control escapes kept as letters (a ``\\n`` may be a line break or a
    backslash and an ``n``). Separators, line breaks, quoting, a number's
    point and exponent sign and every JSON escape drop out, so no spelling
    of these kinds hides a credential (review round 5)."""

    return (
        _NOT_ALNUM.sub("", text),
        _NOT_ALNUM.sub("", _decoded_escapes(text, drop_controls=True)),
        _NOT_ALNUM.sub("", _decoded_escapes(text, drop_controls=False)),
    )


def _carries(text: str, secrets: set[str]) -> bool:
    """Whether ``text`` carries a credential (given as canonical forms, a
    key without letters or digits as it stands)."""

    if not secrets:
        return False
    views = (text, *_canonical(text))
    return any(secret in view for view in views for secret in secrets)


# -- the reply -------------------------------------------------------------------------


def _status_message(status: int, body: bytes, secrets: set[str]) -> str:
    """Pi ``formatProviderError`` for ``httpError``: the trimmed body, cut
    at :data:`MAX_ERROR_BODY_CHARS`, else the bare status text. The whole
    body is checked before the cut, so no prefix of a credential survives
    it; a body that carries one is withheld whole (review rounds 1 and 2)."""

    text = body.decode("utf-8", "replace").strip()
    if _carries(text, secrets):
        return (
            f"{LABEL} error ({status}): response body withheld, it echoes a "
            "request credential"
        )
    if not text:
        return f"{LABEL} error ({status}): {LABEL} returned {status}"
    if len(text) > MAX_ERROR_BODY_CHARS:
        text = (
            f"{text[:MAX_ERROR_BODY_CHARS]}... "
            f"[truncated {len(text) - MAX_ERROR_BODY_CHARS} chars]"
        )
    return f"{LABEL} error ({status}): {text}"


def _reply_object(status: int, body: bytes, secrets: set[str]) -> dict[str, Any]:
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
    error: Exception, classifier: SystemOneClassifier, secrets: set[str]
) -> str:
    """The error's text, withheld whole when it carries a credential (a
    transport error can quote a provider's status line, review round 4)."""

    text = _message(error, classifier)
    return WITHHELD_MESSAGE if _carries(text, secrets) else text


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
