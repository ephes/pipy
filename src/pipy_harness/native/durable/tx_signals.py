"""Signals in a transaction (``signals``, Pi 1.6 ``Tx.signal`` and ``#notify``)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, TypeVar, cast

from .records import SubmissionRecord, TaskRecord, safe_integer
from .signals import SUBMISSION_SETTLED, SignalResult, SignalToken, deliver

if TYPE_CHECKING:
    from .tx import _Handle

T = TypeVar("T")
Tree = dict[str, Any]


def settled(record: SubmissionRecord) -> bool:
    return record.to_tree()["status"] in {"done", "unanswered"}


def keep_memos(tree: Tree, candidate: TaskRecord | None) -> Tree:
    """A live replacement ``tree`` with the memos ``candidate`` staged."""
    staged = {} if candidate is None else candidate.to_tree().get("memos")
    state, memos = tree.get("state"), tree.get("memos", {})
    status = state.get("status") if type(state) is dict else None
    if not staged or status in ("terminal", "completing") or type(memos) is not dict:
        return tree
    return {**tree, "memos": {**cast(Tree, staged), **memos}}


class SignalStaging:
    """``_TxCore``'s signal deliveries, over its candidates."""

    _submissions: dict[int, SubmissionRecord]
    _now: Callable[[], float]

    if TYPE_CHECKING:

        def _reading(self, method: str) -> None: ...
        def _recheck(self) -> None: ...
        def _run(self, body: Coroutine[Any, Any, T]) -> _Handle[T]: ...
        async def _committed(self, id: int) -> TaskRecord | None: ...
        async def _current_task(self, id: int) -> TaskRecord | None: ...
        def set_task(self, record: object) -> None: ...
        def _stage_task(self, record: object) -> None: ...

    def signal(
        self, task_id: int, token: SignalToken, key: str, value: object
    ) -> _Handle[SignalResult]:
        """Deliver a signal (Pi ``tx.signal``): a read of the task, then a
        write of it when the key changes."""
        self._reading("signal")
        id = safe_integer(task_id)
        return self._run(self._signal(id, token, key, value))

    async def _signal(
        self, id: int, token: SignalToken, key: str, value: object
    ) -> SignalResult:
        await self._committed(id)
        self._recheck()
        # Read after the await: a delivery started alongside may have staged
        # the key since.
        current = await self._current_task(id)
        self._recheck()
        row = None if current is None else cast(Tree, current.to_tree())
        result, changed = deliver(row, token, key, value, self._now())
        if changed is not None:
            self.set_task(changed)
        return result

    def notify_admission(self, sid: int, notify: Tree | None) -> None:
        """Attach a draft's ``notify`` to a newly staged submission only: a
        known request keeps the one it was admitted with."""
        record = self._submissions.get(sid)
        if record is not None and notify is not None:
            self._submissions[sid] = SubmissionRecord(
                {**record.to_tree(), "notify": notify}
            )

    async def _notify(self, record: SubmissionRecord) -> None:
        """Deliver ``SUBMISSION_SETTLED`` for a submission this commit settles
        to its ``notify`` task; one the task refuses changes nothing."""
        value = cast(Tree, record.to_tree())
        notify = value.get("notify")
        if notify is None:
            return
        current = await self._current_task(notify["taskId"])
        row = None if current is None else cast(Tree, current.to_tree())
        _, changed = deliver(row, SUBMISSION_SETTLED, notify["key"], value, self._now())
        if changed is not None:
            self._stage_task(changed)
