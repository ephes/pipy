"""SIGTERM and SIGHUP end pipy like an exit, not like a kill.

Python's default action for both signals ends the process at once: no
``finally`` block and no ``atexit`` hook runs. A session would then leave its
terminal in raw mode and its MCP server processes running. While
``exit_on_termination_signals()`` is active, the first of these signals
raises ``SystemExit`` on the main thread instead, so the session unwinds as
it does for any other exit.

Unwinding waits for the code of a tool or an extension hook, and nothing can
stop that code: Python cannot end a thread. So the wait is bounded. A process
that has not ended ``TERMINATION_GRACE_SECONDS`` after the signal ends without
further cleanup, as after a crash, and so does a durable session on a second
Ctrl+C (``watch_interrupts``) after ``INTERRUPT_GRACE_SECONDS``.
"""

from __future__ import annotations

import os
import signal
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import FrameType

_SIGNAL_NAMES = ("SIGTERM", "SIGHUP")  # SIGHUP does not exist on Windows.
TERMINATION_GRACE_SECONDS = 10.0
INTERRUPT_GRACE_SECONDS = 2.0
# How long the last steps of a forced end may take.
_LAST_STEP_SECONDS = 1.0

# What a forced end still does, such as restoring the terminal.
_last_steps: list[Callable[[], object]] = []


class TerminationExit(SystemExit):
    """The exit a termination signal asked for, not some code's
    ``sys.exit()``: nothing may turn it into an ordinary error."""


def _end_within(seconds: float, status: int) -> None:
    """End the process with ``status`` after ``seconds`` unless it ended
    before. The timer outlives every context here: interpreter shutdown
    joins the thread of a blocked tool, too."""

    def end() -> None:
        def run() -> None:
            for step in reversed(_last_steps):
                step()

        # On a thread of its own: a step may wait for a lock that the
        # blocked code holds.
        steps = threading.Thread(target=run, daemon=True)
        try:
            steps.start()
            steps.join(_LAST_STEP_SECONDS)
        finally:
            os._exit(status)

    timer = threading.Timer(seconds, end)
    timer.daemon = True
    timer.start()


@contextmanager
def before_forced_end(step: Callable[[], object]) -> Iterator[None]:
    """Run ``step`` when the process is forced to end meanwhile."""

    _last_steps.append(step)
    try:
        yield
    finally:
        _last_steps.remove(step)


class Interrupts:
    """Which Ctrl+C no longer waits for a clean end (``watch_interrupts``)."""

    def __init__(self, *, leaving: bool) -> None:
        self._first_leaves = leaving
        self._leaving = False
        self._received = False
        self._forced = False
        # A Ctrl+C ended the session, so the process is on its way out.
        self.ending = False

    def leaving(self, *, interrupted: bool) -> None:
        """The session ends, ``interrupted`` by a Ctrl+C or not: the next
        Ctrl+C forces it."""
        self._leaving = True
        self.ending = self.ending or interrupted

    def force(self) -> None:
        """End the process soon, however much still runs. Only a real
        Ctrl+C can ask for it."""
        if self._received and not self._forced:
            self._forced = True
            _end_within(INTERRUPT_GRACE_SECONDS, 128 + signal.SIGINT)

    def _handle(self, signum: int, frame: FrameType | None) -> None:
        self._received = True
        if self._leaving:
            # The session is unwinding already: let it, for a moment.
            self.ending = True
            self.force()
            return
        self._leaving = self.ending = self._first_leaves
        signal.default_int_handler(signum, frame)


@contextmanager
def watch_interrupts(*, leaving: bool) -> Iterator[Interrupts]:
    """Let a repeated Ctrl+C end the process even while the code of a tool
    or a hook blocks. A Ctrl+C raises ``KeyboardInterrupt`` as usual until
    the session is ending.

    With ``leaving`` the first Ctrl+C ends the session and the second one
    forces it; otherwise the caller says when the session is ending
    (``Interrupts.leaving``). As with the termination signals, only the
    default action is replaced, only on the main thread, and the handler
    stays once a Ctrl+C sent the process on its way out.
    """

    interrupts = Interrupts(leaving=leaving)
    if (
        threading.current_thread() is not threading.main_thread()
        or signal.getsignal(signal.SIGINT) is not signal.default_int_handler
    ):
        yield interrupts
        return
    signal.signal(signal.SIGINT, interrupts._handle)
    try:
        yield interrupts
    finally:
        if not interrupts.ending:
            signal.signal(signal.SIGINT, signal.default_int_handler)


@contextmanager
def exit_on_termination_signals() -> Iterator[None]:
    """Turn the first SIGTERM or SIGHUP into ``SystemExit(128 + signal)``.

    A signal that does not have its default action is left alone: one that is
    ignored (``nohup``) stays ignored, and a handler of the embedding program
    stays in charge. Off the main thread, where no handler can be installed,
    nothing changes.

    Later signals are ignored, so they cannot cut the shutdown short; it has
    ``TERMINATION_GRACE_SECONDS``. For the
    same reason the handlers stay installed once a signal was received; the
    process is on its way out. Otherwise the previous actions are restored on
    leaving.
    """

    if threading.current_thread() is not threading.main_thread():
        yield
        return
    received = False

    def handle(signum: int, frame: FrameType | None) -> None:
        nonlocal received
        if received:
            return
        received = True
        _end_within(TERMINATION_GRACE_SECONDS, 128 + signum)
        raise TerminationExit(128 + signum)

    installed: list[signal.Signals] = []
    for name in _SIGNAL_NAMES:
        signum = getattr(signal, name, None)
        if signum is None or signal.getsignal(signum) is not signal.SIG_DFL:
            continue
        signal.signal(signum, handle)
        installed.append(signum)
    try:
        yield
    finally:
        if not received:
            for signum in installed:
                signal.signal(signum, signal.SIG_DFL)
