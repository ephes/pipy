"""DE40b/b2. JSONL publication, reclamation, recovery and the owning factory.

Pi ``jsonl-storage.test.ts``'s publication and recovery cases ported with an
instrumented file system that injects a failure before, after or short at the
n-th append, flush, truncate, write, rename or remove, plus native rules
(decisions 5, 7, 15 and 16 of docs/specs/2026-12-08-durable-de40-slices.md).

"""

from __future__ import annotations

import inspect
import json
import os
import re
import stat
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.durable import jsonl, memory, ownership
from pipy_harness.native.durable.env.results import Err, FileError
from pipy_harness.native.durable.jsonl import (
    JsonlStorage,
    JsonlStoragePoisonedError,
    open_jsonl_storage,
)
from pipy_harness.native.durable.jsonl_format import JsonlCorruptionError
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.ownership import (
    StorageExistsError,
    StorageNotFoundError,
    StorageOwnershipError,
    UnsupportedStoragePath,
)
from pipy_harness.native.durable.sqlite_schema import StorageCorruption
from pipy_harness.native.durable.storage import (
    DocumentAddress,
    DocumentQuery,
    StorageClosedError,
    StorageRequestError,
    StorageWrite,
    commit_writes,
)

ROOT = 1
OPS = ("append", "flush", "flushdir", "truncate", "write", "rename", "remove")


class Instrumented:
    """Wraps the factory's file system: records operations, injects one failure."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.operations: list[str] = []
        self.failure: tuple[str, int, str] | None = None
        self.calls = dict.fromkeys(OPS, 0)
        self.pause: tuple[str, threading.Event, threading.Event] | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def fail(self, operation: str, call: int, mode: str) -> None:
        self.failure = (operation, call, mode)
        self.clear(keep_failure=True)

    def clear(self, *, keep_failure: bool = False) -> None:
        if not keep_failure:
            self.failure = None
        self.calls = dict.fromkeys(OPS, 0)
        self.operations.clear()

    def _run(self, op: str, label: str, run: Callable[[Any], Any], data: Any = None):
        self.calls[op] += 1
        self.operations.append(f"{op}:{label}")
        if self.pause is not None and self.pause[0] == f"{op}:{label}":
            _, reached, go = self.pause
            reached.set()
            assert go.wait(10)
        failure = self.failure
        if failure is None or failure[0] != op or failure[1] != self.calls[op]:
            return run(data)
        mode = failure[2]
        injected = Err(FileError("unknown", f"injected {op} failure", label))
        if mode == "before":
            return injected
        if mode == "short":
            done = run(data[: max(1, len(data) // 2)])
        else:
            done = run(data)
        return done if isinstance(done, Err) else injected

    def join_path(self, parts: list[str], **kwargs: Any) -> Any:
        return self.inner.join_path(parts, **kwargs)

    def read_binary_file(self, path: str, **kwargs: Any) -> Any:
        return self.inner.read_binary_file(path, **kwargs)

    def append_file(self, path: str, content: bytes, **kwargs: Any) -> Any:
        return self._run(
            "append",
            os.path.basename(path),
            lambda data: self.inner.append_file(path, data, **kwargs),
            content,
        )

    def write_file(self, path: str, content: bytes, **kwargs: Any) -> Any:
        return self._run(
            "write",
            os.path.basename(path),
            lambda data: self.inner.write_file(path, data, **kwargs),
            content,
        )

    def flush_file(self, path: str, **kwargs: Any) -> Any:
        return self._run(
            "flush",
            os.path.basename(path),
            lambda _: self.inner.flush_file(path, **kwargs),
        )

    def flush_dir(self, path: str, **kwargs: Any) -> Any:
        return self._run(
            "flushdir",
            os.path.basename(path),
            lambda _: self.inner.flush_dir(path, **kwargs),
        )

    def truncate_file(self, path: str, size: int, **kwargs: Any) -> Any:
        return self._run(
            "truncate",
            os.path.basename(path),
            lambda _: self.inner.truncate_file(path, size, **kwargs),
        )

    def rename_file(self, source: str, destination: str, **kwargs: Any) -> Any:
        return self._run(
            "rename",
            f"{os.path.basename(source)}->{os.path.basename(destination)}",
            lambda _: self.inner.rename_file(source, destination, **kwargs),
        )

    def remove(self, path: str, **kwargs: Any) -> Any:
        return self._run(
            "remove",
            os.path.basename(path),
            lambda _: self.inner.remove(path, **kwargs),
        )


@pytest.fixture
def stores() -> Iterator[Callable[..., JsonlStorage]]:
    opened: list[JsonlStorage] = []

    def open_store(
        path: Path,
        mode: str = "open",
        *,
        fsync: bool = False,
        files: Instrumented | None = None,
    ) -> JsonlStorage:
        def wrap(inner: Any) -> Any:
            assert files is not None
            files.inner = inner
            return files

        storage = open_jsonl_storage(
            str(path),
            mode=mode,
            fsync=fsync,
            _files=None if files is None else wrap,
        )
        opened.append(storage)
        return storage

    yield open_store
    for storage in opened:
        storage.close()


def w(tree: dict[str, Any]) -> StorageWrite:
    return StorageWrite(tree)


def commit(storage: Any, *trees: dict[str, Any]) -> int:
    return commit_writes(storage, tuple(w(t) for t in trees))


def root() -> dict[str, Any]:
    return {"type": "conversation", "value": {"id": ROOT}}


def task(id: int, phase: str = "ready", *, terminal: bool = False) -> dict[str, Any]:
    state: dict[str, Any] = (
        {"status": "terminal", "outcome": {"status": "completed", "result": None}}
        if terminal
        else {"status": "pending", "checkpoint": {"phase": phase}}
    )
    return {
        "type": "task",
        "value": {
            "id": id,
            "conversationId": ROOT,
            "kind": "test.task",
            "version": 1,
            "input": None,
            "state": state,
            "background": False,
            "abortRequested": False,
        },
    }


def create(id: int, value: Any, kind: str = "test.document", version: Any = 1):
    return {
        "type": "document.create",
        "record": {"id": id, "kind": kind, "scope": {"kind": "session"}},
        "content": {"kind": "base", "version": version, "value": value},
    }


def delta(id: int, ops: list[Any], version: Any = 1) -> dict[str, Any]:
    return {
        "type": "document.change",
        "id": id,
        "content": {"kind": "delta", "version": version, "ops": ops},
    }


def entry(id: int, kind: str = "note", **extra: Any) -> dict[str, Any]:
    return {
        "type": "entry",
        "value": {"id": id, "conversationId": ROOT, "kind": kind, **extra},
    }


def value(storage: Any, id: int) -> Any:
    document = storage.document(id)
    return None if document is None else document.to_tree()["value"]


def lines(path: Path) -> list[bytes]:
    return path.read_bytes().splitlines()


def snapshot(directory: Path, *, lock: bool = True) -> dict[str, bytes]:
    # The lock file holds only the owner's diagnostic, rewritten at each lock.
    return {
        p.name: p.read_bytes()
        for p in sorted(directory.iterdir())
        if lock or p.name != "lock"
    }


def new_store(stores: Any, tmp_path: Path, **kwargs: Any) -> tuple[Path, Any]:
    directory = tmp_path / "store"
    storage = stores(directory, "create", **kwargs)
    commit(storage, root())
    return directory, storage


# Pi "Pico JsonlStorage publication and recovery" -------------------------------


def test_opens_through_the_factory(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    assert storage.conversation(ROOT).to_tree() == {"id": ROOT}
    assert sorted(os.listdir(directory)) == ["lock", "main.jsonl"]
    storage.close()
    assert stores(directory).conversation(ROOT).to_tree() == {"id": ROOT}


def test_live_task_replacements_ordered_by_ordinal(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, task(id, "first"), task(id, "second"))
    assert len(lines(directory / f"task-{id}.jsonl")) == 2
    storage.close()
    assert stores(directory).task(id).to_tree() == task(id, "second")["value"]


def test_complete_plus_torn_unconfirmed_multi_record_append_removed(stores, tmp_path):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    id = storage.mint_id()
    files.fail("append", 1, "short")
    with pytest.raises(JsonlStoragePoisonedError, match="poisoned"):
        commit(storage, task(id, "first"), task(id, "second-" + "x" * 512))
    partial = (directory / f"task-{id}.jsonl").read_bytes()
    assert partial[-1:] != b"\n" and partial.count(b"\n") == 1
    storage.close()
    reopened = stores(directory)
    assert reopened.task(id) is None
    assert (directory / f"task-{id}.jsonl").stat().st_size == 0


def test_poison_reaches_a_reader_waiting_on_the_append(stores, tmp_path):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    reached, go = threading.Event(), threading.Event()
    files.pause = ("append:main.jsonl", reached, go)
    files.fail("append", 2, "before")
    errors: list[BaseException] = []

    def committing() -> None:
        try:
            storage.commit(
                (
                    (w({"type": "conversation", "value": {"id": 100}}),),
                    (w(create(101, {})),),
                ),
                lambda *_: None,
            )
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    def reading() -> None:
        try:
            storage.conversation(100)
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    writer = threading.Thread(target=committing)
    writer.start()
    assert reached.wait(10)
    reader = threading.Thread(target=reading)
    reader.start()
    reader.join(0.2)
    assert reader.is_alive()  # reads wait on the append
    go.set()
    writer.join(10)
    reader.join(10)
    assert len(errors) == 2
    assert all(type(e) is JsonlStoragePoisonedError for e in errors)
    assert all(isinstance(e.__cause__, RuntimeError) for e in errors)
    storage.close()
    assert stores(directory).conversation(100) is None


def test_preparation_refusal_leaves_the_store_usable(stores, tmp_path):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    files.clear()
    before = snapshot(directory)
    # The root's ID cannot become an entry: Durable's checks refuse the batch.
    result = storage.commit(((w(entry(ROOT)),),), lambda *_: None)
    assert result.stored == 0 and isinstance(result.refused, RuntimeError)
    assert files.operations == []
    assert snapshot(directory) == before
    id = storage.mint_id()
    assert storage.entry(id) is None
    assert commit(storage, entry(id, "good")) == 2


def test_join_failure_before_the_first_append_does_not_poison(stores, tmp_path):
    # Pi poisons here because its memory already applied the batch; native
    # adopts only after the markers' write (decision 5), so nothing changed.
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    before = snapshot(directory)
    inner_join = files.join_path
    files.join_path = lambda parts, **_: Err(FileError("unknown", "injected join"))  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="path join failed"):
        commit(storage, create(storage.mint_id(), {}))
    files.join_path = inner_join  # type: ignore[method-assign]
    assert snapshot(directory) == before
    assert commit(storage, entry(storage.mint_id())) == 2


APPEND_FAILURES = [
    (1, "before"),
    (1, "after"),
    (1, "short"),
    (2, "before"),
    (2, "after"),
    (2, "short"),
    (3, "before"),
    (3, "short"),
    (3, "after"),
]


@pytest.mark.parametrize(("call", "mode"), APPEND_FAILURES)
def test_append_failure_poisons_and_recovers_confirmed_state(
    stores, tmp_path, call, mode
):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    first, second = storage.mint_id(), storage.mint_id()
    files.fail("append", call, mode)
    with pytest.raises(JsonlStoragePoisonedError, match="poisoned"):
        commit(
            storage,
            create(first, {"text": "α"}, "first"),
            create(second, {"text": "β"}, "second"),
        )
    with pytest.raises(JsonlStoragePoisonedError):
        storage.document(first)
    with pytest.raises(JsonlStoragePoisonedError):
        commit(storage, entry(50))
    storage.close()
    reopened = stores(directory)
    survived = call == 3 and mode == "after"
    assert value(reopened, first) == ({"text": "α"} if survived else None)
    assert value(reopened, second) == ({"text": "β"} if survived else None)


@pytest.mark.parametrize(
    ("call", "mode"), [(1, "before"), (1, "after"), (2, "before"), (2, "after")]
)
def test_flush_failure_poisons_and_never_writes_a_marker(stores, tmp_path, call, mode):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=True)
    main = (directory / "main.jsonl").read_bytes()
    first, second = storage.mint_id(), storage.mint_id()
    files.fail("flush", call, mode)
    with pytest.raises(JsonlStoragePoisonedError, match="poisoned"):
        commit(
            storage,
            create(first, {}, "flush.first"),
            create(second, {}, "flush.second"),
        )
    assert (directory / "main.jsonl").read_bytes() == main
    storage.close()
    reopened = stores(directory)
    assert reopened.document(first) is None and reopened.document(second) is None


@pytest.mark.parametrize("fsync", [False, True])
def test_publication_flush_order(stores, tmp_path, fsync):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=fsync)
    first, second = storage.mint_id(), storage.mint_id()
    files.clear()
    commit(storage, create(second, {}, "second"), create(first, {}, "first"))
    assert files.operations == [
        f"append:doc-{second}.jsonl",
        f"append:doc-{first}.jsonl",
        *([f"flush:doc-{second}.jsonl", f"flush:doc-{first}.jsonl"] if fsync else []),
        # Both sidecars are new: their names too, before the marker.
        *([f"flushdir:{directory.name}"] if fsync else []),
        "append:main.jsonl",
    ]
    files.clear()
    commit(storage, entry(storage.mint_id(), "main-only"))
    assert files.operations == ["append:main.jsonl"]
    files.clear()
    commit(storage, delta(first, []))
    assert files.operations == [
        f"append:doc-{first}.jsonl",
        *([f"flush:doc-{first}.jsonl"] if fsync else []),
        "append:main.jsonl",
    ]


def test_torn_utf8_tails_truncated_at_exact_offsets_and_seq_reused(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"text": "kept"}))
    storage.close()
    sidecar, main = directory / f"doc-{id}.jsonl", directory / "main.jsonl"
    sizes = sidecar.stat().st_size, main.stat().st_size
    torn = '{"text":"€'.encode()[:-1]
    for path in (sidecar, main):
        with path.open("ab") as file:
            file.write(torn)
    files = Instrumented(None)
    reopened = stores(directory, files=files)
    assert (sidecar.stat().st_size, main.stat().st_size) == sizes
    assert sorted(files.operations) == ["truncate:doc-2.jsonl", "truncate:main.jsonl"]
    assert commit(reopened, delta(id, [])) == 3


def test_confirmed_record_missing_fails_open(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {}))
    storage.close()
    (directory / f"doc-{id}.jsonl").write_bytes(b"")
    with pytest.raises(JsonlCorruptionError, match="Missing confirmed sidecar record"):
        stores(directory)
    # The refused open released its lock: the next open gets as far again.
    (directory / f"doc-{id}.jsonl").unlink()
    with pytest.raises(JsonlCorruptionError):
        stores(directory)


def test_confirmed_record_after_an_unconfirmed_one_fails_open(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"count": 0}))
    commit(storage, delta(id, [["s", ["count"], 1]]))
    storage.close()
    path = directory / f"doc-{id}.jsonl"
    first, second = lines(path)
    unconfirmed = (
        b'{"format":1,"type":"record","seq":2,"ordinal":999,"payload":{"type":'
        b'"document","id":%d,"content":{"kind":"delta","version":1,"ops":[]}}}' % id
    )
    path.write_bytes(first + b"\n" + unconfirmed + b"\n" + second + b"\n")
    with pytest.raises(
        JsonlCorruptionError, match="Confirmed record follows an unconfirmed tail"
    ):
        stores(directory)


def test_non_increasing_sequences_fail_open(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    storage.close()
    main = directory / "main.jsonl"
    main.write_bytes(main.read_bytes() * 2)
    with pytest.raises(
        JsonlCorruptionError, match="Commit sequence does not strictly increase"
    ):
        stores(directory)


def test_invalid_confirmed_document_content_fails_open(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {}))
    storage.close()
    path = directory / f"doc-{id}.jsonl"
    path.write_bytes(path.read_bytes().replace(b',"value":{}', b""))
    with pytest.raises(JsonlCorruptionError, match="Invalid document content"):
        stores(directory)


def test_malformed_complete_lines_fail_open(stores, tmp_path):
    main_dir = tmp_path / "main"
    stores(main_dir, "create").close()
    with (main_dir / "main.jsonl").open("ab") as file:
        file.write(b"{bad}\n")
    with pytest.raises(JsonlCorruptionError, match="Malformed complete main.jsonl"):
        stores(main_dir)
    side_dir = tmp_path / "side"
    stores(side_dir, "create").close()
    (side_dir / "doc-99.jsonl").write_bytes(b"{bad}\n")
    with pytest.raises(JsonlCorruptionError, match="Malformed complete doc-99.jsonl"):
        stores(side_dir)


# Pi "JsonlStorage batches" ------------------------------------------------------


def test_batch_markers_in_one_write_and_a_shorter_prefix_from_a_torn_one(
    stores, tmp_path
):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    doc = storage.mint_id()
    commit(storage, create(doc, {"n": 0}))
    main = directory / "main.jsonl"
    before = len(main.read_bytes())
    entries = [storage.mint_id() for _ in range(3)]
    batches = tuple(
        (w(entry(id)), w(delta(doc, [["s", ["n"], index + 1]])))
        for index, id in enumerate(entries)
    )
    receipts: list[tuple[int, int]] = []
    files.clear()
    result = storage.commit(batches, lambda index, seq: receipts.append((index, seq)))
    assert (result.stored, result.refused) == (3, None)
    assert receipts == [(0, 3), (1, 4), (2, 5)]
    assert files.operations == [f"append:doc-{doc}.jsonl", "append:main.jsonl"]
    data = main.read_bytes()
    markers = data[before:].splitlines()
    assert len(markers) == 3
    storage.close()

    main.write_bytes(data[: len(data) - len(markers[2]) // 2])
    reopened = stores(directory)
    assert reopened.entry(entries[0]) is not None
    assert reopened.entry(entries[1]) is not None
    assert reopened.entry(entries[2]) is None
    assert value(reopened, doc) == {"n": 2}
    assert commit(reopened, delta(doc, [["s", ["n"], 9]])) == 5
    reopened.close()
    assert value(stores(directory), doc) == {"n": 9}


def test_a_refused_later_batch_stores_the_earlier_ones(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    receipts: list[tuple[int, int]] = []
    result = storage.commit(
        ((w(entry(id)),), (w(entry(id)),), (w(entry(storage.mint_id())),)),
        lambda index, seq: receipts.append((index, seq)),
    )
    assert result.stored == 1 and isinstance(result.refused, RuntimeError)
    assert receipts == [(0, 2)]
    storage.close()
    reopened = stores(directory)
    assert reopened.entry(id) is not None
    assert commit(reopened, entry(reopened.mint_id())) == 3


# Native rules -------------------------------------------------------------------


def test_interrupt_after_the_markers_poisons_and_reopen_holds_the_batch(
    stores, tmp_path
):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()

    def interrupt() -> None:
        raise KeyboardInterrupt

    storage._after_markers = interrupt  # type: ignore[method-assign]
    receipts: list[int] = []
    with pytest.raises(KeyboardInterrupt):
        storage.commit(
            ((w(create(id, {"kept": True})),),), lambda _i, s: receipts.append(s)
        )
    assert receipts == []
    with pytest.raises(JsonlStoragePoisonedError) as caught:
        storage.document(id)
    assert type(caught.value.__cause__) is KeyboardInterrupt
    assert isinstance(caught.value, StorageClosedError)
    with pytest.raises(JsonlStoragePoisonedError):
        commit(storage, entry(77))
    with pytest.raises(JsonlStoragePoisonedError):
        storage.mint_id()
    storage.close()
    storage.close()
    reopened = stores(directory)
    assert value(reopened, id) == {"kept": True}
    assert commit(reopened, entry(reopened.mint_id())) == 3


def test_reader_never_sees_a_batch_before_its_marker_is_written(stores, tmp_path):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    id = storage.mint_id()
    reached, go = threading.Event(), threading.Event()
    files.pause = ("append:main.jsonl", reached, go)
    writer = threading.Thread(target=lambda: commit(storage, create(id, {"v": 1})))
    writer.start()
    assert reached.wait(10)
    seen: list[Any] = []
    on_disk: list[bytes] = []

    def reading() -> None:
        seen.append(value(storage, id))
        on_disk.append((directory / "main.jsonl").read_bytes())

    reader = threading.Thread(target=reading)
    reader.start()
    reader.join(0.2)
    assert reader.is_alive() and seen == []
    go.set()
    writer.join(10)
    reader.join(10)
    assert seen == [{"v": 1}]
    assert on_disk[0].count(b"\n") == 2


def test_corruption_messages_quote_no_stored_value(stores, tmp_path):
    sentinel = "SENTINEL-7f3a"
    cases: list[Callable[[Path], None]] = [
        # Invalid state: a stored record ID written as a float.
        lambda d: _append(
            d / "main.jsonl",
            b'{"format":1,"type":"commit","seq":9,"writes":[{"type":"entry","value":'
            b'{"id":7.5,"conversationId":1,"kind":"%s"}}]}\n' % sentinel.encode(),
        ),
        # A malformed line holding the sentinel.
        lambda d: _append(d / "main.jsonl", b'{"%s": \n' % sentinel.encode()),
        # Invalid sidecar content.
        lambda d: (d / "doc-2.jsonl").write_bytes(
            b'{"format":1,"type":"record","seq":2,"ordinal":0,"payload":{"type":'
            b'"document","id":2,"content":{"kind":"%s","version":1}}}\n'
            % sentinel.encode()
        ),
        # A marker whose entry kind duplicates an ID (state refused).
        lambda d: _append(
            d / "main.jsonl",
            b'{"format":1,"type":"commit","seq":9,"writes":[{"type":"entry","value":'
            b'{"id":1,"conversationId":1,"kind":"%s"}}]}\n' % sentinel.encode(),
        ),
    ]
    for index, damage in enumerate(cases):
        directory = tmp_path / f"store-{index}"
        stores(directory, "create").close()
        storage = stores(directory)
        commit(storage, root())
        storage.close()
        damage(directory)
        with pytest.raises(StorageCorruption) as caught:
            stores(directory)
        error: BaseException | None = caught.value
        assert isinstance(caught.value, JsonlCorruptionError)
        while error is not None:
            assert sentinel not in str(error)
            error = error.__cause__


def _append(path: Path, data: bytes) -> None:
    with path.open("ab") as file:
        file.write(data)


def test_open_refuses_sidecars_without_main_and_changes_nothing(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"x": 1}))
    commit(storage, delta(id, []))
    storage.close()
    (directory / "main.jsonl").unlink()
    with (directory / f"doc-{id}.jsonl").open("ab") as file:
        file.write(b'{"torn')
    before = snapshot(directory)
    with pytest.raises(StorageNotFoundError):
        stores(directory)
    assert snapshot(directory) == before


def test_values_round_trip_exactly_across_reopen(stores, tmp_path):
    corpus = {
        "ascii": '"\\/',
        "unicode": "Grüße 水 🌱  ",
        "controls": "".join(map(chr, range(32))),
        "surrogates": ["\ud800", "\udfff", "\ud83c\udf31", "🌱"],
        "numbers": [0, -(2**53 - 1), 2**53 - 1, 5e-324, 1e-7, 1e-6, -0.000012],
        "native": [1.0, -0.0, 1e20, 1e21, 2**60, 4503599627370495.5],
        "order": {"z": 0, "2": {}, "1": []},
        "empty": [{}, [[]], True, False, None],
    }
    directory, storage = new_store(stores, tmp_path)
    doc, note = storage.mint_id(), storage.mint_id()
    commit(storage, create(doc, corpus), entry(note, data=corpus))
    storage.close()
    reopened = stores(directory)
    stored = reopened.document(doc).to_tree()["value"]
    data = reopened.entry(note).entry.to_tree()["data"]
    for got in (stored, data):
        assert _typed(got) == _typed(corpus)
        assert list(got["order"]) == ["z", "2", "1"]
        assert len(got["surrogates"][2]) == 2 and len(got["surrogates"][3]) == 1


def _typed(tree: Any) -> Any:
    if isinstance(tree, dict):
        return [(k, _typed(v)) for k, v in tree.items()]
    if isinstance(tree, list):
        return [_typed(v) for v in tree]
    if isinstance(tree, float):
        return ("float", repr(tree))
    return (type(tree).__name__, tree)


def test_pi_shortest_spelling_of_a_large_integer_reads_exactly(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    storage.close()
    _append(
        directory / "main.jsonl",
        b'{"format":1,"type":"commit","seq":2,"writes":[{"type":"entry","value":'
        b'{"id":3,"conversationId":1,"kind":"k","data":1000000000000000100}},'
        b'{"type":"document.create","record":{"id":4,"kind":"d","scope":'
        b'{"kind":"session"}},"ordinal":0}]}\n',
    )
    (directory / "doc-4.jsonl").write_bytes(
        b'{"format":1,"type":"record","seq":2,"ordinal":0,"payload":{"type":'
        b'"document","id":4,"content":{"kind":"base","version":1,"value":'
        b'{"n":1000000000000000100}}}}\n'
    )
    reopened = stores(directory)
    assert reopened.entry(3).entry.to_tree()["data"] == 1000000000000000128
    assert value(reopened, 4) == {"n": 1000000000000000128}


def test_document_versions_beyond_pi_reopen(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    ids = [storage.mint_id() for _ in range(3)]
    for id, version in zip(ids, (0, 0.5, 2**53 - 1), strict=True):
        commit(storage, create(id, {"v": version}, f"v{id}", version=version))
        commit(storage, delta(id, [["s", ["w"], 1]], version=version))
    expected = {id: storage.document(id).to_tree() for id in ids}
    storage.close()
    reopened = stores(directory)
    for id in ids:
        assert _typed(reopened.document(id).to_tree()) == _typed(expected[id])


@pytest.mark.parametrize("one_call", [False, True])
def test_task_live_terminal_live_reopens_equal_to_memory(stores, tmp_path, one_call):
    directory, storage = new_store(stores, tmp_path)
    memory = MemoryStorage()
    commit(memory, root())
    id = storage.mint_id()
    assert memory.mint_id() == id
    history = [task(id, "a"), task(id, terminal=True), task(id, "b")]
    for target in (storage, memory):
        if one_call:
            result = target.commit(tuple((w(t),) for t in history), lambda *_: None)
            assert result.stored == 3
        else:
            for tree in history:
                commit(target, tree)
    storage.close()
    reopened = stores(directory)
    assert reopened.task(id).to_tree() == memory.task(id).to_tree()
    assert commit(reopened, entry(reopened.mint_id())) == commit(
        memory, entry(memory.mint_id())
    )


# The factory (decision 7; DE40c covers the whole ownership matrix) -------------


def test_factory_modes_lock_and_private_files(stores, tmp_path):
    directory = tmp_path / "a" / "store"
    with pytest.raises(StorageNotFoundError):
        stores(directory)
    assert not (tmp_path / "a").exists()
    previous = os.umask(0)
    try:
        storage = stores(directory, "create")
    finally:
        os.umask(previous)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    for name in ("lock", "main.jsonl"):
        assert stat.S_IMODE((directory / name).stat().st_mode) == 0o600
    with pytest.raises(StorageOwnershipError):
        stores(directory)
    commit(storage, root())
    previous = os.umask(0o777)
    try:
        commit(storage, create(storage.mint_id(), {}))
    finally:
        os.umask(previous)
    assert stat.S_IMODE((directory / "doc-2.jsonl").stat().st_mode) == 0o600
    storage.close()
    with pytest.raises(StorageExistsError):
        stores(directory, "create")
    assert stores(directory).conversation(ROOT) is not None


def test_create_resumes_a_lock_only_directory_and_refuses_strangers(stores, tmp_path):
    directory = tmp_path / "store"
    directory.mkdir(mode=0o755)
    (directory / "lock").write_bytes(b"")
    os.chmod(directory / "lock", 0)
    stores(directory, "create").close()
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / "lock").stat().st_mode) == 0o600
    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_bytes(b"x")
    with pytest.raises(UnsupportedStoragePath):
        stores(other, "create")
    (other / "main.jsonl").write_bytes(b"")
    with pytest.raises(UnsupportedStoragePath):
        stores(other)
    assert sorted(os.listdir(other)) == ["main.jsonl", "notes.txt"]


def test_link_store_files_refused(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    storage.close()
    outside = tmp_path / "outside.jsonl"
    outside.write_bytes(b"torn")
    os.symlink(outside, directory / "doc-9.jsonl")
    with pytest.raises(UnsupportedStoragePath):
        stores(directory)
    assert outside.read_bytes() == b"torn"
    os.unlink(directory / "doc-9.jsonl")
    os.link(outside, directory / "doc-9.jsonl")
    with pytest.raises(UnsupportedStoragePath):
        stores(directory)
    assert outside.read_bytes() == b"torn"


def test_admission_and_closed_storage(stores, tmp_path):
    with pytest.raises(TypeError):
        open_jsonl_storage(tmp_path / "x", mode="create")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="mode"):
        open_jsonl_storage(str(tmp_path / "x"), mode="append")
    with pytest.raises(TypeError):
        open_jsonl_storage(str(tmp_path / "x"), mode="create", fsync=1)  # type: ignore[arg-type]
    assert not (tmp_path / "x").exists()
    directory, storage = new_store(stores, tmp_path)
    storage.close()
    storage.close()
    with pytest.raises(StorageClosedError):
        storage.conversation(ROOT)
    with pytest.raises(StorageClosedError):
        commit(storage, entry(5))
    # The lock is free after close.
    stores(directory).close()


def test_recovery_removes_leftover_reclaim_files(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"a": 1}))
    storage.close()
    (directory / f"doc-{id}.jsonl.reclaim").write_bytes(b"partial")
    files = Instrumented(None)
    reopened = stores(directory, files=files)
    assert files.operations == [f"remove:doc-{id}.jsonl.reclaim"]
    assert sorted(os.listdir(directory)) == ["doc-2.jsonl", "lock", "main.jsonl"]
    assert value(reopened, id) == {"a": 1}


def test_unconfirmed_tail_after_confirmed_records_is_truncated(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"a": 1}))
    storage.close()
    path = directory / f"doc-{id}.jsonl"
    kept = path.read_bytes()
    _append(
        path,
        b'{"format":1,"type":"record","seq":3,"ordinal":0,"payload":{"type":'
        b'"document","id":%d,"content":{"kind":"delta","version":1,"ops":[]}}}\n' % id,
    )
    reopened = stores(directory)
    assert path.read_bytes() == kept
    assert commit(reopened, delta(id, [["s", ["a"], 2]])) == 3
    reopened.close()
    assert value(stores(directory), id) == {"a": 2}


def test_storage_is_not_publicly_constructible_over_a_file_system():
    assert not hasattr(JsonlStorage, "open")
    with pytest.raises(TypeError):
        JsonlStorage()  # type: ignore[call-arg]


def test_marker_operations_replay_only_the_fields_memory_reads(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"a": 1}, "extra"))
    storage.close()
    _append(
        directory / "main.jsonl",
        b'{"format":1,"type":"commit","seq":3,"writes":[{"type":"document.retire",'
        b'"id":%d,"ordinal":"x"},{"type":"entry","value":{"id":9,"conversationId":1,'
        b'"kind":"k"},"extra":true}]}\n' % id,
    )
    reopened = stores(directory)
    assert reopened.document(id) is None
    assert reopened.entry(9) is not None


def test_unreadable_main_refuses_the_open_before_any_sidecar_changes(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    id = storage.mint_id()
    commit(storage, create(id, {"a": 1}))
    commit(storage, delta(id, []))
    storage.close()
    with (directory / f"doc-{id}.jsonl").open("ab") as file:
        file.write(b'{"torn')
    before = snapshot(directory, lock=False)
    files = Instrumented(None)
    inner_read: list[Any] = []

    def read(path: str, **kwargs: Any) -> Any:
        if os.path.basename(path) == "main.jsonl":
            return Err(FileError("not_found", "injected", path))
        return inner_read[0](path, **kwargs)

    def wrap(inner: Any) -> Any:
        files.inner = inner
        inner_read.append(inner.read_binary_file)
        files.read_binary_file = read  # type: ignore[method-assign]
        return files

    with pytest.raises(RuntimeError, match="read of main.jsonl failed"):
        open_jsonl_storage(str(directory), mode="open", _files=wrap)
    assert snapshot(directory, lock=False) == before
    assert files.operations == []
    assert value(stores(directory), id) == {"a": 1}


def test_close_releases_the_lock_when_memory_close_is_interrupted(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)

    def interrupted() -> None:
        raise KeyboardInterrupt

    memory_close = storage._memory.close
    storage._memory.close = interrupted  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        storage.close()
    storage._memory.close = memory_close  # type: ignore[method-assign]
    with pytest.raises(StorageClosedError):
        storage.conversation(ROOT)
    assert stores(directory).conversation(ROOT) is not None


def test_close_interrupted_before_the_lock_release_can_be_retried(
    stores, tmp_path, monkeypatch
):
    directory, storage = new_store(stores, tmp_path)
    registry_lock = ownership._REGISTRY_LOCK

    class Interrupted:
        def __enter__(self) -> None:
            raise KeyboardInterrupt

        def __exit__(self, *_: object) -> None:
            raise AssertionError("never entered")

    monkeypatch.setattr(ownership, "_REGISTRY_LOCK", Interrupted())
    with pytest.raises(KeyboardInterrupt):
        storage.close()
    monkeypatch.setattr(ownership, "_REGISTRY_LOCK", registry_lock)
    with pytest.raises(StorageClosedError):
        storage.conversation(ROOT)
    storage.close()
    storage.close()
    assert stores(directory).conversation(ROOT) is not None


@pytest.mark.parametrize("step", ["unregister", "unlock"])
def test_close_interrupted_inside_the_release_can_be_retried(
    stores, tmp_path, monkeypatch, step
):
    directory, storage = new_store(stores, tmp_path)
    registry = ownership._REGISTRY

    class Registry(dict):  # type: ignore[type-arg]
        def get(self, *args: Any) -> Any:
            raise KeyboardInterrupt

    def flock(fd: int, operation: int) -> None:
        raise KeyboardInterrupt

    if step == "unregister":
        monkeypatch.setattr(ownership, "_REGISTRY", Registry(registry))
    else:
        monkeypatch.setattr(jsonl.fcntl, "flock", flock)
    with pytest.raises(KeyboardInterrupt):
        storage.close()
    monkeypatch.undo()
    if step == "unregister":
        # The interrupted call left its entry; its descriptor is closed.
        assert any(held.fd == -1 for held in ownership._REGISTRY.values())
    storage.close()
    assert all(held.fd != -1 for held in ownership._REGISTRY.values())
    assert stores(directory).conversation(ROOT) is not None


def base(id: int, count: int) -> dict[str, Any]:
    return {
        "type": "document.change",
        "id": id,
        "content": {"kind": "base", "version": 1, "value": {"count": count}},
    }


def test_an_open_puts_every_listed_name_on_disk(stores, tmp_path):
    """Pi 1.12: names a crashed process left only in memory. The flush comes
    after recovery's removals; the next commits need no other."""
    directory, storage = new_store(stores, tmp_path)
    commit(storage, create(2, {"count": 0}))
    storage.close()
    (directory / "doc-2.jsonl.reclaim").write_bytes(b"")
    (directory / "doc-2.jsonl.reclaim").chmod(0o600)
    files = Instrumented(None)
    reopened = stores(directory, files=files, fsync=True)
    assert files.operations == [
        "remove:doc-2.jsonl.reclaim",
        f"flushdir:{directory.name}",
    ]
    files.clear()
    commit(reopened, delta(2, [["s", ["count"], 1]]))
    assert f"flushdir:{directory.name}" not in files.operations


def test_a_reclaimed_sidecars_name_is_flushed_again(stores, tmp_path):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=True)
    commit(storage, create(2, {"count": 0}))
    commit(storage, base(2, 2))
    assert "rename:doc-2.jsonl.reclaim->doc-2.jsonl" in files.operations
    files.clear()
    commit(storage, delta(2, [["s", ["count"], 3]]))
    assert files.operations == [
        "append:doc-2.jsonl",
        "flush:doc-2.jsonl",
        f"flushdir:{directory.name}",
        "append:main.jsonl",
    ]
    files.clear()
    commit(storage, delta(2, [["s", ["count"], 4]]))
    assert f"flushdir:{directory.name}" not in files.operations


@pytest.mark.parametrize("mode", ["before", "after"])
def test_a_failed_directory_flush_poisons_before_the_marker(stores, tmp_path, mode):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=True)
    main = (directory / "main.jsonl").read_bytes()
    files.fail("flushdir", 1, mode)
    with pytest.raises(JsonlStoragePoisonedError, match="poisoned"):
        commit(storage, create(2, {"count": 0}))
    assert (directory / "main.jsonl").read_bytes() == main
    with pytest.raises(JsonlStoragePoisonedError):
        storage.document(2)
    storage.close()
    assert stores(directory).document(2) is None


def test_a_failed_directory_flush_fails_the_open(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    storage.close()
    files = Instrumented(None)
    files.fail("flushdir", 1, "before")
    with pytest.raises(RuntimeError, match="flush of the storage directory failed"):
        stores(directory, files=files, fsync=True)
    stores(directory).close()


def retire(id: int) -> dict[str, Any]:
    return {"type": "document.retire", "id": id}


@pytest.mark.parametrize("fsync", [False, True])
def test_reclaim_flush_order_and_receipt_can_commit(stores, tmp_path, fsync):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=fsync)
    commit(storage, create(2, {"count": 0}), task(3))
    files.clear()

    def received(index, seq):
        assert (index, seq) == (0, 3)
        assert files.operations == [
            "append:doc-2.jsonl",
            *(["flush:doc-2.jsonl"] if fsync else []),
            "append:main.jsonl",
            *(["flush:main.jsonl"] if fsync else []),
            "write:doc-2.jsonl.reclaim",
            *(["flush:doc-2.jsonl.reclaim"] if fsync else []),
            "rename:doc-2.jsonl.reclaim->doc-2.jsonl",
            "remove:task-3.jsonl",
        ]
        commit(storage, delta(2, [["s", ["count"], 3]]))

    storage.commit(((w(task(3, terminal=True)), w(base(2, 2))),), received)
    assert not (directory / "task-3.jsonl").exists()
    storage.close()
    assert value(stores(directory), 2) == {"count": 3}


@pytest.mark.parametrize(
    "op,call,mode",
    [
        (op, call, mode)
        for op, call in [("flush", 2), ("flush", 3), ("write", 1), ("rename", 1)]
        for mode in ("before", "after")
    ]
    + [("write", 1, "short")],
)
def test_retry_base_reclamation_on_open(stores, tmp_path, op, call, mode):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=True)
    commit(storage, create(2, {"count": 0}))
    commit(storage, delta(2, [["s", ["count"], 1]]))
    files.fail(op, call, mode)
    assert commit(storage, base(2, 2)) == 4
    assert files.calls[op] >= call
    if op == "flush" and call == 2:
        assert files.operations[-1] == "flush:main.jsonl"
    if op == "flush" and call == 3:
        assert files.operations[-1] == "flush:doc-2.jsonl.reclaim"
    assert value(storage, 2) == {"count": 2}
    assert commit(storage, delta(2, [["s", ["count"], 3]])) == 5
    storage.close()
    path = directory / "doc-2.jsonl"
    expected = lines(path)[-2:]
    if op == "flush" and call == 2:
        assert len(lines(path)) == 4
        files.fail("flush", 1, mode)
        deferred = stores(directory, fsync=True, files=files)
        assert value(deferred, 2) == {"count": 3}
        assert files.operations == [
            f"flushdir:{directory.name}",
            "flush:main.jsonl",
        ]
        assert len(lines(path)) == 4
        deferred.close()
    reopened = stores(directory, fsync=True)
    assert value(reopened, 2) == {"count": 3}
    assert lines(path) == expected
    assert not path.with_suffix(".jsonl.reclaim").exists()


@pytest.mark.parametrize("mode", ["before", "after"])
@pytest.mark.parametrize("target", ["doc", "task"])
def test_retry_removal_on_open(stores, tmp_path, target, mode):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files, fsync=True)
    document = create(2, {"count": 1})
    document["record"]["scope"] = {"kind": "task", "taskId": 3}
    commit(storage, task(3), document)
    files.fail("remove", 1, mode)
    operation, filename = (
        (retire(2), "doc-2.jsonl")
        if target == "doc"
        else (task(3, terminal=True), "task-3.jsonl")
    )
    assert commit(storage, operation) == 3
    assert files.operations == [
        "append:main.jsonl",
        "flush:main.jsonl",
        f"remove:{filename}",
    ]
    assert value(storage, 2) == (None if target == "doc" else {"count": 1})
    assert commit(storage, entry(4)) == 4
    storage.close()
    reopened = stores(directory, fsync=True)
    assert reopened.task(3).to_tree() == task(3, terminal=target == "task")["value"]
    assert not (directory / filename).exists()


@pytest.mark.parametrize("scope", ["session", "task", "latest", "rewindable"])
def test_reclaimed_document_history_matches_memory(stores, tmp_path, scope):
    directory, storage = new_store(stores, tmp_path)
    memory = MemoryStorage()
    commit(memory, root())
    document = create(2, {"count": 0})
    record = document["record"]
    if scope == "task":
        record["scope"] = {"kind": "task", "taskId": 3}
    if scope in ("latest", "rewindable"):
        record.update(
            scope={"kind": "conversation", "conversationId": ROOT},
            history=scope,
            fork="current",
        )
    path = directory / "doc-2.jsonl"
    address = DocumentAddress({"kind": record["kind"], "scope": record["scope"]})
    for target in (storage, memory):
        commit(target, task(3), document)
        commit(target, delta(2, [["s", ["count"], 1]]))
        commit(target, base(2, 2))
        commit(target, delta(2, [["s", ["count"], 3]]))
        result = target.commit(
            ((w(base(2, 10)),), (w(delta(2, [["s", ["count"], 11]])),)), lambda *_: None
        )
        assert result.stored == 2
    assert [json.loads(line)["seq"] for line in lines(path)] == (
        list(range(2, 8)) if scope == "rewindable" else [6, 7]
    )
    storage.close()
    reopened = stores(directory)
    assert reopened.document(2).to_tree() == memory.document(2).to_tree()
    for target in (reopened, memory):
        commit(target, retire(2))
    reopened.close()
    reopened = stores(directory)
    assert reopened.document(2) is memory.document(2) is None
    assert path.exists() == (scope == "rewindable")
    for at in range(2, 8):
        assert reopened.find_document(address, at) == memory.find_document(address, at)
        query = DocumentQuery({"scope": record["scope"], "at": at})
        assert reopened.scan_documents(query, 10) == memory.scan_documents(query, 10)
        if scope == "rewindable":
            assert reopened.document(2, at) == memory.document(2, at)
        else:
            with pytest.raises(
                StorageRequestError, match="does not retain historical content"
            ):
                reopened.document(2, at)


@pytest.mark.parametrize("creating", [False, True])
@pytest.mark.parametrize("retire_first", [False, True])
def test_reclaim_same_marker_retirement(stores, tmp_path, creating, retire_first):
    directory, storage = new_store(stores, tmp_path)
    memory = MemoryStorage()
    commit(memory, root())
    for target in (storage, memory):
        if not creating:
            commit(target, create(2, {"count": 0}))
            commit(target, delta(2, [["s", ["count"], 1]]))
        content = create(2, {"count": 0}) if creating else delta(2, [])
        writes = [content, retire(2)]
        commit(target, *(reversed(writes) if retire_first else writes))
    assert not (directory / "doc-2.jsonl").exists()
    storage.close()
    reopened = stores(directory)
    assert reopened.document(2) is memory.document(2) is None
    assert reopened.mint_id() == memory.mint_id()


def test_reclamation_refuses_two_content_commands_with_retirement(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    before = snapshot(directory)
    with pytest.raises(RuntimeError, match="more than one content command"):
        commit(storage, create(2, {}), delta(2, []), retire(2))
    assert snapshot(directory) == before


def test_reclaim_terminal_with_unconfirmed_tail(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    commit(storage, task(2))
    path = directory / "task-2.jsonl"
    tail = path.read_bytes().replace(b'"seq":2', b'"seq":4')
    commit(storage, task(2, terminal=True))
    assert not path.exists()
    storage.close()
    path.write_bytes(tail)
    files = Instrumented(None)
    reopened = stores(directory, files=files)
    assert reopened.task(2).to_tree() == task(2, terminal=True)["value"]
    assert files.operations == ["truncate:task-2.jsonl", "remove:task-2.jsonl"]
    assert not path.exists()


@pytest.mark.parametrize("same_marker", [False, True])
def test_reclaim_only_task_records_before_last_terminal(stores, tmp_path, same_marker):
    directory, storage = new_store(stores, tmp_path)
    history = [w(task(2, "old")), w(task(2, terminal=True)), w(task(2, "new"))]
    batches = (tuple(history),) if same_marker else tuple((write,) for write in history)
    storage.commit(batches, lambda *_: None)
    path = directory / "task-2.jsonl"
    first, last = lines(path)
    storage.close()
    path.write_bytes(last + b"\n")
    reopened = stores(directory)
    assert reopened.task(2).to_tree() == task(2, "new")["value"]
    reopened.close()
    path.write_bytes(first + b"\n")
    with pytest.raises(JsonlCorruptionError, match="Missing confirmed sidecar record"):
        stores(directory)


def test_unconfirmed_base_cannot_authorize_missing_content(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    commit(storage, create(2, {}))
    main = directory / "main.jsonl"
    before = main.read_bytes()
    commit(storage, base(2, 10))
    storage.close()
    # Keep a complete newer base without its marker in place of the required create.
    path = directory / "doc-2.jsonl"
    path.write_bytes(lines(path)[-1] + b"\n")
    main.write_bytes(before)
    with pytest.raises(JsonlCorruptionError, match="Missing confirmed sidecar record"):
        stores(directory)


def test_reclaim_partial_old_prefix_checks_present_payloads(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)
    commit(storage, create(2, {"count": 0}))
    commit(storage, delta(2, [["s", ["count"], 1]]))
    path = directory / "doc-2.jsonl"
    old_delta = lines(path)[1]
    commit(storage, base(2, 2))
    storage.close()
    newest = lines(path)[-1]
    path.write_bytes(old_delta.replace(b'"id":2', b'"id":3') + b"\n" + newest + b"\n")
    with pytest.raises(JsonlCorruptionError, match="does not match"):
        stores(directory)
    path.write_bytes(old_delta + b"\n" + newest + b"\n")
    assert value(stores(directory), 2) == {"count": 2}
    assert lines(path) == [newest]


def test_reclaim_file_error_does_not_skip_other_sidecars_or_receipts(
    stores, tmp_path, monkeypatch
):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    commit(storage, create(2, {}), task(3))

    def fail_write(*args, **kwargs):
        raise OSError("replacement write failed")

    monkeypatch.setattr(files, "write_file", fail_write)
    assert commit(storage, base(2, 1), task(3, terminal=True)) == 3
    assert not (directory / "task-3.jsonl").exists()
    assert value(storage, 2) == {"count": 1}
    storage.close()
    assert value(stores(directory), 2) == {"count": 1}
    assert len(lines(directory / "doc-2.jsonl")) == 1


# Memory's in-place batches (DE-memidx) ------------------------------------------
#
# Memory applies a batch to its state in place and undoes a refused one with a
# journal. JSONL applies its batches to a detached candidate instead and swaps
# it in only after the markers are written, so the published state never
# changes before then and a failed or interrupted call leaves it as it was.


def _published(storage: Any) -> Any:
    return storage._memory._state


def test_a_publication_never_changes_the_published_state_in_place(
    stores, tmp_path, monkeypatch
):
    directory, storage = new_store(stores, tmp_path)
    commit(storage, create(2, {"n": 1}), task(3))
    published = _published(storage)
    before = published.detached()
    publish = JsonlStorage._publish
    seen: list[bool] = []

    def observe(self: Any, prepared: Any) -> None:
        # The batches are prepared, not yet published: still the old state.
        seen.append(_published(self) is published and published == before)
        publish(self, prepared)

    monkeypatch.setattr(JsonlStorage, "_publish", observe)
    assert (
        commit(
            storage,
            delta(2, [["s", ["n"], 2]]),
            task(3, "running"),
            entry(4),
        )
        == 3
    )
    assert seen == [True]
    assert _published(storage) is not published and published == before
    assert value(storage, 2) == {"n": 2}


@pytest.mark.parametrize("failure", ["append", "interrupt"])
def test_a_failed_publication_leaves_the_published_state_as_it_was(
    stores, tmp_path, failure
):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    commit(storage, create(2, {"n": 1}))
    published = _published(storage)
    before = published.detached()
    if failure == "append":
        files.fail("append", 1, "before")
        expected: type[BaseException] = JsonlStoragePoisonedError
    else:

        def interrupt() -> None:
            raise KeyboardInterrupt

        storage._after_markers = interrupt  # type: ignore[method-assign]
        expected = KeyboardInterrupt
    with pytest.raises(expected):
        commit(storage, delta(2, [["s", ["n"], 2]]), entry(3))
    assert _published(storage) is published and published == before


def _late_refusal() -> tuple[dict[str, Any], ...]:
    # Two creations at one address: refused by the address check after the
    # batch's other changes were applied, so the refusal needs an undo.
    return (entry(20), task(21), create(22, {}, "same"), create(23, {}, "same"))


@pytest.mark.parametrize("earlier", [False, True])
def test_a_refusal_whose_undo_cannot_finish_stores_nothing(
    stores, tmp_path, monkeypatch, earlier
):
    files = Instrumented(None)
    directory, storage = new_store(stores, tmp_path, files=files)
    commit(storage, create(2, {"n": 1}))
    published = _published(storage)
    before = published.detached()
    files.clear()
    on_disk = snapshot(directory)

    def undo(self: Any) -> None:
        raise MemoryError("the undo cannot allocate")

    monkeypatch.setattr(memory._Journal, "undo", undo)
    batches = ((w(entry(10)),),) if earlier else ()
    batches += (tuple(w(t) for t in _late_refusal()),)
    receipts: list[int] = []
    if earlier:
        # The earlier batch cannot be published from a candidate the refused
        # batch left half undone: the call raises and stores nothing.
        with pytest.raises(RuntimeError, match="current incarnation"):
            storage.commit(batches, lambda _i, seq: receipts.append(seq))
    else:
        result = storage.commit(batches, lambda _i, seq: receipts.append(seq))
        assert result.stored == 0 and "current incarnation" in str(result.refused)
    assert receipts == [] and files.operations == []
    assert snapshot(directory) == on_disk
    assert _published(storage) is published and published == before
    monkeypatch.undo()
    # The store stays usable: nothing was published and nothing poisoned.
    assert commit(storage, entry(10)) == 3
    storage.close()
    assert stores(directory).entry(10) is not None


def test_an_interrupt_while_preparing_stores_nothing_and_does_not_poison(
    stores, tmp_path, monkeypatch
):
    directory, storage = new_store(stores, tmp_path)
    published = _published(storage)
    before = published.detached()
    on_disk = snapshot(directory)
    validate = memory._validate_document_candidate
    calls = {"n": 0}

    def interrupt(*args: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        validate(*args)

    monkeypatch.setattr(memory, "_validate_document_candidate", interrupt)
    with pytest.raises(KeyboardInterrupt):
        storage.commit(((w(entry(10)),), (w(entry(11)),)), lambda *_: None)
    assert snapshot(directory) == on_disk
    assert _published(storage) is published and published == before
    monkeypatch.undo()
    assert commit(storage, entry(10)) == 2


class _Disguised(BaseException):
    """A process-control exception whose ``__class__`` claims ``RuntimeError``."""

    @property  # type: ignore[misc]
    def __class__(self) -> type:  # type: ignore[override]
        return RuntimeError


def test_a_disguised_process_control_exception_is_no_refusal(
    stores, tmp_path, monkeypatch
):
    directory, storage = new_store(stores, tmp_path)
    on_disk = snapshot(directory)
    calls = {"n": 0}
    claims = memory._claims

    def disguised(*args: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise _Disguised
        claims(*args)

    monkeypatch.setattr(memory, "_claims", disguised)
    with pytest.raises(_Disguised):
        storage.commit(((w(entry(10)),), (w(entry(11)),)), lambda *_: None)
    assert snapshot(directory) == on_disk
    monkeypatch.undo()
    assert commit(storage, entry(10)) == 2


def test_recovery_replays_each_marker_in_place(stores, tmp_path, monkeypatch):
    directory, storage = new_store(stores, tmp_path)
    for id in range(10, 15):
        commit(storage, entry(id))
    storage.close()
    copies = {"n": 0}
    detached = memory._State.detached

    def counted(self: Any) -> Any:
        copies["n"] += 1
        return detached(self)

    monkeypatch.setattr(memory._State, "detached", counted)
    reopened = stores(directory)
    assert copies["n"] == 0
    assert [reopened.entry(id) is not None for id in range(10, 15)] == [True] * 5
    assert commit(reopened, entry(20)) == 7
    assert copies["n"] == 1


def test_a_failure_while_preparing_a_later_batch_publishes_the_earlier_ones(
    stores, tmp_path, monkeypatch
):
    # Preparing allocates its result before the batch changes the candidate,
    # so an allocation failure refuses that batch and the earlier one is
    # published from a candidate that matches its preparation.
    directory, storage = new_store(stores, tmp_path)
    made = {"n": 0}
    prepared = jsonl._Prepared

    def failing(*args: Any) -> Any:
        made["n"] += 1
        if made["n"] == 2:
            raise MemoryError("no room for the preparation")
        return prepared(*args)

    monkeypatch.setattr(jsonl, "_Prepared", failing)
    receipts: list[int] = []
    result = storage.commit(
        ((w(entry(10)),), (w(entry(11)),)), lambda _i, seq: receipts.append(seq)
    )
    assert result.stored == 1 and type(result.refused) is MemoryError
    assert receipts == [2]
    monkeypatch.undo()
    assert storage.entry(10) is not None and storage.entry(11) is None
    assert commit(storage, entry(11)) == 3
    storage.close()
    reopened = stores(directory)
    assert reopened.entry(10) is not None and reopened.entry(11) is not None


def test_a_disguised_process_control_exception_poisons_as_itself(stores, tmp_path):
    directory, storage = new_store(stores, tmp_path)

    def disguised() -> None:
        raise _Disguised

    storage._after_markers = disguised  # type: ignore[method-assign]
    with pytest.raises(_Disguised):
        commit(storage, entry(10))
    with pytest.raises(JsonlStoragePoisonedError) as caught:
        storage.entry(10)
    assert type(caught.value.__cause__) is _Disguised
    storage.close()
    assert stores(directory).entry(10) is not None


def _keeping_lines() -> list[int]:
    """The lines of ``JsonlStorage.commit`` that keep a returned preparation."""
    source, start = inspect.getsourcelines(JsonlStorage.commit)
    keep = re.compile(r"\s*(last = |slots\[index\] = current)")
    return [start + i for i, line in enumerate(source) if keep.match(line)]


def test_an_exception_while_keeping_a_preparation_publishes_nothing(stores, tmp_path):
    # Only the preparation call is a refusal: an exception raised while its
    # result is kept (here by a trace function, which can raise at any line)
    # propagates before anything is published.
    lines = _keeping_lines()
    assert lines
    code = JsonlStorage.commit.__code__
    for line in lines:
        directory = tmp_path / f"store-{line}"
        storage = stores(directory, "create")
        commit(storage, root())
        published = _published(storage)
        before = published.detached()
        on_disk = snapshot(directory)
        receipts: list[int] = []
        fired: list[int] = []
        raised: list[BaseException] = []

        def local(frame: Any, event: str, arg: Any, line: int = line) -> Any:
            if event == "line" and frame.f_lineno == line and not fired:
                fired.append(line)
                raise TimeoutError("raised while keeping a preparation")
            return local

        def calls(frame: Any, event: str, arg: Any) -> Any:
            return local if frame.f_code is code else None

        def run(storage: Any = storage, receipts: list[int] = receipts) -> None:
            sys.settrace(calls)
            try:
                storage.commit(((w(entry(10)),),), lambda _i, seq: receipts.append(seq))
            except BaseException as error:  # noqa: BLE001 - checked below
                raised.append(error)
            finally:
                sys.settrace(None)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join()
        assert fired == [line]
        assert [type(error) for error in raised] == [TimeoutError]
        assert receipts == [] and snapshot(directory) == on_disk
        assert _published(storage) is published and published == before
        assert commit(storage, entry(10)) == 2
