"""Fakes and local servers for the paid model transports' tests (DE38b2,
DE38b3): an injected :class:`OperationHTTP` that records every request
and answers from a script, and local HTTP servers for the real urllib
transport."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.model_operation_http import OperationReply


@dataclass
class Sent:
    url: str
    headers: dict[str, str]
    body: bytes
    timeout_seconds: float | None

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    def header(self, name: str) -> str | None:
        found = [v for k, v in self.headers.items() if k.lower() == name.lower()]
        assert len(found) <= 1, self.headers
        return found[0] if found else None


Reply = OperationReply | BaseException | Callable[[CancelToken], OperationReply]


@dataclass
class FakeHTTP:
    """Records every outgoing request and answers from a script."""

    replies: list[Reply] = field(default_factory=list)
    sent: list[Sent] = field(default_factory=list)

    def post(
        self,
        url: str,
        *,
        headers: Any,
        body: bytes,
        timeout_seconds: float | None,
        cancel_token: CancelToken,
    ) -> OperationReply:
        self.sent.append(Sent(url, dict(headers), body, timeout_seconds))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            return reply(cancel_token)
        return reply


def ok(body: Any, status: int = 200) -> OperationReply:
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    return OperationReply(status=status, body=payload)


@dataclass
class Seen:
    path: str
    headers: dict[str, str]


@contextmanager
def server(
    respond: Callable[[http.server.BaseHTTPRequestHandler, list[Seen]], None],
) -> Iterator[tuple[str, list[Seen]]]:
    seen: list[Seen] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server's name
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            seen.append(Seen(self.path, {k: v for k, v in self.headers.items()}))
            respond(self, seen)

        def do_GET(self) -> None:  # noqa: N802
            seen.append(Seen(self.path, {k: v for k, v in self.headers.items()}))
            respond(self, seen)

        def log_message(self, *args: Any) -> None:
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(10)


def send(
    handler: http.server.BaseHTTPRequestHandler,
    status: int,
    body: bytes,
    **headers: str,
) -> None:
    handler.send_response(status)
    for name, value in headers.items():
        handler.send_header(name.replace("_", "-"), value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
