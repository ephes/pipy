"""What a generation streamed so far: its partial, stored while the answer
is still arriving.

The provider thread reports deltas; :class:`PartialThrottle` commits them to
:data:`PARTIAL_DOC` at most every interval. A host that stops meanwhile, an
abort or a cut-off leaves the partial behind, and the generation stores its
:func:`streamed_content` as an attempt's answer.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from pipy_harness.native.agent.content import TextContent, ThinkingContent

from .checkpoint_codec import CanonicalCheckpoint
from .codec import OwnedJson
from .documents import Doc, define_doc
from .generation_context import _fail
from .scheduler import TaskRuntime, TaskTx
from .session_core import DEFERRED

Tree = dict[str, Any]

PARTIAL_DOC: Doc[Tree] = define_doc(
    "pi.generation.partial",
    1,
    "task",
    lambda: {"blocks": []},
    checkpoint_when=lambda _value, _ops, _info: False,
    # Streamed progress: held in memory and stored later (DE26, bridge U20).
    deferrable=True,
)


def partial_blocks(blocks: list[Tree]) -> list[tuple[str, str]]:
    """A stored or held partial's content blocks: adjacent ones of a kind joined."""
    runs: list[tuple[str, list[str]]] = []
    for block in blocks:
        kind, text = block["kind"], block["text"]
        if runs and runs[-1][0] == kind:
            runs[-1][1].append(text)
        else:
            runs.append((kind, [text]))
    # Each run is joined once, so a long run converts in linear time.
    return [(kind, "".join(texts)) for kind, texts in runs]


def streamed_content(
    blocks: list[Tree],
) -> tuple[TextContent | ThinkingContent, ...]:
    """A stored partial's blocks as message content."""
    return tuple(
        TextContent(text) if kind == "text" else ThinkingContent(text)
        for kind, text in partial_blocks(blocks)
    )


# A partial block's size past which new text starts another block.
PARTIAL_BLOCK_CHARS = 4096
# Pi ``settings.progress.partialIntervalMs``.
DEFAULT_PARTIAL_INTERVAL_MS = 100.0


class PartialThrottle:
    """Pi 1.5 ``streamResponse``: deferred partial commits, throttled.

    The provider thread appends what text and thinking grew by. At most every
    ``interval`` ms, with one commit in flight, the phase loop commits the
    appends since the last commit into ``PARTIAL_DOC``, deferred
    (``DEFERRED``), so their cost follows the new text. ``stop()`` ends the
    throttle and awaits the commit in flight, so no stale partial lands after
    the outcome; appends not committed by then are dropped, as in Pi. A
    failed commit stops the throttle without failing the attempt.
    """

    def __init__(
        self,
        runtime: TaskRuntime,
        frame: CanonicalCheckpoint,
        interval_ms: float,
    ) -> None:
        self._loop = asyncio.get_running_loop()
        self._runtime = runtime
        self._frame = OwnedJson(frame.to_tree())
        self._interval = interval_ms / 1000
        self._lock = threading.Lock()
        self._pending: list[list[str]] = []
        self._timer: asyncio.TimerHandle | None = None
        self._inflight: asyncio.Task[None] | None = None
        self._stopped = False
        self.error: BaseException | None = None

    def observe(self, kind: str, delta: str) -> None:
        """Provider thread: record a delta and wake the throttle; never waits."""
        with self._lock:
            if self._stopped:
                return
            if self._pending and self._pending[-1][0] == kind:
                self._pending[-1][1] += delta
            else:
                self._pending.append([kind, delta])
        try:
            self._loop.call_soon_threadsafe(self._arm)
        except RuntimeError:
            pass  # the phase loop is gone; its close stores what is held

    def _arm(self) -> None:
        if self._stopped or self._timer is not None or self._inflight is not None:
            return
        self._timer = self._loop.call_later(self._interval, self._flush)

    def _flush(self) -> None:
        self._timer = None
        with self._lock:
            taken, self._pending = self._pending, []
        if not taken or self._stopped:
            return
        task = self._loop.create_task(self._commit(taken))
        self._inflight = task
        task.add_done_callback(self._done)

    async def _commit(self, taken: list[list[str]]) -> None:
        frame = self._frame

        async def append(tx: TaskTx, current: Tree) -> None:
            if OwnedJson(current["state"]["checkpoint"]) != frame:
                _fail()
            blocks = (await tx.doc(PARTIAL_DOC))["blocks"]
            for kind, delta in taken:
                # Appending re-reads the last block's text: cap it, so a
                # commit's cost follows the new text (U58). Conversion joins
                # adjacent blocks of one kind.
                last = blocks[-1] if blocks else None
                if (
                    last is not None
                    and last["kind"] == kind
                    and len(last["text"]) < PARTIAL_BLOCK_CHARS
                ):
                    last["text"] += delta
                else:
                    blocks.append({"kind": kind, "text": delta})

        try:
            await self._runtime.commit(append, persistence=DEFERRED)
        except BaseException:
            with self._lock:
                self._pending[:0] = taken
            raise

    def _done(self, task: asyncio.Task[None]) -> None:
        self._inflight = None
        if not task.cancelled() and task.exception() is not None:
            self.error = self.error or task.exception()
            self._stopped = True
            return
        with self._lock:
            more = bool(self._pending)
        if more:
            self._arm()

    async def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._pending = []
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        inflight = self._inflight
        if inflight is not None:
            await asyncio.wait([inflight])
