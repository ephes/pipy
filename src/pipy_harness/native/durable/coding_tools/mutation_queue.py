"""Pi durable's file mutation queue (DE33d).

Ported from Pi durable 1.5.0 ``src/tools/file-mutation-queue.ts`` (pin
``f9a26365``), MIT Copyright (c) 2025 Mario Zechner; see
UPSTREAM-LICENSE.txt.

``write`` and ``edit`` of one file run one after the other within this
process: the key is the environment's file-system ``id`` and the file's
canonical path (for a file that does not exist yet, its canonical parent
joined with its name), so calls through a symbolic link, a symbolically
linked directory or another environment object of the same file system wait
for each other, and calls on another file system never do. It is not a lock
against ``bash`` or other processes, and nothing of it is durable: a new
process starts with an empty queue.

Native tools run on worker threads, so the queue is a thread-safe map of
the last slot of each key. A call takes its slot under the lock before it
waits, so no other call can take it in between, and calls run in the order
their keys resolve. Waiting does not observe the call's cancel event, as
Pi's ``await previous`` does not observe the abort signal: an aborted call
keeps its slot until it settles, and a call aborted while it waits enters
its turn and gives up there (the tools check the event first).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from typing import TypeVar

from ..env.results import Err, get_or_throw
from ..env.types import Cancel, ExecutionEnv

T = TypeVar("T")

_lock = threading.Lock()
# The last slot of each key: set once its call settled.
_queues: dict[str, threading.Event] = {}
_TRAILING_SEPARATOR = re.compile(r"[/\\]$")


def _canonical(env: ExecutionEnv, absolute_path: str, cancel: Cancel | None) -> str:
    """Pi ``canonical``: the canonical path, or for a missing file its
    canonical parent joined with its name (the file system splits the path,
    so a name may hold characters that separate paths elsewhere)."""

    result = env.canonical_path(absolute_path, cancel=cancel)
    if not isinstance(result, Err):
        return result.value
    if result.error.code == "not_supported":
        return absolute_path
    if result.error.code != "not_found":
        raise result.error
    parent = get_or_throw(env.join_path([absolute_path, ".."], cancel=cancel))
    if parent == absolute_path or not absolute_path.startswith(parent):
        return absolute_path
    skip = 0 if _TRAILING_SEPARATOR.search(parent) else 1
    name = absolute_path[len(parent) + skip :]
    return get_or_throw(
        env.join_path([_canonical(env, parent, cancel), name], cancel=cancel)
    )


def mutation_key(env: ExecutionEnv, path: str, cancel: Cancel | None = None) -> str:
    """Pi ``mutationKey``: the file-system id and the canonical path."""

    absolute_path = get_or_throw(env.absolute_path(path, cancel=cancel))
    return f"{env.id}\0{_canonical(env, absolute_path, cancel)}"


def with_file_mutation_queue(
    env: ExecutionEnv,
    path: str,
    fn: Callable[[], T],
    *,
    cancel: Cancel | None = None,
) -> T:
    """Pi ``withFileMutationQueue``: run ``fn`` once every earlier mutation
    of the same file in this process has settled. A key that cannot be
    resolved raises its :class:`FileError` before any slot is taken."""

    key = mutation_key(env, path, cancel)
    done = threading.Event()
    with _lock:
        previous = _queues.get(key)
        _queues[key] = done
    try:
        if previous is not None:
            previous.wait()
        return fn()
    finally:
        with _lock:
            done.set()
            if _queues.get(key) is done:
                del _queues[key]


def pending_keys() -> tuple[str, ...]:
    """The keys with a slot taken in this process (for tests and inspection)."""

    with _lock:
        return tuple(_queues)


__all__ = ["mutation_key", "pending_keys", "with_file_mutation_queue"]
