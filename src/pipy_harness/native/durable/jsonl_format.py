"""Pi durable 1.5 JSONL markers and sidecars, before any file operations.

Source-derived from storage/jsonl/storage.ts, MIT (c) 2025 Mario Zechner.
See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from .records import SAFE_INTEGER
from .sqlite import _TOKEN, _Reader
from .sqlite_schema import StorageCorruption
from .storage import StorageWrite

FORMAT_VERSION = 1


class JsonlCorruptionError(StorageCorruption):
    """A complete store line is malformed."""


def _float_text(number: float) -> str:
    # repr gives shortest round-trip digits. Adjust the decimal point and the
    # exponent to JS's thresholds, keeping a fraction for every integral float.
    text = repr(number)
    if 1e-6 <= abs(number) < 1e21 or number == 0:
        fixed = format(Decimal(text), "f")
        return fixed + ".0" if "." not in fixed else fixed
    digits, exponent = text.split("e")
    if number.is_integer() and "." not in digits:
        digits += ".0"
    return f"{digits}e{int(exponent):+d}"


def _line(tree: object) -> bytes:
    """Emit already owned trees iteratively, including arbitrarily deep values."""
    parts: list[str] = []
    pending = [tree]
    while pending:
        item = pending.pop()
        if isinstance(item, tuple):
            parts.append(item[0])  # structural punctuation
        elif isinstance(item, dict):
            parts.append("{")
            pending.append(("}",))
            for i, (key, value) in reversed(list(enumerate(item.items()))):
                prefix = ("," if i else "") + json.encoder.encode_basestring(key) + ":"
                pending.append(value)
                pending.append((prefix,))
        elif isinstance(item, list):
            parts.append("[")
            pending.append(("]",))
            for i in reversed(range(len(item))):
                pending.append(item[i])
                if i:
                    pending.append((",",))
        elif isinstance(item, float):
            parts.append(_float_text(item))
        else:
            parts.append(json.dumps(item, ensure_ascii=False, allow_nan=False))
    parts.append("\n")
    # JSON's controls and quotes are already escaped. Only actual surrogate
    # code points are unencodable, each of which needs one lowercase \uXXXX.
    return "".join(parts).encode("utf-8", "backslashreplace")


def encode_commit(
    seq: int, writes: tuple[StorageWrite, ...]
) -> tuple[bytes, dict[str, bytes]]:
    """Encode a prepared batch, concatenating a file's records in ordinal order."""
    operations = []
    files: dict[str, list[bytes]] = defaultdict(list)
    ordinal = 0
    for write in writes:
        tree: dict[str, Any] = write.to_tree()
        kind = write.head.type
        if kind == "task" and not write.head.terminal:
            id = tree["value"]["id"]
            file = f"task-{id}.jsonl"
            payload = {"type": "task", "value": tree["value"]}
            operation = {"type": "task.sidecar", "id": id, "ordinal": ordinal}
        elif kind in ("document.create", "document.change"):
            create = kind == "document.create"
            id = tree["record"]["id"] if create else tree["id"]
            file = f"doc-{id}.jsonl"
            payload = {"type": "document", "id": id, "content": tree["content"]}
            field = "record" if create else "id"
            operation = {"type": kind, field: tree[field], "ordinal": ordinal}
        elif kind == "document.copy":
            raise ValueError("JSONL requires a resolved document copy")
        else:
            operations.append(tree)
            continue
        operations.append(operation)
        files[file].append(
            _line(
                {
                    "format": FORMAT_VERSION,
                    "type": "record",
                    "seq": seq,
                    "ordinal": ordinal,
                    "payload": payload,
                }
            )
        )
        ordinal += 1
    marker = _line(
        {"format": FORMAT_VERSION, "type": "commit", "seq": seq, "writes": operations}
    )
    return marker, {name: b"".join(lines) for name, lines in files.items()}


_ESCAPE = re.compile(r"\\(?:u([\da-fA-F]{4})|(.))", re.ASCII)
_ESCAPED = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _string(token: str) -> str:
    # The tokenizer has checked each escape. Decode one code unit per \u,
    # including adjacent high and low surrogates, for both keys and values.
    return _ESCAPE.sub(
        lambda m: chr(int(m[1], 16)) if m[1] else _ESCAPED[m[2]], token[1:-1]
    )


class _LineReader(_Reader):
    """Reuse SQLite's iterative JSON grammar; JSONL has different scalar rules."""

    def _token(self, match: re.Match[str]) -> None:
        if (token := match["string"]) is not None:
            value = _string(token)
            if self.state in ("key", "first key"):
                self._keys.append(value)
                self.state = "colon"
            else:
                self._expect("value", "first")
                self._attach(value)
        elif (token := match["number"]) is not None:
            self._expect("value", "first")
            number = float(token)
            if not math.isfinite(number):
                raise ValueError("Nonfinite number")
            # Pi can spell an exact integer with a rounded decimal token.
            self._attach(number if match["real"] else int(number))
        else:
            super()._token(match)


def _parse(raw: bytes, file: str, line: int, kind: str) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise JsonlCorruptionError(
            f"Invalid UTF-8 in complete {file} line {line}"
        ) from None
    reader = _LineReader()
    pos = 0
    try:
        while match := _TOKEN.match(text, pos):
            reader.feed(match)
            pos = match.end()
    except ValueError:
        raise JsonlCorruptionError(f"Malformed complete {file} line {line}") from None
    if reader.state != "end" or text[pos:].strip(" \t\r\n"):
        raise JsonlCorruptionError(f"Malformed complete {file} line {line}")
    row = reader.root
    if (
        not isinstance(row, dict)
        or type(row.get("format")) is bool
        or row.get("format") != FORMAT_VERSION
        or row.get("type") != kind
        or not _integer(row.get("seq"), minimum=1)
    ):
        raise JsonlCorruptionError(f"Invalid {_KINDS[kind]} in {file} line {line}")
    _framing(row, "format", "seq")
    return row


_KINDS = {"commit": "commit marker", "record": "sidecar record"}


def _framing(row: dict[str, Any], *fields: str) -> None:
    # Pi's safe-integer checks admit 1.0. Framing numbers are replayed as
    # sequences, ordinals and IDs, so they become int; stored values keep
    # their numeric types.
    for field in fields:
        if field in row:
            row[field] = int(row[field])


def _integer(value: object, minimum: int = -SAFE_INTEGER) -> bool:
    # Pi Number.isSafeInteger also accepts 1.0, but not a JSON boolean.
    return (
        isinstance(value, (int, float))
        and type(value) is not bool
        and minimum <= value <= SAFE_INTEGER
        and int(value) == value
    )


def _record(value: object) -> bool:
    return isinstance(value, dict) and _integer(value.get("id"))


def _task(value: Any, *, terminal: bool) -> bool:
    return (
        _record(value)
        and isinstance(value.get("state"), dict)
        and (value["state"].get("status") == "terminal") == terminal
    )


def _ordinal(op: dict[str, Any]) -> bool:
    return _integer(op.get("ordinal"), minimum=0)


# Pi's validateMainOperation: each write type's check and its message.
_OPERATIONS: dict[str, tuple[Callable[[dict[str, Any]], bool], str]] = {
    "conversation": (lambda op: _record(op.get("value")), "conversation write"),
    "entry": (lambda op: _record(op.get("value")), "entry write"),
    "submission": (lambda op: _record(op.get("value")), "submission write"),
    "task": (lambda op: _task(op.get("value"), terminal=True), "terminal task write"),
    "document.retire": (lambda op: _integer(op.get("id")), "document retirement"),
    "task.sidecar": (
        lambda op: _integer(op.get("id")) and _ordinal(op),
        "task sidecar write",
    ),
    "document.create": (
        lambda op: _record(op.get("record")) and _ordinal(op),
        "document creation",
    ),
    "document.change": (
        lambda op: _integer(op.get("id")) and _ordinal(op),
        "document change",
    ),
}


def _operation(op: Any, where: str) -> None:
    if not isinstance(op, dict) or not isinstance(op.get("type"), str):
        raise JsonlCorruptionError(f"Invalid write in {where}")
    check = _OPERATIONS.get(op["type"])
    if check is None:
        raise JsonlCorruptionError(f"Unknown write type in {where}")
    valid, label = check
    if not valid(op):
        raise JsonlCorruptionError(f"Invalid {label} in {where}")


def parse_main_marker(raw: bytes, line: int) -> dict[str, Any]:
    row = _parse(raw, "main.jsonl", line, "commit")
    where = f"main.jsonl line {line}"
    writes = row.get("writes")
    if not isinstance(writes, list):
        raise JsonlCorruptionError(f"Invalid commit marker in {where}")
    for op in writes:
        _operation(op, where)
    for op in writes:
        if op["type"] in ("task.sidecar", "document.change"):
            _framing(op, "id", "ordinal")
        elif op["type"] == "document.retire":
            _framing(op, "id")
        elif op["type"] == "document.create":
            _framing(op, "ordinal")
    return row


def _content(content: Any) -> bool:
    # Pi's validateDocumentContent without its version rule (decision 16):
    # any number the storage port admits as a version is read back.
    if not isinstance(content, dict) or type(content.get("version")) not in (
        int,
        float,
    ):
        return False
    if content.get("kind") == "base":
        return isinstance(content.get("value"), dict)
    return content.get("kind") == "delta" and isinstance(content.get("ops"), list)


def parse_sidecar_record(raw: bytes, file: str, line: int) -> dict[str, Any]:
    row = _parse(raw, file, line, "record")
    where = f"{file} line {line}"
    payload = row.get("payload")
    if (
        not _ordinal(row)
        or not isinstance(payload, dict)
        or not isinstance(payload.get("type"), str)
    ):
        raise JsonlCorruptionError(f"Invalid sidecar record in {where}")
    if payload["type"] == "task":
        if not _task(payload.get("value"), terminal=False):
            raise JsonlCorruptionError(f"Invalid live task record in {where}")
    elif payload["type"] == "document":
        if not _integer(payload.get("id")):
            raise JsonlCorruptionError(f"Invalid document record in {where}")
        if not _content(payload.get("content")):
            raise JsonlCorruptionError(f"Invalid document content in {where}")
    else:
        raise JsonlCorruptionError(f"Unknown sidecar record type in {where}")
    _framing(row, "ordinal")
    if payload["type"] == "document":
        _framing(payload, "id")
    return row
