"""The launch seam of a local command: the DE16i guard on ``env.exec`` (DE33e).

A durable ``bash`` or ``powershell`` call on a SQLite store holds a launch
guard (``BashLaunchGuard``, the store owner's ``BashInvocation``): it
records the launch in the owner's lock file and gives the shell a copy of
the store's guard descriptor, so a host that dies while the command runs
leaves a store that refuses to reopen, naming the call, until the command
is gone (DE16i). The tool runs ``env.exec`` inside
:func:`guarded_launches`; the local environment starts its process through
:func:`launch`, which launches through the guard of the calling thread, if
any. ``exec`` of the local environment runs on the caller's thread
(DE32b decision 1), so the guard reaches exactly the call's commands.

The seam adds no environment method: an environment that does not start
local processes (a remote one) never calls :func:`launch`, and its commands
do not die with the host anyway.
"""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Protocol, cast

Popen = Callable[[tuple[int, ...]], subprocess.Popen[bytes]]


class LaunchGuard(Protocol):
    """What a launch needs of the guard (``BashLaunchGuard.spawn``)."""

    def spawn(self, invocation: str, launch: Popen) -> subprocess.Popen[bytes]: ...


_current = threading.local()


@contextmanager
def guarded_launches(guard: LaunchGuard | None, invocation: str) -> Iterator[None]:
    """Launch the calling thread's commands through ``guard`` for
    ``invocation`` (none for ``None``) until the block ends."""

    previous = getattr(_current, "value", None)
    _current.value = None if guard is None else (guard, invocation)
    try:
        yield
    finally:
        _current.value = previous


def launch(popen: Popen) -> subprocess.Popen[bytes]:
    """Start a process with ``popen(pass_fds)``: through the calling
    thread's guard, which passes its descriptor, else with none. A failed
    start raises as ``popen`` does."""

    current = getattr(_current, "value", None)
    if current is None:
        return popen(())
    guard, invocation = cast("tuple[LaunchGuard, str]", current)
    return guard.spawn(invocation, popen)


__all__ = ["LaunchGuard", "Popen", "guarded_launches", "launch"]
