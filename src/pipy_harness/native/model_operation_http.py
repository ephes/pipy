"""The HTTP boundary of the paid model operations (DE38b2, shared with b3).

The classifier (DE38b2) and image (DE38b3) transports post one JSON
request per invocation through an injectable :class:`OperationHTTP`, so
tests capture the outgoing request without a network. The standard-library
implementation, :class:`UrllibOperationHTTP`:

- **never follows a redirect** (DE38 decision 4): a 3xx comes back as an
  :class:`OperationReply` with its status, and nothing is sent to its
  ``Location``, so a provider credential cannot reach another origin;
- returns every other HTTP status with its body, for the transport's own
  error text (Pi ``formatProviderError``);
- raises :class:`OperationTransportError` when the request cannot reach
  the provider, and ``ProviderCancelledError`` once the call's
  :class:`~pipy_harness.native.cancellation.CancelToken` was cancelled
  (the open socket is shut down, as on the chat path);
- **sends once**: there is no retry here or in the transports, so one
  invocation is never dispatched twice (a paid child is not replay-safe;
  Pi retries inside ``postClassifierRequest``, a declared difference).

:func:`cancel_token_for` bridges a model call's ``cancel`` event to that
token for the duration of one request.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b2).
"""

from __future__ import annotations

import http.client
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

from pipy_harness.capture import sanitize_text
from pipy_harness.native.cancellation import CancelToken, ProviderCancelledError
from pipy_harness.native.http import (
    open_url_cancellable,
    read_response_cancellable,
)

# How often the bridge looks at the call's cancel event while a request runs.
_CANCEL_POLL_SECONDS = 0.02


@dataclass(frozen=True, slots=True)
class OperationReply:
    """An HTTP reply: the status and the raw body, whatever the status."""

    status: int
    body: bytes


class OperationTransportError(Exception):
    """The request did not reach the provider or its reply broke off; the
    text is sanitized and carries no header value."""


class OperationHTTP(Protocol):
    """One POST, never repeated and never redirected."""

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout_seconds: float | None,
        cancel_token: CancelToken,
    ) -> OperationReply: ...


@dataclass(frozen=True, slots=True)
class UrllibOperationHTTP:
    """:class:`OperationHTTP` over the cancellable urllib opener, with
    redirects refused."""

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout_seconds: float | None,
        cancel_token: CancelToken,
    ) -> OperationReply:
        request = urllib.request.Request(
            url, data=body, headers=dict(headers), method="POST"
        )
        try:
            response = open_url_cancellable(
                request,
                timeout_seconds=timeout_seconds,
                cancel_token=cancel_token,
                follow_redirects=False,
            )
            status, payload = read_response_cancellable(
                response, cancel_token=cancel_token
            )
        except urllib.error.HTTPError as exc:
            # A status reply. A refused redirect is closed unread: its body
            # is never used, and a server holding it open must not hold the
            # call (review round 1).
            if 300 <= exc.code < 400:
                exc.close()
                cancel_token.raise_if_cancelled()
                return OperationReply(status=exc.code, body=b"")
            try:
                payload = exc.read()
            except TimeoutError:
                # A stalled error body is the timeout, not an empty reply
                # (review round 2).
                exc.close()
                cancel_token.raise_if_cancelled()
                raise
            except (OSError, http.client.HTTPException, ValueError, AttributeError):
                payload = b""
            finally:
                exc.close()
            cancel_token.raise_if_cancelled()
            return OperationReply(status=exc.code, body=payload)
        except ProviderCancelledError:
            raise
        except urllib.error.URLError as exc:
            cancel_token.raise_if_cancelled()
            reason = getattr(exc, "reason", None)
            if isinstance(reason, TimeoutError):
                raise reason from exc
            raise OperationTransportError(_reason(reason or exc)) from exc
        except TimeoutError:
            cancel_token.raise_if_cancelled()
            raise
        except (OSError, http.client.HTTPException, ValueError, AttributeError) as exc:
            # A reset or a torn-down read; a cancel shows up as one of these.
            cancel_token.raise_if_cancelled()
            raise OperationTransportError(_reason(exc)) from exc
        return OperationReply(status=status, body=payload)


def _reason(value: object) -> str:
    text = sanitize_text(str(value)) if str(value) else ""
    return text or type(value).__name__


@contextmanager
def cancel_token_for(cancel: threading.Event | None) -> Iterator[CancelToken]:
    """A fresh token cancelled as soon as ``cancel`` is set, until the
    block ends; the watcher thread is joined before the block returns."""

    token = CancelToken()
    if cancel is None:
        yield token
        return
    if cancel.is_set():
        token.cancel()
        yield token
        return
    done = threading.Event()

    def watch() -> None:
        while not done.is_set():
            if cancel.wait(_CANCEL_POLL_SECONDS):
                token.cancel()
                return

    watcher = threading.Thread(
        target=watch, name="pipy-model-operation-cancel", daemon=True
    )
    watcher.start()
    try:
        yield token
    finally:
        done.set()
        watcher.join()


__all__ = [
    "OperationHTTP",
    "OperationReply",
    "OperationTransportError",
    "UrllibOperationHTTP",
    "cancel_token_for",
]
