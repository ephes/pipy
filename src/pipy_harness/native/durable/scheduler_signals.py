"""The scheduler's and a phase's side of signals (``signals``, Pi 1.6)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, cast

from .signals import SignalResult, SignalState, SignalToken, read_signal

if TYPE_CHECKING:
    from .scheduler import TaskScheduler, _Invocation
    from .session_core import AsyncTx, Session

Tree = dict[str, Any]


class SignalReading:
    """``TaskRuntime.read_signal``."""

    _scheduler: TaskScheduler
    _invocation: _Invocation

    async def read_signal(self, token: SignalToken, key: str) -> SignalState | None:
        """A signal key's committed state in this task (Pi ``readSignal``):
        its value, ``expired``, or ``None`` while nothing came."""

        def read(_tx: AsyncTx, current: Tree) -> Tree:
            return cast(Tree, current.get("memos", {}))

        memos = await self._scheduler._gated(self._invocation, read)
        return read_signal(memos, token, key)


class SignalDelivery:
    """``TaskScheduler.signal`` and ``asignal`` (Pi ``Harness.signal``)."""

    _session: Session

    def resume(self) -> None:
        raise NotImplementedError

    async def asignal(
        self, task_id: int, token: SignalToken, key: str, value: object
    ) -> SignalResult:
        """Deliver a signal to a task in a commit of its own and resume
        scheduling. Checks nothing about the caller."""
        self.resume()

        async def change(tx: AsyncTx) -> SignalResult:
            return await tx.signal(task_id, token, key, value)

        return await self._session.acommit(change)

    def signal(
        self, task_id: int, token: SignalToken, key: str, value: object
    ) -> SignalResult:
        """:meth:`asignal` for a caller without an event loop."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self.resume()
            return self._session.commit(
                lambda tx: tx.signal(task_id, token, key, value)
            )
        raise RuntimeError("Use asignal instead of signal on an event-loop thread")
