"""Private DE16i launch diagnostics. Only the flock decides admission.

One fixed-size slot per shell attempt in the guard file. Reserve it before
fork, fill in the child identity after Popen and mark normal return separately.
An opener can read the slots without SQLite. Every field is numeric or a UUID:
even a damaged sidecar cannot put command text into a public diagnostic.
"""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
from collections.abc import Callable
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


def begin_epoch(fd: int) -> bool:
    """Initialize a reserved sidecar or discard a recognized previous epoch."""
    header = os.pread(fd, len(_HEADER), 0)
    if not _HEADER.startswith(header):
        return False
    # A crash or a short write during first initialization can leave an exact
    # prefix. Continue from that prefix without truncating an unrecognized file.
    offset = len(header)
    while offset < len(_HEADER):
        written = os.pwrite(fd, _HEADER[offset:], offset)
        if not written:
            raise OSError("Incomplete bash guard header")
        offset += written
    os.ftruncate(fd, len(_HEADER))
    return True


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
    def __init__(self, borrow: Callable[[], AbstractContextManager[int]]) -> None:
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
        with self._borrow() as fd:
            offset = os.fstat(fd).st_size
            identity = UUID(invocation.removeprefix(AGENT_TOOL_REQUEST_ID_PREFIX))
            slot = _SLOT.pack(_MAGIC, identity.bytes, time_ns(), 0, 0, 0, 0)
            try:
                if os.pwrite(fd, slot, offset) != len(slot):
                    raise OSError("Incomplete bash launch record")
                proc = launch((fd,))
            except OSError:
                # No shell was launched. Keep subsequent records aligned.
                os.ftruncate(fd, offset)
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
            with self._borrow() as fd:
                try:
                    os.pwrite(fd, b"\x01", self._offset + _SLOT.size - 1)
                except OSError:
                    pass  # A missing completion leaves the candidate uncertain.


def _candidate(slot: bytes) -> str:
    if len(slot) != _SLOT.size:
        return _UNKNOWN
    magic, identity, ns, pid, pgid, start, complete = _SLOT.unpack(slot)
    if magic != _MAGIC or complete not in (0, 1):
        return _UNKNOWN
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


def candidates(fd: int) -> tuple[str, ...]:
    try:
        size = os.fstat(fd).st_size
        records = []
        for offset in range(len(_HEADER), size, _SLOT.size):
            row = _candidate(os.pread(fd, _SLOT.size, offset))
            records.append(row)
            if row == _UNKNOWN:
                break  # Damaged or torn tail, possibly sparse.
        return tuple(records)
    except OSError:
        return (_UNKNOWN,)


def guard_message(records: tuple[str, ...]) -> str:
    return (
        "The store guard is held. Launch records may be stale. "
        + " | ".join(records or (_UNKNOWN,))
        + ". Wait for the job to exit or independently verify it before stopping it, "
        "then retry the writable open."
    )
