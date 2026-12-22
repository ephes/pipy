"""Shared HTTP transport boundary for the native provider adapters.

This module owns request execution, timeouts, and cancellation for every
provider transport: the cancellable ``urlopen`` machinery that lets an
Escape / Ctrl-C during a turn shut the in-flight socket down, the SSE framing
that splits a streaming response into event payloads (:func:`iter_sse_event_payloads`),
the explicit response lifecycle owner (:class:`SsePayloadStream`),
the transport-exception retry classifier (:func:`transport_exception_retryable`),
the small JSON response boundary (:class:`JsonResponse` / :class:`JsonHTTPClient`),
the shared :class:`UrllibJsonHTTPClient` that every plain-JSON provider adapter
reuses, the shared :class:`ProviderHTTPError` base with its declarative
HTTP-status/api-error normalization (:meth:`ProviderHTTPError.from_http_error`),
the response-body decoder, the HTTP-error metadata builder, and the safe
usage-field extractors. Provider modules import these primitives rather than
re-implementing transport concerns.
"""

from __future__ import annotations

import errno
import http.client
import json
import socket
import ssl
import urllib.error
import urllib.request
from collections.abc import Generator, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Final, Protocol, Self, TypeVar

from pipy_harness.capture import sanitize_text
from pipy_harness.native.cancellation import (
    CancelToken,
    ProviderCancelledError,
    _safe_close,
)
from pipy_harness.native.settings import DEFAULT_HTTP_IDLE_TIMEOUT_MS

# Exceptions that a concurrent :meth:`CancelToken.cancel` can surface from a
# blocked ``http.client`` read once it shuts the socket down. The expected
# symptom is ``OSError`` (the shut-down ``recv`` returns/raises), but the same
# shutdown also races ``http.client.HTTPResponse._close_conn``: one path sets
# ``self.fp = None`` while another calls ``fp.close()``, yielding
# ``AttributeError: 'NoneType' object has no attribute 'close'``. ``ValueError``
# / ``HTTPException`` cover partially-read or torn-down responses. All are benign
# artifacts of the deliberate cancellation, so callers map them to
# :class:`ProviderCancelledError` *only* when the token is actually cancelled;
# otherwise they re-raise so a genuine bug still surfaces.
CANCELLED_READ_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    http.client.HTTPException,
    AttributeError,
)


@dataclass(frozen=True, slots=True)
class JsonResponse:
    """Small JSON response boundary used by provider HTTP adapters."""

    status_code: int
    body: Mapping[str, Any]


# The idle limit of a provider request a caller sets none for (settings
# ``httpIdleTimeoutMs``): an adapter that does not stream waits this long for
# the whole answer.
DEFAULT_IDLE_TIMEOUT_SECONDS: Final = DEFAULT_HTTP_IDLE_TIMEOUT_MS / 1000.0


class JsonHTTPClient(Protocol):
    """Minimal injectable JSON HTTP client used by every provider adapter."""

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Mapping[str, Any],
        timeout_seconds: float | None,
        cancel_token: CancelToken | None = None,
    ) -> JsonResponse:
        """POST JSON and return parsed JSON metadata.

        ``cancel_token`` is threaded down from the native tool loop's
        active-turn cancellation path. When supplied, the client registers its
        in-flight connection on the token so an Escape / Ctrl-C during the turn
        shuts the socket down — during the header wait *or* the body read — and
        raises :class:`ProviderCancelledError` instead of letting the request
        finish.
        """


class _ConnectionCloser:
    """Closeable that force-unblocks a blocked socket read on an HTTP connection.

    ``socket.shutdown(SHUT_RDWR)`` is used rather than ``close()`` because a
    blocked ``recv`` in the worker thread returns immediately on shutdown
    regardless of outstanding ``makefile()`` io-refs — whereas ``socket.close()``
    defers the real fd close while a response's ``makefile`` reader is open, so
    it would not interrupt a blocked body read. Shutdown therefore unblocks both
    the header wait (``getresponse``) and a later body/stream read.

    The socket is captured at ``connect()`` time, not read from the connection at
    cancel time: for ``Connection: close`` / close-delimited responses
    ``http.client.getresponse()`` hands the socket to the ``HTTPResponse`` and
    sets ``conn.sock = None`` while ``HTTPResponse.fp`` keeps the fd open, so a
    cancel-time ``conn.sock`` lookup would find ``None`` and fail to interrupt
    the blocked body/stream read. The captured socket's fd is still open (the
    response's ``makefile`` holds an io-ref), so ``shutdown`` still unblocks it.
    """

    __slots__ = ("_conn", "_sock")

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self._sock = getattr(conn, "sock", None)

    def close(self) -> None:
        sock = (
            self._sock if self._sock is not None else getattr(self._conn, "sock", None)
        )
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        try:
            self._conn.close()
        except OSError:
            pass


_ConnectionT = TypeVar("_ConnectionT", bound=http.client.HTTPConnection)


def _registering_connection(
    base: type[_ConnectionT], cancel_token: CancelToken
) -> type[_ConnectionT]:
    """Subclass an ``http.client`` connection that registers itself on connect.

    Registering the *connection* (not just the post-``urlopen`` response) is
    what makes cancellation reach a non-streaming JSON request: such a request
    blocks inside ``getresponse()`` waiting for response headers for the entire
    time the model generates, long before any response object exists. By
    registering as soon as the socket is established, :meth:`CancelToken.cancel`
    can shut it down during that header wait — the same shutdown also unblocks a
    later body/stream ``read()`` on the same connection.
    """

    # Mypy cannot express subclassing a runtime-selected stdlib connection
    # class; ``base`` is bounded to HTTPConnection and this subclass only
    # overrides ``connect`` before returning the same concrete class family.
    class _RegisteringConnection(base):  # type: ignore[misc, valid-type]
        def connect(self) -> None:
            super().connect()
            # register() closes + raises immediately if cancel() already fired,
            # so a worker that lost the race never blocks on a doomed request.
            cancel_token.register(_ConnectionCloser(self))

    return _RegisteringConnection


class _RefuseRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never follows a redirect: urllib then raises the 3xx as ``HTTPError``,
    so no request (and no ``Authorization`` or custom header) reaches the
    ``Location`` (DE38 decision 4). The ``Location`` is not even parsed, so a
    malformed one still ends as the 3xx."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        return None

    def _refuse(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        return None

    http_error_301 = http_error_302 = http_error_303 = _refuse
    http_error_307 = http_error_308 = _refuse


def _build_cancellable_opener(
    cancel_token: CancelToken,
    *,
    follow_redirects: bool = True,
) -> urllib.request.OpenerDirector:
    """Build a urllib opener whose connections register on ``cancel_token``.

    Subclassing the default HTTP/HTTPS handlers keeps urllib's proxy, redirect,
    and HTTP-error handling intact; only the connection class is swapped for one
    that registers its socket on the token at ``connect()`` time. With
    ``follow_redirects=False`` a 3xx is raised as ``HTTPError`` instead.
    """

    class _CancelHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req: urllib.request.Request) -> Any:
            return self.do_open(
                _registering_connection(http.client.HTTPConnection, cancel_token),
                req,
            )

    class _CancelHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req: urllib.request.Request) -> Any:
            # Mirror the stdlib's https_open connection kwargs across Python
            # versions: 3.14 folds ``check_hostname`` into ``context`` and keeps
            # only ``self._context`` (no ``self._check_hostname``), while older
            # versions also expose ``self._check_hostname``. Pass each only when
            # present so this works on both without an AttributeError.
            kwargs: dict[str, Any] = {}
            context = getattr(self, "_context", None)
            if context is not None:
                kwargs["context"] = context
            check_hostname = getattr(self, "_check_hostname", None)
            if check_hostname is not None:
                kwargs["check_hostname"] = check_hostname
            return self.do_open(
                _registering_connection(http.client.HTTPSConnection, cancel_token),
                req,
                **kwargs,
            )

    handlers: list[urllib.request.BaseHandler] = [
        _CancelHTTPSHandler(),
        _CancelHTTPHandler(),
    ]
    if not follow_redirects:
        handlers.append(_RefuseRedirectHandler())
    return urllib.request.build_opener(*handlers)


def open_url_cancellable(
    request: urllib.request.Request,
    *,
    timeout_seconds: float | None,
    cancel_token: CancelToken | None = None,
    follow_redirects: bool = True,
) -> Any:
    """``urlopen`` that registers the underlying connection on the token.

    Returns the open response. With a token, a concurrent
    :meth:`CancelToken.cancel` closes the connection during the header wait or
    while the body/stream is read, surfacing :class:`ProviderCancelledError`.
    ``HTTPError`` propagates unchanged so providers keep their status handling.
    ``follow_redirects=False`` raises a 3xx as ``HTTPError`` without sending
    anything to its ``Location`` (the paid model operations, DE38b2).
    """

    if cancel_token is None:
        if not follow_redirects:
            return urllib.request.build_opener(_RefuseRedirectHandler()).open(
                request, timeout=timeout_seconds
            )
        return urllib.request.urlopen(  # noqa: S310 - URL fixed at provider construction
            request, timeout=timeout_seconds
        )
    cancel_token.raise_if_cancelled()
    opener = _build_cancellable_opener(cancel_token, follow_redirects=follow_redirects)
    try:
        return opener.open(request, timeout=timeout_seconds)
    except urllib.error.HTTPError:
        raise
    except CANCELLED_READ_ERRORS as exc:
        if cancel_token.cancelled:
            raise ProviderCancelledError("native provider turn cancelled") from exc
        raise


def urlopen_read_cancellable(
    request: urllib.request.Request,
    *,
    timeout_seconds: float | None,
    cancel_token: CancelToken | None = None,
) -> tuple[int, bytes]:
    """``urlopen`` + ``read`` that honors a :class:`CancelToken`.

    The underlying connection is registered on the token (see
    :func:`open_url_cancellable`) so a concurrent :meth:`CancelToken.cancel`
    closes the socket during the header wait *or* the body read, unblocking the
    worker and surfacing :class:`ProviderCancelledError`. ``HTTPError`` /
    ``URLError`` propagate unchanged so each provider keeps its existing
    status/transport error handling.
    """

    response = open_url_cancellable(
        request, timeout_seconds=timeout_seconds, cancel_token=cancel_token
    )
    return read_response_cancellable(response, cancel_token=cancel_token)


def read_response_cancellable(
    response: Any, *, cancel_token: CancelToken | None = None
) -> tuple[int, bytes]:
    """Status and body of a response :func:`open_url_cancellable` opened,
    closing it; a cancelled read surfaces :class:`ProviderCancelledError`."""

    if cancel_token is None:
        try:
            return response.getcode(), response.read()
        finally:
            _safe_close(response)
    try:
        status_code = response.getcode()
        payload = response.read()
    except urllib.error.HTTPError:
        raise
    except CANCELLED_READ_ERRORS as exc:
        if cancel_token.cancelled:
            raise ProviderCancelledError("native provider turn cancelled") from exc
        raise
    finally:
        _safe_close(response)
    cancel_token.raise_if_cancelled()
    return status_code, payload


# Transport ``errno`` codes that name a recoverable network condition (reset,
# refused, unreachable, broken pipe, timed out). A retry may succeed once the
# transient condition clears; other ``OSError`` codes are not retried.
RETRYABLE_TRANSPORT_ERRNOS: frozenset[int] = frozenset(
    {
        errno.ECONNABORTED,
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.EHOSTUNREACH,
        errno.ENETRESET,
        errno.ENETUNREACH,
        errno.EPIPE,
        errno.ETIMEDOUT,
    }
)


def transport_exception_retryable(exc: BaseException) -> bool | None:
    """Classify only recognized network exceptions; ``None`` means unrelated.

    Returns ``True`` for transient transport failures (timeouts, DNS failures,
    connection resets, truncated/incomplete reads, retryable ``OSError`` errnos),
    ``False`` for permanent transport failures (certificate verification, an
    invalid status line), and ``None`` for exceptions that are not recognized
    transport failures at all — the caller decides what to do with those.
    ``URLError`` is unwrapped so the underlying reason is classified.
    """

    if isinstance(exc, urllib.error.ContentTooShortError):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, BaseException) and reason is not exc:
            return transport_exception_retryable(reason)
        return None
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    if isinstance(exc, TimeoutError | socket.gaierror | ConnectionError):
        return True
    if isinstance(exc, ssl.SSLError):
        return True
    if isinstance(exc, http.client.IncompleteRead | http.client.RemoteDisconnected):
        return True
    if isinstance(exc, http.client.BadStatusLine):
        return False
    if isinstance(exc, OSError) and exc.errno in RETRYABLE_TRANSPORT_ERRNOS:
        return True
    return None


def iter_sse_event_payloads(
    response: Any,
    collected_body: list[str],
) -> Generator[str, None, None]:
    """Yield raw SSE event payload strings line-by-line from a urllib response.

    SSE events are separated by blank lines. Each line either starts with
    ``data:`` (the payload) or is a comment/keepalive starting with ``:``
    (skipped). This accumulates ``data:`` lines per event, joins them, and
    yields the stripped payload string for each non-empty, non-``[DONE]`` event
    as it arrives over the wire. The raw decoded lines are appended to
    ``collected_body`` so callers retain an after-the-fact transcript. Callers
    decode each yielded payload into their own event/error taxonomy.
    """

    data_lines: list[str] = []
    for raw in response:
        if isinstance(raw, bytes):
            line = raw.decode("utf-8", errors="replace")
        else:
            line = str(raw)
        collected_body.append(line)
        # Strip a single trailing newline so the SSE separator check works on
        # stripped lines.
        stripped_line = line.rstrip("\r\n")
        if stripped_line == "":
            payload = "\n".join(data_lines).strip()
            data_lines.clear()
            if not payload or payload == "[DONE]":
                continue
            yield payload
            continue
        if stripped_line.startswith("data:"):
            data_lines.append(stripped_line.removeprefix("data:").strip())
    # Flush any trailing event that did not end with a blank line.
    if data_lines:
        payload = "\n".join(data_lines).strip()
        if payload and payload != "[DONE]":
            yield payload


class StreamingHTTPResponse(Protocol):
    """The urllib response surface consumed by a streaming provider."""

    def getcode(self) -> int: ...

    def __iter__(self) -> Iterator[bytes]: ...

    def close(self) -> None: ...


class SsePayloadStream(Iterator[str]):
    """Own an already-open response and yield provider-neutral SSE payloads.

    The caller opens the response with :func:`open_url_cancellable`, retaining
    its own HTTP-status and connection-error policy. This iterator owns response
    closure, including before the first read. Reading/explicit close belong to
    the consuming worker; concurrent interruption uses the existing CancelToken
    connection registration rather than another cancellation owner.
    """

    def __init__(
        self,
        response: StreamingHTTPResponse,
        *,
        cancel_token: CancelToken | None = None,
    ) -> None:
        self._response = response
        self._cancel_token = cancel_token
        self._payloads = iter_sse_event_payloads(response, [])
        self._closed = False

    def __next__(self) -> str:
        if self._closed:
            raise StopIteration
        try:
            if self._cancel_token is not None:
                self._cancel_token.raise_if_cancelled()
            payload = next(self._payloads)
            if self._cancel_token is not None:
                self._cancel_token.raise_if_cancelled()
            return payload
        except StopIteration:
            self.close()
            # A socket shutdown can look like clean EOF. Cancellation wins.
            if self._cancel_token is not None:
                self._cancel_token.raise_if_cancelled()
            raise
        except CANCELLED_READ_ERRORS as exc:
            self.close()
            if self._cancel_token is not None and self._cancel_token.cancelled:
                raise ProviderCancelledError("native provider turn cancelled") from exc
            raise
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Release the response once, even if iteration never started."""

        if not self._closed:
            self._closed = True
            self._payloads.close()
            _safe_close(self._response)


def safe_http_status_metadata(status_code: int) -> dict[str, Any]:
    """Build the metadata dict carried on every HTTP-error `ProviderResult`."""

    return {"http_status": status_code}


def decode_json_object(
    payload: bytes,
    *,
    error_class: type[Exception],
    provider_label: str,
) -> Mapping[str, Any]:
    """Decode an HTTP response body as a JSON object; raise ``error_class`` on failure."""

    try:
        decoded = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise error_class(
            f"{provider_label} returned non-JSON response metadata."
        ) from exc
    if not isinstance(decoded, Mapping):
        raise error_class(
            f"{provider_label} returned unsupported JSON response metadata."
        )
    return decoded


# Anthropic reports cache counters under distinct keys; both the Anthropic
# Messages adapter and the Bedrock InvokeModel adapter (Claude on Bedrock speaks
# the same body/response shape) map them onto the normalized cache keys.
_ANTHROPIC_CACHE_USAGE_FIELDS: tuple[tuple[str, str], ...] = (
    ("cache_creation_input_tokens", "cache_write_tokens"),
    ("cache_read_input_tokens", "cached_tokens"),
)


def _usage_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def extract_anthropic_usage(value: Any) -> dict[str, int | float]:
    """Extract Anthropic Messages usage, shared by the anthropic + bedrock adapters.

    Reads the normalized usage keys directly, maps Anthropic's
    ``cache_creation_input_tokens``/``cache_read_input_tokens`` counters onto the
    normalized cache-write/cached keys, maps the 1h part of the write
    (``cache_creation.ephemeral_1h_input_tokens``) onto
    ``cache_write_1h_tokens``, and synthesizes ``total_tokens`` from
    input + output + cache reads + cache writes when the provider omits it (both
    Claude on the Anthropic API and on Bedrock report cache reads/writes
    separately from fresh input tokens).
    """

    from pipy_harness.native.usage import (
        NORMALIZED_PROVIDER_USAGE_KEYS,
        normalize_provider_usage,
    )

    if not isinstance(value, Mapping):
        return {}
    usage: dict[str, Any] = {}
    for key in NORMALIZED_PROVIDER_USAGE_KEYS:
        usage[key] = value.get(key)
    for provider_key, normalized_key in _ANTHROPIC_CACHE_USAGE_FIELDS:
        item = value.get(provider_key)
        if item is not None and usage.get(normalized_key) is None:
            usage[normalized_key] = item
    # Pi ``cacheWrite1h``: ``cache_creation.ephemeral_1h_input_tokens``.
    cache_creation = value.get("cache_creation")
    if (
        isinstance(cache_creation, Mapping)
        and usage.get("cache_write_1h_tokens") is None
    ):
        usage["cache_write_1h_tokens"] = cache_creation.get("ephemeral_1h_input_tokens")
    if usage.get("total_tokens") is None:
        input_tokens = _usage_int(usage.get("input_tokens"))
        output_tokens = _usage_int(usage.get("output_tokens"))
        if input_tokens is not None and output_tokens is not None:
            usage["total_tokens"] = (
                input_tokens
                + output_tokens
                + (_usage_int(usage.get("cached_tokens")) or 0)
                + (_usage_int(usage.get("cache_write_tokens")) or 0)
            )
    return normalize_provider_usage(usage)


def extract_responses_usage(
    value: Any,
    nested_fields: tuple[tuple[str, str], ...],
) -> dict[str, int | float]:
    """Extract Responses-style usage: identity-mapped normalized keys plus nested details.

    The Responses usage payloads carry the normalized usage keys directly and
    stash cached/cache-write/reasoning counters in nested detail objects
    (``(details_key, usage_key)`` in ``nested_fields``). Chat Completions and
    Gemini usage have their own Pi-shaped extractors in their wire modules.
    """

    from pipy_harness.native.usage import (
        NORMALIZED_PROVIDER_USAGE_KEYS,
        normalize_provider_usage,
    )

    if not isinstance(value, Mapping):
        return {}
    usage: dict[str, Any] = {}
    for key in NORMALIZED_PROVIDER_USAGE_KEYS:
        usage[key] = value.get(key)
    for details_key, usage_key in nested_fields:
        details = value.get(details_key)
        if isinstance(details, Mapping) and usage_key in details:
            usage[usage_key] = details[usage_key]
    return normalize_provider_usage(usage)


@dataclass(frozen=True, slots=True)
class ApiErrorField:
    """Declarative spec for lifting one api-error field into error metadata.

    ``source_key`` is read from the response body's ``error`` object and stored
    under ``metadata_key``. ``allow_int`` widens the accepted value type from
    ``str`` to ``str | int``; ``sanitize`` runs the value through
    :func:`sanitize_text` (as ``str``) before storing it.
    """

    source_key: str
    metadata_key: str
    sanitize: bool
    allow_int: bool


class ProviderHTTPError(Exception):
    """Shared base for sanitized provider HTTP-adapter errors.

    Carries a sanitized message and a metadata dict. Subclasses set the
    ``provider_label`` and ``api_error_fields`` class attributes so the shared
    :meth:`from_http_error` normalizes an HTTP-status failure into that
    provider's exact error metadata while returning the concrete subclass.
    """

    provider_label: ClassVar[str] = ""
    api_error_fields: ClassVar[tuple[ApiErrorField, ...]] = ()

    def __init__(
        self, message: str, *, metadata: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(sanitize_text(message))
        self.metadata: dict[str, Any] = dict(metadata or {})

    @classmethod
    def extra_error_metadata(cls, error: Mapping[str, Any]) -> dict[str, Any]:
        """Provider-specific metadata from the body's ``error`` object."""

        del error
        return {}

    @classmethod
    def from_http_error(cls, exc: urllib.error.HTTPError) -> Self:
        """Normalize a urllib ``HTTPError`` into this provider's status error.

        Builds ``{"http_status": code}`` metadata, best-effort decodes the error
        body and lifts each :class:`ApiErrorField` in ``api_error_fields`` into
        the metadata, and returns ``cls`` with the provider-labelled message. A
        non-JSON error body is swallowed (metadata keeps only the status and
        the label). Pi's overflow and provider-limit classifiers run over the
        status and the raw body; only their label is kept
        (``provider_error_class``), never the body's prose (U61).
        """

        metadata: dict[str, Any] = {"http_status": exc.code}
        raw = exc.read()
        metadata.update(_provider_error_label(exc.code, raw))
        try:
            body = decode_json_object(
                raw, error_class=cls, provider_label=cls.provider_label
            )
        except ProviderHTTPError:
            body = {}
        error = body.get("error")
        if isinstance(error, Mapping):
            for spec in cls.api_error_fields:
                value = error.get(spec.source_key)
                allowed: tuple[type, ...] = (str, int) if spec.allow_int else (str,)
                if isinstance(value, allowed):
                    metadata[spec.metadata_key] = (
                        sanitize_text(str(value)) if spec.sanitize else value
                    )
            metadata.update(cls.extra_error_metadata(error))
        return cls(
            f"{cls.provider_label} request failed with HTTP status {exc.code}.",
            metadata=metadata,
        )


def _provider_error_label(status: int, raw: object) -> dict[str, str]:
    """``{"provider_error_class": label}`` for Pi's classification of
    ``"<status> <body>"`` (the text its SDK error carries), else empty; the
    text itself is discarded."""

    from pipy_harness.native.agent.provider_retry import (
        PROVIDER_ERROR_CLASS,
        classify_provider_error_text,
    )

    # The whole body, as Pi's SDK message carries it: a match may sit after
    # a long echoed payload.
    body = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else ""
    label = classify_provider_error_text(f"{status} {body}".rstrip(), status)
    return {} if label is None else {PROVIDER_ERROR_CLASS: label}


# Failure metadata: the provider's response had opened (headers received)
# before the transport failed.
RESPONSE_OPENED = "provider_response_opened"


def _transport_retry_metadata(exc: BaseException) -> dict[str, Any]:
    """``{"retryable": bool}`` for a recognized network failure, else empty."""

    retryable = transport_exception_retryable(exc)
    return {} if retryable is None else {"retryable": retryable}


@dataclass(frozen=True, slots=True)
class UrllibJsonHTTPClient:
    """Standard-library JSON client shared by the plain-JSON provider adapters.

    ``provider_label`` names the provider in the transport (``URLError``) and
    response-parse messages. The three error classes let the client raise each
    provider's own named subclasses — status failures via
    :meth:`ProviderHTTPError.from_http_error` on ``status_error_class``, network
    failures via ``transport_error_class``, and body-decode failures via
    ``parse_error_class`` — so existing provider error handling and tests keep
    asserting on those concrete types.
    """

    provider_label: str
    status_error_class: type[ProviderHTTPError]
    transport_error_class: type[ProviderHTTPError]
    parse_error_class: type[ProviderHTTPError]

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Mapping[str, Any],
        timeout_seconds: float | None,
        cancel_token: CancelToken | None = None,
    ) -> JsonResponse:
        encoded = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=encoded,
            headers=dict(headers),
            method="POST",
        )
        # A failure after the response opened is Pi's broken stream, which
        # pi-ai's request retry never repeats (DE45c-R5).
        opened: dict[str, Any] = {}
        try:
            response = open_url_cancellable(
                request, timeout_seconds=timeout_seconds, cancel_token=cancel_token
            )
            opened = {RESPONSE_OPENED: True}
            status_code, payload = read_response_cancellable(
                response, cancel_token=cancel_token
            )
        except urllib.error.HTTPError as exc:
            raise self.status_error_class.from_http_error(exc) from exc
        except urllib.error.URLError as exc:
            reason = (
                sanitize_text(str(exc.reason))
                if getattr(exc, "reason", None)
                else "request failed"
            )
            raise self.transport_error_class(
                f"{self.provider_label} request failed: {reason}",
                metadata={**_transport_retry_metadata(exc), **opened},
            ) from exc
        except (OSError, http.client.HTTPException) as exc:
            # A connection reset or timeout while reading the response. Pi's
            # retry classifier matches Node's text for these; pipy carries the
            # structured transport classification instead.
            retryable = transport_exception_retryable(exc)
            if retryable is None:
                raise
            reason = sanitize_text(str(exc)) or type(exc).__name__
            raise self.transport_error_class(
                f"{self.provider_label} request failed: {reason}",
                metadata={"retryable": retryable, **opened},
            ) from exc

        return JsonResponse(
            status_code=status_code,
            body=decode_json_object(
                payload,
                error_class=self.parse_error_class,
                provider_label=self.provider_label,
            ),
        )
