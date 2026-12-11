"""DE45c-R5: an inner retry stops once the provider's response opened.

pi-ai's ``retryProviderRequest`` wraps opening the request (the SDK call that
resolves with the response headers); a stream that breaks after that is never
sent again. The native transports mark such a failure
(``provider_response_opened``) so the durable transport does not resend it.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from test_native_responses_streaming import _catalog_provider, _Reply, _request, _server

from pipy_harness.native.durable.generation_transport import inner_retry_delay_ms
from pipy_harness.native.http import (
    RESPONSE_OPENED,
    ProviderHTTPError,
    UrllibJsonHTTPClient,
)
from pipy_harness.native.models import ProviderResult
from pipy_harness.status import HarnessStatus

NOW = datetime(2026, 12, 11, tzinfo=UTC)


def _retried(metadata: dict[str, Any] | None) -> bool:
    result = ProviderResult(
        status=HarnessStatus.FAILED,
        provider_name="openai",
        model_id="gpt-test",
        started_at=NOW,
        ended_at=NOW,
        error_message="failed",
        metadata=metadata,
    )
    return inner_retry_delay_ms(result, 0, 60_000, lambda: 0.0) is not None


@pytest.mark.parametrize(
    "events",
    [[], [{"type": "response.created", "response": {"status": "in_progress"}}]],
)
def test_a_responses_stream_that_breaks_after_opening_is_not_retried(
    tmp_path: Path, events: list[dict]
) -> None:
    with _server(_Reply(events)) as (url, requests):
        provider = _catalog_provider(tmp_path, url)
        result = provider.complete(_request(tmp_path, provider))
    assert len(requests) == 1 and result.status is HarnessStatus.FAILED
    assert result.metadata is not None
    assert result.metadata["retryable"] is True
    assert result.metadata[RESPONSE_OPENED] is True
    assert not _retried(result.metadata)


def test_a_responses_status_failure_is_still_retried(tmp_path: Path) -> None:
    with _server(_Reply(status=503)) as (url, _):
        provider = _catalog_provider(tmp_path, url)
        result = provider.complete(_request(tmp_path, provider))
    assert result.metadata is not None and RESPONSE_OPENED not in result.metadata
    assert _retried(result.metadata)


@contextmanager
def _truncating_server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "100")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b'{"id"')
            self.wfile.flush()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.02))
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5)


def _client() -> UrllibJsonHTTPClient:
    return UrllibJsonHTTPClient(
        provider_label="Synthetic",
        status_error_class=ProviderHTTPError,
        transport_error_class=ProviderHTTPError,
        parse_error_class=ProviderHTTPError,
    )


def test_a_json_body_cut_after_the_headers_is_marked_opened() -> None:
    with _truncating_server() as url:
        with pytest.raises(ProviderHTTPError) as caught:
            _client().post_json(url, headers={}, body={}, timeout_seconds=5)
    assert caught.value.metadata == {"retryable": True, RESPONSE_OPENED: True}
    assert not _retried(caught.value.metadata)


def test_a_refused_connection_is_not_marked_opened() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(ProviderHTTPError) as caught:
        _client().post_json(
            f"http://127.0.0.1:{port}", headers={}, body={}, timeout_seconds=5
        )
    assert caught.value.metadata == {"retryable": True}
    assert _retried(caught.value.metadata)
