"""Private DE16i launch diagnostics. Only the flock decides admission.

The owner lock file holds one fixed-size slot per shell attempt. Reserve it
before fork, fill in the child identity after Popen and mark return separately.
An opener can read the slots without SQLite. Every field is numeric or a UUID:
even a damaged sidecar cannot put command text into a public diagnostic.
"""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from time import time_ns
from uuid import UUID

from pipy_harness.native.agent.identity import AGENT_TOOL_REQUEST_ID_PREFIX

# Magic, invocation UUID, UTC launch ns, PID, PGID, native start time, completed.
_SLOT = struct.Struct("!4s16sQIIQB")
_MAGIC = b"BG01"
_HEADER = b"pipy durable bash guard v1\n"
_IDENTITY = struct.Struct("!IIQ")
_UNKNOWN = "invocation=unknown launched=unknown shell_pid=unknown pgid=unknown shell_start=unknown"


# On-disk offset, independent of changes to the public message budget.
_RECORDS_OFFSET = 4096
DIAGNOSTIC_LIMIT = 4096
_RECENT_COMPLETED = 5


def recognized_guard(fd: int) -> bool:
    # New guards are empty. Older stores have a v1 header (possibly torn
    # during creation) and may still have launch records after it.
    return _HEADER.startswith(os.pread(fd, len(_HEADER), 0))


def _process_start(pid: int) -> int:
    """Darwin Mach absolute start time, or Linux clock ticks since boot."""
    if sys.platform == "darwin":
        # <sys/resource.h>, struct rusage_info_v0: UUID and ten uint64s.
        class Usage(ctypes.Structure):
            _fields_ = [
                ("uuid", ctypes.c_ubyte * 16),
                ("counters", ctypes.c_uint64 * 8),
                ("start", ctypes.c_uint64),
                ("end", ctypes.c_uint64),
            ]

        usage = Usage()
        if ctypes.CDLL(None).proc_pid_rusage(pid, 0, ctypes.byref(usage)) == 0:
            return int(usage.start)
        return 0
    try:
        with open(f"/proc/{pid}/stat", "rb") as stream:
            # comm (field 2) may contain spaces and closing parentheses.
            return int(stream.read().rsplit(b")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return 0


class BashInvocation:
    def __init__(
        self, borrow: Callable[[], AbstractContextManager[tuple[int, int]]]
    ) -> None:
        self._borrow = borrow
        self._offset: int | None = None

    def spawn(
        self,
        invocation: str,
        launch: Callable[[tuple[int, ...]], subprocess.Popen[bytes]],
    ) -> subprocess.Popen[bytes]:
        # The owner's borrow serializes slot allocation, Popen and close. The
        # shell inherits the already-locked description regardless of whether
        # the host lives long enough to annotate its PID.
        with self._borrow() as (guard_fd, fd):
            size = os.fstat(fd).st_size
            offset = max(size, _RECORDS_OFFSET)
            identity = UUID(invocation.removeprefix(AGENT_TOOL_REQUEST_ID_PREFIX))
            slot = _SLOT.pack(_MAGIC, identity.bytes, time_ns(), 0, 0, 0, 0)
            try:
                if os.pwrite(fd, slot, offset) != len(slot):
                    raise OSError("Incomplete bash launch record")
                proc = launch((guard_fd,))
            except BaseException:
                # No shell was launched (OSError, or ValueError for an embedded
                # NUL byte). Keep subsequent records aligned.
                os.ftruncate(fd, size)
                raise
            self._offset = offset
            try:
                # start_new_session makes the initial PID and PGID identical.
                process_identity = _IDENTITY.pack(
                    proc.pid, proc.pid, _process_start(proc.pid)
                )
                os.pwrite(
                    fd, process_identity, offset + _SLOT.size - _IDENTITY.size - 1
                )
            except OSError:
                pass  # The shell exists. Its worker still owns cleanup and wait.
            return proc

    def completed(self) -> None:
        if self._offset is not None:
            with self._borrow() as (_, fd):
                try:
                    os.pwrite(fd, b"\x01", self._offset + _SLOT.size - 1)
                except OSError:
                    pass  # A missing completion leaves the candidate uncertain.


def _candidate(slot: bytes) -> str:
    _, identity, ns, pid, pgid, start, complete = _SLOT.unpack(slot)
    seconds, nanos = divmod(ns, 10**9)
    date = datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    state = (
        "completed call. A background job may still be running"
        if complete
        else "no recorded completion. The call may have been orphaned by host death"
    )
    return (
        f"invocation={AGENT_TOOL_REQUEST_ID_PREFIX}{UUID(bytes=identity)} launched={date}.{nanos:09d}Z "
        f"shell_pid={pid or 'unknown'} pgid={pgid or 'unknown'} "
        f"shell_start={start or 'unknown'} ({state})"
    )


def _slots(fd: int, offset: int) -> Iterator[bytes]:
    size = os.fstat(fd).st_size
    while offset < size:
        block = os.pread(fd, min(128 * _SLOT.size, size - offset), offset)
        for start in range(0, len(block), _SLOT.size):
            slot = block[start : start + _SLOT.size]
            if len(slot) != _SLOT.size or not slot.startswith(_MAGIC) or slot[-1] > 1:
                yield b""  # Torn or damaged tail, possibly sparse.
                return
            yield slot
        if not block:
            return
        offset += len(block)


def guard_message(owner_fd: int, guard_fd: int) -> str:
    prefix = "The store guard is held. Launch records may be stale. "
    suffix = (
        ". Wait for the job to exit or independently verify it before stopping it, "
        "then retry the writable open."
    )
    pending: list[str] = []
    recent: deque[bytes] = deque(maxlen=_RECENT_COMPLETED)
    total = pending_bytes = 0
    try:
        fd, offset = owner_fd, _RECORDS_OFFSET
        if os.fstat(owner_fd).st_size <= offset and recognized_guard(guard_fd):
            # A surviving pre-upgrade shell can still hold the old guard.
            fd, offset = guard_fd, len(_HEADER)
        for slot in _slots(fd, offset):
            total += 1
            if slot and slot[-1]:
                recent.append(slot)
            elif pending_bytes < DIAGNOSTIC_LIMIT:
                row = _candidate(slot) if slot else _UNKNOWN
                pending.append(row)
                pending_bytes += len(row.encode("ascii"))
    except OSError:
        pending.append(_UNKNOWN)
        total += 1

    rows = pending + [_candidate(slot) for slot in reversed(recent)]
    # Keep whole identities, the exact omitted count and the recovery advice.
    # Leave room for the product/inspection error prefix on the CLI.
    while True:
        omitted = total - len(rows)
        body = " | ".join(rows or [_UNKNOWN])
        if omitted:
            body += f" | and {omitted} more"
        message = prefix + body + suffix
        if len(message.encode("ascii")) <= DIAGNOSTIC_LIMIT - 128:
            return message
        rows.pop()
