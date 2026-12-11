"""What the two paid model transports share between request and result
(DE38b2's rules, factored out for DE38b3).

The classifier (:mod:`providers.system_one`) and image
(:mod:`providers.openrouter_images`) transports differ in wire shape and
parsing; everything else is one implementation here, parameterized by the
transport's error label (``System One API``, ``OpenRouter Images API``):

- **Credentials and headers** (:func:`request_headers`): the host's
  resolved auth at each call, never the script's; Pi's order (client
  identity, then ``Authorization: Bearer <key>`` and ``Content-Type``,
  then the transport's extra headers, then the configured and model
  headers), names compared without case (Pi ``providerHeadersToRecord``).
  A failed resolution or an empty key is ``No API key for provider: <name>``
  before any request.
- **One POST** (:func:`post_json`): compact ``JSON.stringify`` bytes
  through the injected :class:`~pipy_harness.native.model_operation_http.OperationHTTP`,
  never retried and never redirected, bridged to the call's ``cancel``.
- **The reply** (:func:`reply_object`): a 3xx is ``<label> error
  (<status>): redirect refused``; another non-2xx is Pi's
  ``formatProviderError`` text with the label (the trimmed body cut at
  4000 characters, else ``<label> returned <status>``); a 2xx must be a
  JSON object (bare ``NaN``/``Infinity`` are not JSON).
- **The single credential-echo rule** (spec DE38b2 decision 6):
  :func:`credential_forms` takes the canonical forms of the resolved key
  and of each configured or model header value (and each of its
  whitespace-separated parts) with at least 8 letters and digits;
  :func:`carries` compares a text with them in one canonical form (letters
  and digits only, as it stands and with every ``\\uXXXX`` escape decoded,
  control escapes dropped or kept). A text that carries one is withheld
  whole or makes the call an error, never rewritten.
- **Error texts** (:func:`error_text`): a failure's message, the transport
  error with its reason, ``Request timed out after <n>ms``, ``This
  operation was aborted``; withheld whole when it carries a credential.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b2, DE38b3).
"""

from __future__ import annotations

import json
import math
import re
import sys
import threading
from collections.abc import Mapping
from typing import Any, Final

from pipy_harness.capture import sanitize_text
from pipy_harness.native.auth_store import ResolvedRequestAuth
from pipy_harness.native.cancellation import ProviderCancelledError
from pipy_harness.native.client_identity import ClientIdentity, identity_headers
from pipy_harness.native.model_operation_http import (
    OperationHTTP,
    OperationReply,
    OperationTransportError,
    cancel_token_for,
)

# Pi ``MAX_PROVIDER_ERROR_BODY_CHARS``.
MAX_ERROR_BODY_CHARS: Final = 4000
ABORTED_MESSAGE: Final = "This operation was aborted"
# A configured or model header value counts as a credential from this many
# letters and digits; shorter ones (``on``, ``true``) would match ordinary
# text. The API key always counts (DE38b2 review round 2).
HEADER_SECRET_LENGTH: Final = 8


class OperationFailure(Exception):
    """A failure whose text becomes the result's ``errorMessage``."""


def echo_message(label: str) -> str:
    return f"{label} returned a reply that echoes a request credential"


def withheld_message(label: str) -> str:
    return f"{label} request failed: reason withheld, it echoes a request credential"


# -- the request -----------------------------------------------------------------------


def merge_headers(*sources: Mapping[str, str]) -> dict[str, str]:
    """Later sources win; names compare without case and the winning
    spelling is kept (Pi ``providerHeadersToRecord``)."""

    merged: dict[str, tuple[str, str]] = {}
    for source in sources:
        for name, value in source.items():
            merged.pop(name.lower(), None)
            merged[name.lower()] = (name, value)
    return dict(merged.values())


def request_headers(
    resolved: ResolvedRequestAuth,
    provider: str,
    *,
    identity: ClientIdentity | None,
    url: str,
    extra: Mapping[str, str],
    secrets: set[str],
) -> dict[str, str]:
    """Pi ``requestHeaders``: identity, bearer auth and content type, then
    ``extra``, then the configured and model headers. The resolved
    credentials' canonical forms go to ``secrets`` first, so every later
    text is checked against them."""

    if not resolved.ok:
        raise OperationFailure(resolved.error or f"No API key for provider: {provider}")
    secrets.update(credential_forms(resolved))
    api_key = resolved.api_key
    if not api_key:
        raise OperationFailure(f"No API key for provider: {provider}")
    return merge_headers(
        identity_headers(identity, provider, target_url=url),
        {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        extra,
        resolved.headers,
    )


def post_json(
    http: OperationHTTP,
    url: str,
    *,
    headers: Mapping[str, str],
    payload: Any,
    timeout_seconds: float | None,
    cancel: threading.Event | None,
) -> OperationReply:
    """One POST of ``payload`` as compact ``JSON.stringify`` bytes, unless
    the call is already cancelled."""

    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    with cancel_token_for(cancel) as token:
        # A call cancelled before it is sent sends nothing (Pi: the SDK
        # refuses an aborted signal before fetching).
        token.raise_if_cancelled()
        return http.post(
            url,
            headers=headers,
            body=body,
            timeout_seconds=timeout_seconds,
            cancel_token=token,
        )


# -- the credential-echo rule ----------------------------------------------------------


def credential_forms(resolved: ResolvedRequestAuth) -> set[str]:
    """The canonical forms of the resolved key and of every configured or
    model header value with :data:`HEADER_SECRET_LENGTH` letters and
    digits or more, and of each such whitespace-separated part (the token
    of a ``Bearer`` override, DE38b2 review round 3)."""

    found: set[str] = set()
    for value in (*resolved.headers.values(), *resolved.configured_headers.values()):
        for part in (value, *value.split()):
            found.update(
                form for form in canonical(part) if len(form) >= HEADER_SECRET_LENGTH
            )
    if resolved.api_key:
        # A key without letters or digits has no form and is not compared
        # (a declared limit; DE38b2 review rounds 5 and 6).
        found.update(form for form in canonical(resolved.api_key) if form)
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


def canonical(text: str) -> tuple[str, str, str]:
    """The one form credentials and provider texts are compared in: only
    letters and digits, taken from the text as it stands, with every escape
    decoded and control escapes dropped, and with every escape decoded and
    control escapes kept as letters (a ``\\n`` may be a line break or a
    backslash and an ``n``). Separators, line breaks, quoting, a number's
    point and exponent sign and every JSON escape drop out, so no spelling
    of these kinds hides a credential (DE38b2 review round 5)."""

    return (
        _NOT_ALNUM.sub("", text),
        _NOT_ALNUM.sub("", _decoded_escapes(text, drop_controls=True)),
        _NOT_ALNUM.sub("", _decoded_escapes(text, drop_controls=False)),
    )


def carries(text: str, secrets: set[str]) -> bool:
    """Whether ``text`` carries a credential (given as canonical forms)."""

    if not secrets:
        return False
    views = canonical(text)
    return any(secret in view for view in views for secret in secrets)


def refuse_echo(label: str, kept: Any, secrets: set[str]) -> None:
    """Raise the echo failure when the JSON value the result would keep
    carries a credential (checked as it is stored)."""

    if carries(json.dumps(kept, ensure_ascii=False), secrets):
        raise OperationFailure(echo_message(label))


# -- the reply -------------------------------------------------------------------------


def status_message(label: str, status: int, body: bytes, secrets: set[str]) -> str:
    """Pi ``formatProviderError`` for an HTTP error: the trimmed body, cut
    at :data:`MAX_ERROR_BODY_CHARS`, else the bare status text. The whole
    body is checked before the cut, so no prefix of a credential survives
    it; a body that carries one is withheld whole (DE38b2 review rounds 1
    and 2)."""

    text = body.decode("utf-8", "replace").strip()
    if carries(text, secrets):
        return (
            f"{label} error ({status}): response body withheld, it echoes a "
            "request credential"
        )
    if not text:
        return f"{label} error ({status}): {label} returned {status}"
    if len(text) > MAX_ERROR_BODY_CHARS:
        text = (
            f"{text[:MAX_ERROR_BODY_CHARS]}... "
            f"[truncated {len(text) - MAX_ERROR_BODY_CHARS} chars]"
        )
    return f"{label} error ({status}): {text}"


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def reply_object(
    label: str, reply: OperationReply, secrets: set[str]
) -> dict[str, Any]:
    """The reply's JSON object, or the failure Pi reports: a redirect is
    refused, any other non-2xx is ``formatProviderError``, a body that is
    not JSON (``JSON.parse``: bare ``NaN`` and ``Infinity`` are not) or not
    an object is an error."""

    status = reply.status
    if 300 <= status < 400:
        raise OperationFailure(f"{label} error ({status}): redirect refused")
    if not 200 <= status < 300:
        raise OperationFailure(status_message(label, status, reply.body, secrets))
    try:
        value = json.loads(reply.body.decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise OperationFailure(f"{label} returned invalid JSON") from None
    if not isinstance(value, dict):
        raise OperationFailure(f"{label} returned an unexpected response")
    return value


def token_count(value: Any) -> int:
    """Pi ``tokenCount`` (``value || 0`` where Pi has no helper): a
    positive count, else 0. Pipy's usage counts are whole numbers, so a
    fractional count is 0 too (declared difference)."""

    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        # Pi: a count beyond a float's range is ``Infinity``, not finite.
        return value if 0 < value <= sys.float_info.max else 0
    if isinstance(value, float) and math.isfinite(value) and value > 0:
        return int(value) if value.is_integer() else 0
    return 0


def error_text(
    label: str,
    error: Exception,
    timeout_seconds: float | None,
    secrets: set[str],
) -> str:
    """The error's text, withheld whole when it carries a credential (a
    transport error can quote a provider's status line, DE38b2 review
    round 4)."""

    text = _message(label, error, timeout_seconds)
    return withheld_message(label) if carries(text, secrets) else text


def _message(label: str, error: Exception, timeout_seconds: float | None) -> str:
    if isinstance(error, OperationFailure):
        return str(error)
    if isinstance(error, ProviderCancelledError):
        return ABORTED_MESSAGE
    if isinstance(error, OperationTransportError):
        return f"{label} request failed: {error}"
    if isinstance(error, TimeoutError) and timeout_seconds is not None:
        return f"Request timed out after {round(timeout_seconds * 1000)}ms"
    if isinstance(error, OSError):
        return f"{label} request failed: {sanitize_text(str(error)) or type(error).__name__}"
    text = str(error)
    return text or type(error).__name__


__all__ = [
    "ABORTED_MESSAGE",
    "MAX_ERROR_BODY_CHARS",
    "OperationFailure",
    "canonical",
    "carries",
    "credential_forms",
    "echo_message",
    "error_text",
    "merge_headers",
    "post_json",
    "refuse_echo",
    "reply_object",
    "request_headers",
    "status_message",
    "token_count",
    "withheld_message",
]
