"""The output window of an environment that omits (Pi ``ShellOutputInfo``).

A caller that passes ``window`` keeps only the tail of the combined output
(``max_bytes`` UTF-8 bytes and ``max_lines`` lines). An environment that
transfers output over a slow link may omit what the caller would drop
anyway and report the omission as ``skipped`` on the next chunk. Pi's
rules (durable 1.5.0 ``env/index.ts``):

* The omission is the output immediately before the chunk; the chunk holds
  all output after it up to its end.
* That chunk is more than the window by at least one byte or one line
  (more than ``max_bytes`` bytes or more than ``max_lines`` newlines), so
  the omitted text can never be in the kept tail.
* Sizes are measured on the decoded text: UTF-8 bytes (U+FFFD counts
  three), newlines are U+000A.
* The omission and its chunk may span both streams in arrival order; the
  chunk then names its last stream.

:class:`OutputWindowBuffer` collects the decoded chunks between two
samples. It omits as early as it can, so it holds no more than the window
plus one character whatever the output; a sample keeps the shortest
suffix that is more than the window and omits the rest. Output that fits
is delivered unchanged, stream by stream.
"""

from __future__ import annotations

import math

from pipy_harness.native.durable.env.types import (
    OutputStream,
    ShellOutputSkip,
    ShellOutputWindow,
)

# A delivered chunk: its text, its (last) stream, the omission before it.
Delivery = tuple[str, OutputStream, ShellOutputSkip | None]


def _utf8_length(character: str) -> int:
    code = ord(character)
    if code < 0x80:
        return 1
    if code < 0x800:
        return 2
    if code < 0x10000:
        return 3
    return 4


def _utf8_bytes(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def window_error(window: ShellOutputWindow) -> str | None:
    """Why ``window`` is unusable, or ``None``: byte and line limits are
    non-negative integers, the interval a finite non-negative number of
    milliseconds, the rate a positive number of bytes per second."""

    for name in ("max_bytes", "max_lines"):
        value = getattr(window, name)
        if type(value) is not int or value < 0:
            return f"{name} must be a non-negative integer"
    interval = window.min_interval_ms
    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or not math.isfinite(interval)
        or interval < 0
    ):
        return "min_interval_ms must be a finite non-negative number"
    rate = window.bytes_per_second
    if (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or math.isnan(rate)
        or rate <= 0
    ):
        return "bytes_per_second must be a positive number"
    return None


class OutputWindowBuffer:
    """The decoded output of one command between two samples."""

    def __init__(self, window: ShellOutputWindow) -> None:
        self._max_bytes = window.max_bytes
        self._max_lines = window.max_lines
        # Pending pieces in arrival order, and their totals.
        self._pieces: list[tuple[OutputStream, str]] = []
        self._bytes = 0
        self._newlines = 0
        # Output omitted since the last sample.
        self._skipped_bytes = 0
        self._skipped_newlines = 0
        self._skipped_ends_with_newline = False

    def push(self, text: str, stream: OutputStream) -> None:
        """Add one decoded chunk and omit what can no longer be in the tail."""

        if text == "":
            return
        if self._pieces and self._pieces[-1][0] == stream:
            self._pieces[-1] = (stream, self._pieces[-1][1] + text)
        else:
            self._pieces.append((stream, text))
        self._bytes += _utf8_bytes(text)
        self._newlines += text.count("\n")
        self._trim()

    def _over(self, size: int, newlines: int) -> bool:
        return size > self._max_bytes or newlines > self._max_lines

    def _trim(self) -> None:
        """Omit everything before the shortest suffix that is more than the
        window: later output only moves that suffix's start forward."""

        if not self._over(self._bytes, self._newlines):
            return
        size = newlines = 0
        for index in range(len(self._pieces) - 1, -1, -1):
            stream, text = self._pieces[index]
            for position in range(len(text) - 1, -1, -1):
                character = text[position]
                size += _utf8_length(character)
                newlines += character == "\n"
                if self._over(size, newlines):
                    omitted = [piece for _, piece in self._pieces[:index]]
                    omitted.append(text[:position])
                    self._omit("".join(omitted))
                    self._pieces = [
                        (stream, text[position:]),
                        *self._pieces[index + 1 :],
                    ]
                    self._bytes, self._newlines = size, newlines
                    return

    def _omit(self, text: str) -> None:
        if text == "":
            return
        self._skipped_bytes += _utf8_bytes(text)
        self._skipped_newlines += text.count("\n")
        self._skipped_ends_with_newline = text.endswith("\n")

    def pending_characters(self) -> int:
        """Characters held until the next sample."""

        return sum(len(text) for _, text in self._pieces)

    def pending_bytes(self) -> int:
        return self._bytes

    def take(self) -> list[Delivery]:
        """The chunks of one sample: everything pending, by stream, or after
        an omission one chunk that names its last stream."""

        pieces, self._pieces = self._pieces, []
        self._bytes = self._newlines = 0
        if self._skipped_bytes == 0:
            return [(text, stream, None) for stream, text in pieces]
        skipped = ShellOutputSkip(
            bytes=self._skipped_bytes,
            newlines=self._skipped_newlines,
            ends_with_newline=self._skipped_ends_with_newline,
        )
        self._skipped_bytes = self._skipped_newlines = 0
        self._skipped_ends_with_newline = False
        return [("".join(text for _, text in pieces), pieces[-1][0], skipped)]


__all__ = ["Delivery", "OutputWindowBuffer", "window_error"]
