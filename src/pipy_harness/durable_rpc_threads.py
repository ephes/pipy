"""The threads beside a durable RPC server's reader.

``bash``, an extension command and ``/mcp`` are answered on a thread of
their own, so the reader goes on. This owns what the server has to know of
them: which still run (a session change refuses meanwhile), which only have
their answer left, and what the shutdown waits for.
"""

from __future__ import annotations

import concurrent.futures
import threading
from collections.abc import Callable

# The kind of thread that a shutdown always waits for.
BASH = "bash"


class SideThreads:
    """The server's side threads and the admissions they scheduled."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._threads: dict[threading.Thread, str] = {}
        # Threads whose work is done: only the answer and, for a command,
        # scheduling the admission of what it queued (DE44zg) are left.
        self._answering: set[threading.Thread] = set()
        self._admitting: list[concurrent.futures.Future[None]] = []
        # Set when a signal ends the server without waiting for the command
        # threads: what they queue afterwards is not admitted.
        self._detached = False

    def start(self, kind: str, body: Callable[[], None]) -> None:
        """Run ``body`` on a thread of its own (from the reader thread)."""
        name = f"pipy-durable-rpc-{kind}"
        thread = threading.Thread(target=body, name=name, daemon=True)
        with self._lock:
            self._threads = {t: k for t, k in self._threads.items() if t.is_alive()}
            self._answering &= set(self._threads)
            self._threads[thread] = kind
        thread.start()

    def answering(self) -> None:
        """On a side thread, before its answer: nothing else it does can
        keep the client's next command waiting."""
        with self._lock:
            self._answering.add(threading.current_thread())

    def busy(self) -> bool:
        """Whether a side thread still works. One that is only answering is
        joined, so a transition the client sends after the answer meets no
        ``busy``."""
        with self._lock:
            answering = [t for t in self._threads if t in self._answering]
        for thread in answering:
            thread.join()
        return any(thread.is_alive() for thread in self._threads)

    def admit(self, schedule: Callable[[], concurrent.futures.Future[None]]) -> None:
        """Schedule the admission of what a command queued, awaited at EOF."""
        with self._lock:
            if self._detached:
                return  # A signal ended the server; its loop may be gone.
            admitting = schedule()
            self._admitting = [f for f in self._admitting if not f.done()]
            self._admitting.append(admitting)

    def finish(self, *, drain: bool) -> None:
        """At shutdown: every accepted ``bash`` records and answers before
        the store closes. EOF (``drain``) also waits for the commands and
        what they queued; without draining they must not hold the run in
        flight, which only the close ends."""
        with self._lock:
            self._detached = not drain
            threads = [t for t, k in self._threads.items() if drain or k == BASH]
        for thread in threads:
            thread.join()
        if drain:
            with self._lock:
                admitting, self._admitting = self._admitting, []
            concurrent.futures.wait(admitting)
