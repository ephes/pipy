"""DE40e: run ``jsonl_storage_cases.py``'s steps on native ``open_jsonl_storage``.

The native twin of ``scripts/durable_reference/jsonl_storage_capture.mts``:
the same steps, the same instrumented operations (every append, flush,
truncate, write, rename and remove by file name, Pi's ``InstrumentedEnv``
plus truncation) and the same record per step, so
``test_jsonl_storage_comparison.py`` compares them with Pi's capture.

Native's own shape where the step language leaves room:

- ``open`` uses ``mode="create"`` while the directory has no
  ``main.jsonl`` and ``mode="open"`` after (decision 7: Pi's ``open``
  creates implicitly). The ``lock`` file the factory owns is left out of
  every snapshot (the declared ownership difference).
- ``{"$invalid": true}`` is ``float("nan")``, which the storage port
  refuses when the write is built, before ``Storage.commit``; that refusal
  is recorded as Pi records its refused batch (nothing stored, no
  operation, ``refused: true``).

``python tests/durable/jsonl_storage_runner.py`` rewrites
``tests/fixtures/durable/storage-jsonl-v1.native.json`` (native's own runs,
the directories the Pi capture opens); the comparison test checks that the
committed file is what native writes now.
"""

from __future__ import annotations

import json
import math
import os
import runpy
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pipy_harness.native.durable.env.results import Err, FileError
from pipy_harness.native.durable.jsonl import JsonlStorage, open_jsonl_storage
from pipy_harness.native.durable.storage import DocumentAddress, StorageWrite

ROOT = Path(__file__).resolve().parents[2]
CASES: dict[str, list[dict[str, Any]]] = runpy.run_path(
    str(ROOT / "scripts/durable_reference/jsonl_storage_cases.py")
)["cases"]()
NATIVE = ROOT / "tests/fixtures/durable/storage-jsonl-v1.native.json"
LOCK = "lock"

Json = Any


class Instrumented:
    """The factory's file system with Pi's ``InstrumentedEnv`` behaviour."""

    def __init__(self) -> None:
        self.inner: Any = None
        self.operations: list[str] = []
        self.failure: dict[str, Any] | None = None
        self.calls: dict[str, int] = {}

    def fail(self, failure: dict[str, Any]) -> None:
        self.failure = failure
        self.calls = {}
        self.operations.clear()

    def clear(self) -> None:
        self.failure = None
        self.calls = {}
        self.operations.clear()

    def _mode(self, operation: str, label: str) -> str | None:
        self.calls[operation] = self.calls.get(operation, 0) + 1
        self.operations.append(f"{operation}:{label}")
        failure = self.failure
        if (
            failure is None
            or failure["operation"] != operation
            or failure["call"] != self.calls[operation]
        ):
            return None
        return str(failure["mode"])

    def _written(
        self, operation: str, path: str, content: bytes, write: Callable[[bytes], Any]
    ) -> Any:
        mode = self._mode(operation, os.path.basename(path))
        if mode is None:
            return write(content)
        injected = Err(FileError("unknown", f"injected {operation} failure", path))
        if mode == "before":
            return injected
        data = content[: max(1, len(content) // 2)] if mode == "short" else content
        done = write(data)
        return done if isinstance(done, Err) else injected

    def _plain(
        self, operation: str, label: str, path: str, run: Callable[[], Any]
    ) -> Any:
        mode = self._mode(operation, label)
        if mode is None:
            return run()
        if mode == "after":
            done = run()
            if isinstance(done, Err):
                return done
        return Err(FileError("unknown", f"injected {operation} failure", path))

    def join_path(self, parts: list[str], **kwargs: Any) -> Any:
        if self.failure is not None and self.failure["operation"] == "join":
            return Err(FileError("unknown", "injected path resolution failure"))
        return self.inner.join_path(parts, **kwargs)

    def read_binary_file(self, path: str, **kwargs: Any) -> Any:
        return self.inner.read_binary_file(path, **kwargs)

    def append_file(self, path: str, content: str | bytes, **kwargs: Any) -> Any:
        data = content.encode() if isinstance(content, str) else content
        return self._written(
            "append", path, data, lambda d: self.inner.append_file(path, d, **kwargs)
        )

    def write_file(self, path: str, content: str | bytes, **kwargs: Any) -> Any:
        data = content.encode() if isinstance(content, str) else content
        return self._written(
            "write", path, data, lambda d: self.inner.write_file(path, d, **kwargs)
        )

    def flush_file(self, path: str, **kwargs: Any) -> Any:
        return self._plain(
            "flush",
            os.path.basename(path),
            path,
            lambda: self.inner.flush_file(path, **kwargs),
        )

    def flush_dir(self, path: str, **kwargs: Any) -> Any:
        """Not recorded: the directory flush came with Pi 1.8, and the pinned
        Pi 1.5.0's environment has none to record. ``test_durable_jsonl``
        checks where it runs and what its failure does."""

        return self.inner.flush_dir(path, **kwargs)

    def truncate_file(self, path: str, size: int, **kwargs: Any) -> Any:
        return self._plain(
            "truncate",
            os.path.basename(path),
            path,
            lambda: self.inner.truncate_file(path, size, **kwargs),
        )

    def rename_file(self, source: str, destination: str, **kwargs: Any) -> Any:
        label = f"{os.path.basename(source)}->{os.path.basename(destination)}"
        return self._plain(
            "rename",
            label,
            source,
            lambda: self.inner.rename_file(source, destination, **kwargs),
        )

    def remove(self, path: str, **kwargs: Any) -> Any:
        return self._plain(
            "remove",
            os.path.basename(path),
            path,
            lambda: self.inner.remove(path, **kwargs),
        )


def encode_bytes(data: bytes) -> Json:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return {"hex": data.hex()}


def decode_bytes(value: Json) -> bytes:
    if isinstance(value, str):
        return value.encode("utf-8")
    return bytes.fromhex(value["hex"])


def snapshot(directory: Path) -> dict[str, Json]:
    return {
        name: encode_bytes((directory / name).read_bytes())
        for name in sorted(os.listdir(directory))
        if name != LOCK
    }


def materialize(directory: Path, files: dict[str, Json]) -> None:
    for name, content in files.items():
        (directory / name).write_bytes(decode_bytes(content))


def failure(error: BaseException) -> dict[str, Json]:
    return {"error": type(error).__name__, "message": str(error)}


def _with_invalid(value: Any) -> Any:
    if isinstance(value, list):
        return [_with_invalid(item) for item in value]
    if isinstance(value, dict):
        if value.get("$invalid") is True:
            return math.nan
        return {key: _with_invalid(item) for key, item in value.items()}
    return value


def _read(storage: JsonlStorage, step: dict[str, Any]) -> Json:
    what = step["read"]
    if what == "mint":
        return storage.mint_id()
    if what == "conversation":
        found: Any = storage.conversation(step["id"])
    elif what == "entry":
        lookup = storage.entry(step["id"])
        if lookup is None:
            return None
        return {"entry": lookup.entry.to_tree(), "commitSeq": lookup.commit_seq}
    elif what == "task":
        found = storage.task(step["id"])
    elif what == "submission":
        found = storage.submission(step["id"])
    elif what == "document":
        found = storage.document(step["id"], step["at"])
    elif what == "findDocument":
        found = storage.find_document(DocumentAddress(step["address"]), step["at"])
    else:
        raise ValueError(f"unknown read {what}")
    return None if found is None else found.to_tree()


def _edit(directory: Path, step: dict[str, Any]) -> None:
    path = directory / step["file"]
    data = bytes.fromhex(step["hex"]) if "hex" in step else b""
    kind = step["edit"]
    if kind == "append":
        with path.open("ab") as file:
            file.write(data)
    elif kind == "write":
        path.write_bytes(data)
    elif kind == "duplicate":
        content = path.read_bytes()
        path.write_bytes(content + content)
    elif kind == "cut-last-line":
        content = path.read_bytes()
        last = [line for line in content.split(b"\n") if line][-1]
        path.write_bytes(content[: len(content) - len(last) // 2])
    elif kind == "insert-unconfirmed":
        first, second = path.read_text().rstrip("\n").split("\n")[:2]
        unconfirmed = json.dumps(
            {
                "format": 1,
                "type": "record",
                "seq": 2,
                "ordinal": 999,
                "payload": {
                    "type": "document",
                    "id": 2,
                    "content": {"kind": "delta", "version": 1, "ops": []},
                },
            },
            separators=(",", ":"),
        )
        path.write_text(f"{first}\n{unconfirmed}\n{second}\n")
    elif kind == "drop-value":
        record = json.loads(path.read_text())
        del record["payload"]["content"]["value"]
        path.write_text(
            json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
        )
    else:
        raise ValueError(f"unknown edit {kind}")


def _commit(storage: JsonlStorage, batches: list[list[dict[str, Any]]]) -> Json:
    receipts: list[Json] = []
    try:
        built = tuple(
            tuple(StorageWrite(_with_invalid(write)) for write in batch)
            for batch in batches
        )
    except ValueError:
        return {"stored": 0, "refused": True, "receipts": receipts}
    try:
        result = storage.commit(built, lambda index, seq: receipts.append([index, seq]))
    except Exception as error:  # noqa: BLE001 - the record names the error
        return {**failure(error), "receipts": receipts}
    return {
        "stored": result.stored,
        "refused": result.refused is not None,
        "receipts": receipts,
    }


class _Run:
    """One case's directory, its current file system and storage."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.files = Instrumented()
        self.storage: JsonlStorage | None = None

    def open(self, step: dict[str, Any]) -> dict[str, Json]:
        record: dict[str, Json] = {"before": snapshot(self.directory)}
        files = self.files = Instrumented()
        if "fail" in step:
            files.fail(step["fail"])
        mode = "open" if (self.directory / "main.jsonl").exists() else "create"

        def wrap(inner: Any) -> Any:
            files.inner = inner
            return files

        try:
            self.storage = open_jsonl_storage(
                str(self.directory),
                mode=mode,
                fsync=step.get("fsync", False),
                _files=wrap,
            )
            record["outcome"] = "ok"
        except Exception as error:  # noqa: BLE001 - the record names it
            self.storage = None
            record["outcome"] = failure(error)
        record["ops"] = list(files.operations)
        return record

    def close(self) -> None:
        if self.storage is not None:
            self.storage.close()
        self.storage = None

    def use(self, step: dict[str, Any]) -> dict[str, Json]:
        """A commit or a read of the current storage."""

        storage = self.storage
        if storage is None:
            return {"outcome": "unopened"}
        if step["do"] == "commit":
            return {"outcome": _commit(storage, step["batches"])}
        try:
            value = _read(storage, step)
        except Exception as error:  # noqa: BLE001 - the record names it
            return {"outcome": failure(error)}
        # JSON text, as the Pi driver keeps it (decision 3's integers beyond
        # 2**53 - 1).
        return {"value": None if value is None else json.dumps(value)}

    def step(self, step: dict[str, Any]) -> dict[str, Json]:
        kind = step["do"]
        if kind == "open":
            return self.open(step)
        start = len(self.files.operations)
        record: dict[str, Json] = {}
        if kind == "fail":
            self.files.fail(step["fail"])
        elif kind == "clear":
            self.files.clear()
        elif kind == "close":
            self.close()
        elif kind == "files":
            record["files"] = snapshot(self.directory)
        elif kind == "edit":
            _edit(self.directory, step)
        elif kind in ("commit", "read"):
            record = self.use(step)
        else:
            raise ValueError(f"unknown step {kind}")
        operations = self.files.operations
        record["ops"] = [] if kind in ("fail", "clear") else operations[start:]
        return record


def run(directory: Path, steps: list[dict[str, Any]]) -> list[dict[str, Json]]:
    """Every step's record, as the Pi driver's ``run``."""

    case = _Run(directory)
    try:
        return [case.step(step) for step in steps]
    finally:
        case.close()


def segments(
    steps: list[dict[str, Any]], records: list[dict[str, Json]]
) -> list[tuple[int, int]]:
    """Ranges from an ``open`` over a non-empty directory to the next ``open``."""

    opens = [index for index, step in enumerate(steps) if step["do"] == "open"]
    ends = [*opens[1:], len(steps)]
    return [
        (start, end)
        for start, end in zip(opens, ends, strict=True)
        if records[start]["before"]
    ]


def run_case(name: str) -> list[dict[str, Json]]:
    with tempfile.TemporaryDirectory(prefix="pipy-durable-jsonl-") as directory:
        return run(Path(directory), CASES[name])


def run_on(
    files: dict[str, Json], steps: list[dict[str, Any]]
) -> list[dict[str, Json]]:
    """Native's records for ``steps`` over a directory holding ``files``."""

    with tempfile.TemporaryDirectory(prefix="pipy-durable-jsonl-") as directory:
        materialize(Path(directory), files)
        return run(Path(directory), steps)


def native_runs() -> dict[str, Json]:
    return {"cases": {name: run_case(name) for name in CASES}}


if __name__ == "__main__":
    NATIVE.write_text(json.dumps(native_runs(), indent=1, ensure_ascii=False) + "\n")
