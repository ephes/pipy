"""The JSON line protocol of the fake remote environment (DE32b4).

One JSON object per line in each direction. Values that JSON has no type
for are tagged objects, so every request, result and error crosses the
process boundary as data:

* ``bytes``: ``{"$bytes": <base64>}``
* :class:`FileInfo`: ``{"$info": [name, path, kind, size, mtime_ms]}``
* :class:`TextLine`: ``{"$line": [text, terminated]}``
* :class:`DirPage`: ``{"$page": [[<info>, ...], done]}``
* :class:`LineScan`: ``{"$scan": [<its seven fields in order>]}``
* :class:`ShellExecResult`: ``{"$exec": [exit_code, spill_path]}``
* a reader held by the remote: ``{"$handle": id, "path": resolved}``

Strings keep lone surrogates (JSON escapes them), floats keep their exact
value, and an error is ``{"kind": "file" | "execution", "code", "message",
"path" | "spill_path"}``.

Client to server: ``open`` (an environment: ``env``, ``cwd``,
``shell_path``, ``shell_env``), ``call`` (``id``, ``op``, ``env``,
``handle``, ``args``, ``cancelled``) and ``cancel`` (``id``). Server to
client: ``hello`` (the file-system ``fs_id``), ``output`` (``id``,
``text``, ``stream``, ``skipped``) and ``result`` (``id`` with ``ok`` or
``error``).
"""

from __future__ import annotations

import base64
import json
from dataclasses import astuple, dataclass
from typing import Any

from pipy_harness.native.durable.env.line_scan import LineScan
from pipy_harness.native.durable.env.results import ExecutionError, FileError
from pipy_harness.native.durable.env.types import (
    DirPage,
    FileInfo,
    ShellExecResult,
    ShellOutputSkip,
    TextLine,
)


@dataclass(frozen=True, slots=True)
class Handle:
    """A reader the remote holds, and the path it opened."""

    id: int
    path: str


# Frozen dataclasses sent as the list of their fields.
_FIELDS: tuple[tuple[type, str], ...] = (
    (FileInfo, "$info"),
    (TextLine, "$line"),
    (LineScan, "$scan"),
    (ShellExecResult, "$exec"),
)


def encode_value(value: object) -> Any:
    """``value`` as JSON data (see the module docstring)."""

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bytes": base64.b64encode(bytes(value)).decode("ascii")}
    for kind, tag in _FIELDS:
        if isinstance(value, kind):
            fields: Any = value
            return {tag: list(astuple(fields))}
    if isinstance(value, DirPage):
        return {"$page": [[encode_value(entry) for entry in value.entries], value.done]}
    if isinstance(value, Handle):
        return {"$handle": value.id, "path": value.path}
    if isinstance(value, (list, tuple)):
        return [encode_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): encode_value(item) for key, item in value.items()}
    raise TypeError(f"Cannot send {type(value).__name__} to the remote environment")


def decode_value(data: Any) -> Any:
    """The value :func:`encode_value` encoded."""

    if isinstance(data, list):
        return [decode_value(item) for item in data]
    if not isinstance(data, dict):
        return data
    if "$bytes" in data:
        return base64.b64decode(data["$bytes"])
    if "$info" in data:
        return FileInfo(*data["$info"])
    if "$line" in data:
        return TextLine(*data["$line"])
    if "$page" in data:
        entries, done = data["$page"]
        return DirPage(tuple(decode_value(entry) for entry in entries), done)
    if "$scan" in data:
        return LineScan(*data["$scan"])
    if "$exec" in data:
        return ShellExecResult(*data["$exec"])
    if "$handle" in data:
        return Handle(data["$handle"], data["path"])
    return {key: decode_value(item) for key, item in data.items()}


def encode_error(error: FileError | ExecutionError) -> dict[str, Any]:
    if isinstance(error, FileError):
        return {
            "kind": "file",
            "code": error.code,
            "message": error.message,
            "path": error.path,
        }
    return {
        "kind": "execution",
        "code": error.code,
        "message": error.message,
        "spill_path": error.spill_path,
    }


def decode_error(data: dict[str, Any]) -> FileError | ExecutionError:
    if data["kind"] == "file":
        return FileError(data["code"], data["message"], data.get("path"))
    error = ExecutionError(data["code"], data["message"])
    error.spill_path = data.get("spill_path")
    return error


def encode_skip(skip: ShellOutputSkip | None) -> list[Any] | None:
    if skip is None:
        return None
    return [skip.bytes, skip.newlines, skip.ends_with_newline]


def decode_skip(data: list[Any] | None) -> ShellOutputSkip | None:
    if data is None:
        return None
    return ShellOutputSkip(bytes=data[0], newlines=data[1], ends_with_newline=data[2])


def dump_line(message: dict[str, Any]) -> bytes:
    """One message as a line; JSON escapes every newline inside it."""

    return (json.dumps(message, separators=(",", ":")) + "\n").encode("ascii")


def load_line(line: bytes) -> dict[str, Any]:
    message = json.loads(line)
    if not isinstance(message, dict):
        raise ValueError("A remote message is a JSON object")
    return message


__all__ = [
    "Handle",
    "decode_error",
    "decode_skip",
    "decode_value",
    "dump_line",
    "encode_error",
    "encode_skip",
    "encode_value",
    "load_line",
]
