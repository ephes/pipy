"""Cooperative POSIX fences for native JSONL writers (DE41 preparation).

A tree holds a shared logical-ID lease from admission until it can no longer
append. The exclusive claim is the future migration interlock. Separate short
directory claims serialize pathname replacement/deletion against publication
of a new tree. No routing record is read or published by this slice.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import chain
from pathlib import Path
from typing import BinaryIO, TextIO


class LegacyWriterBusy(ValueError):
    """Another process holds the conflicting native-session lease."""


def claim_identity(session_id: str, *, exclusive: bool = False) -> BinaryIO:
    # One host/user namespace, including processes with independent HOME,
    # session directories or temporary-directory overrides. Lock files have
    # no payload and must never be renamed or unlinked while in use.
    root = Path("/tmp") / f"pipy-native-writer-{os.getuid()}"
    root.mkdir(mode=0o700, exist_ok=True)
    directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("native writer lock directory is not private")
        name = hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()
        fd = os.open(
            name,
            os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=directory,
        )
    finally:
        os.close(directory)
    handle = os.fdopen(fd, "rb")
    try:
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(fd, operation | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise LegacyWriterBusy("native session writer fence is held") from exc
    except BaseException:
        handle.close()
        raise
    return handle


@contextmanager
def claim_directory(directory: Path, *, exclusive: bool = False) -> Iterator[None]:
    # The directory inode is common to all path spellings. Multiple exclusive-
    # create imports may reserve different names at the same time.
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def stored_identity(handle: TextIO) -> str | None:
    """Find the header the permissive native loader would select."""
    for line in chain.from_iterable(chunk.splitlines() for chunk in handle):
        try:
            body = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(body, dict)
            and body.get("type") == "session"
            and isinstance(body.get("id"), str)
        ):
            return str(body["id"])
    return None


@contextmanager
def guard_replacement(path: Path, expected_id: str | None = None) -> Iterator[None]:
    """Admit a catalog mutation against the identity currently at the path."""
    with claim_directory(path.parent, exclusive=True):
        session_id = None
        if path.is_file():
            with path.open(encoding="utf-8", errors="replace") as reader:
                session_id = stored_identity(reader)
        if expected_id is not None and session_id != expected_id:
            raise ValueError("selected native session was replaced")
        if session_id is None:
            yield
        else:
            with claim_identity(session_id):
                yield
