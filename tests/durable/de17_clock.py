"""Manual host timers for DE17 programs. Changing the clock never dispatches work."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Timer:
    at: int
    callback: Callable[[], None]
    armed: bool = True

    def disarm(self) -> None:
        self.armed = False

    def late_fire(self) -> None:
        """Deliver a callback already queued by the host, even after disarm."""
        self.armed = False
        self.callback()


class Clock:
    def __init__(self, now: int) -> None:
        self.now = now
        self.timers: list[Timer] = []

    def advance_to(self, now: int) -> None:
        self.now = now

    def arm(self, delay: int, callback: Callable[[], None]) -> Timer:
        if delay < 0:
            raise ValueError("negative timer delay")
        timer = Timer(self.now + delay, callback)
        self.timers.append(timer)
        return timer

    def fire_due(self) -> None:
        for timer in tuple(self.timers):
            if timer.armed and timer.at <= self.now:
                timer.late_fire()
