"""A running task's cooperative shutdown signal and its tool-port claim.

``TaskSignal`` moved here from ``scheduler.py`` (DE36a2). A tool's worker
enters its port only through ``claim(cancel_event)``: under the signal's
own lock it fails once the signal is set, and otherwise records the port's
cancellation event, which every later ``_signal`` sets in the same locked
step. A claim and a signal are therefore totally ordered: a claim after
the signal never enters the port, and a port entered before it sees its
``ToolContext.cancel_event`` set by the time the signal returns
(``docs/specs/2026-12-08-durable-de36-slices.md``, decision 4 (e)).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading


class TaskSignal:
    """Thread-safe cooperative shutdown signal; a waiter cannot cancel it."""

    def __init__(self) -> None:
        self._future: concurrent.futures.Future[None] = concurrent.futures.Future()
        self._lock = threading.Lock()
        self._set = False
        self._claimed: list[threading.Event] = []

    @property
    def cancelled(self) -> bool:
        return self._set

    async def wait(self) -> None:
        await asyncio.shield(asyncio.wrap_future(self._future))

    def claim(self, cancel_event: threading.Event | None = None) -> bool:
        """Enter the tool port: ``False`` once the signal is set; otherwise
        ``cancel_event`` is set together with the signal from now on."""
        with self._lock:
            if self._set:
                return False
            if cancel_event is not None:
                self._claimed.append(cancel_event)
            return True

    def _signal(self) -> None:
        # Only the host signals; the lock orders it against ``claim``.
        with self._lock:
            if self._set:
                return
            self._set = True
            for event in self._claimed:
                event.set()
        if not self._future.done():
            self._future.set_result(None)


__all__ = ["TaskSignal"]
