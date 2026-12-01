"""One-shot foreground timers owned by the scheduler's phase loop.

Based on Pi durable 1.5 timers.ts (f9a26365), MIT, Mario Zechner.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

Disarm = Callable[[], None]
SetTimer = Callable[[Callable[[], None], float], Disarm | None]


class ForegroundTimers:
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        set_timer: SetTimer | None,
        report: Callable[[BaseException], None],
    ) -> None:
        self.loop = loop
        self.set_timer = set_timer
        self.report = report
        self._reported_fallback = False

    def arm(self, callback: Callable[[], None], delay: float) -> Disarm:
        """Serialize host delivery, including a synchronous or repeated fire."""
        timer = _Delivery(self.loop, callback, self.report)
        delay = max(0, delay)
        if self.set_timer is not None:
            try:
                disarm = self.set_timer(timer.post, delay)
                if disarm is None:
                    raise RuntimeError("Host declined a foreground timer")
                timer.disarm = disarm
                return timer.cancel
            except Exception as error:  # noqa: BLE001 - a host timer must not stall work
                timer.cancel()  # Even a throwing host may already have queued a fire.
                if not self._reported_fallback:
                    self._reported_fallback = True
                    self.report(error)
                timer = _Delivery(self.loop, callback, self.report)
        timer.disarm = self.loop.call_later(delay / 1000, timer.fire).cancel
        return timer.cancel


class _Delivery:
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        callback: Callable[[], None],
        report: Callable[[BaseException], None],
    ) -> None:
        self.loop = loop
        self.report = report
        self.callback: Callable[[], None] | None = callback
        self.disarm: Disarm | None = None

    def post(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self.fire)
        except RuntimeError:
            if not self.loop.is_closed():
                raise

    def fire(self) -> None:
        callback, self.callback = self.callback, None
        self.disarm = None
        if callback is not None:
            callback()

    def cancel(self) -> None:
        self.callback = None
        disarm, self.disarm = self.disarm, None
        if disarm is not None:
            try:
                disarm()
            except Exception as error:  # noqa: BLE001 - late delivery is already fenced
                self.report(error)
