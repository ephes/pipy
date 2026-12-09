"""Private Memory preparation for portable JSONL publication and replay."""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import memory
from .records import SAFE_INTEGER
from .storage import StorageWrite


@dataclass(frozen=True, repr=False)
class _Prepared:
    seq: int
    writes: tuple[StorageWrite, ...]
    base: memory._State
    candidate: memory._State


class _JsonlMemory(memory.MemoryStorage):
    def prepare(
        self,
        batch: tuple[StorageWrite, ...],
        seq: int | None = None,
        *,
        after: _Prepared | None = None,
    ) -> _Prepared:
        """Check one batch against the published state or an unpublished prefix."""
        with self._lock:
            self._open()
            if after is not None and after.base is not self._state:
                raise RuntimeError("Cannot extend a stale preparation")
            state = self._state if after is None else after.candidate
            (trees,) = memory._admit((batch,), lambda *_: None)
            if seq is None:
                seq = state.next_seq
            if type(seq) is not int:
                raise RuntimeError("Expected an integer commit sequence")
            if not state.next_seq <= seq <= SAFE_INTEGER:
                raise RuntimeError(f"Commit sequence {seq} does not strictly increase")
            resolved = memory._resolve_copies(
                trees, lambda id, at: memory._stored_at(state, id, at)
            )
            candidate = memory._prepare(replace(state, next_seq=seq), resolved)
            writes = (
                batch
                if resolved is trees
                else tuple(StorageWrite(tree) for tree in resolved)
            )
            return _Prepared(seq, writes, self._state, candidate)

    def adopt(self, prepared: _Prepared) -> None:
        with self._lock:
            self._open()
            if self._state is not prepared.base:
                raise RuntimeError("Cannot adopt a stale preparation")
            self._state = prepared.candidate
