"""Per-tool live output windows and Pi's ``truncated`` diagnostic (DE33f).

Ported from Pi durable 1.5.0 (pin ``f9a26365``): ``@earendil-works/chord``
``output.ts`` (``boundOutput``, ``OutputBuffer``, ``sanitizeOutput``) and
``harness/tool.ts`` (``outputLimits``, ``api.outputWindow``, ``truncated``).

A registration whose ``OutputLimits`` say ``pi=True`` gets Pi's reporting:
its retained output while it runs is an ``OutputWindow`` with its own
limits (the beginning by default, the end for ``retain="tail"``), only a
tail window goes to the environment, and a result the limits cut gets the
``truncated`` diagnostic instead of native's ``[tool output truncated]``
notice. Every other registration keeps native's window (the last 50 KB or
2000 lines, ``tool_progress_values.Tail``) and notice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .env.types import ShellOutputWindow
from .tool_progress_values import (
    OUTPUT_BYTES,
    OUTPUT_LINES,
    PERIOD_BYTES_PER_SECOND,
    PERIOD_SECONDS,
    ProgressRefused,
    Tail,
)

Retain = Literal["head", "tail"]

_NEWLINE = 0x0A
_INVALID_OUTPUT = re.compile("[\x00-\x08\x0b-\x1f￹-￻]")
_ESCAPE_SEQUENCE = re.compile(
    "\x1b[\\]PX^_][^\x07\x1b]*(?:\x07|\x1b\\\\)"
    "|\x1b\\[[\x30-\x3f]*[\x20-\x2f]*[\x40-\x7e]"
    "|\x1b[\x20-\x2f]*[\x30-\x7e]"
)

# The window and pacing of a registration without Pi's limits (DE33e).
NATIVE_WINDOW = ShellOutputWindow(
    OUTPUT_BYTES, OUTPUT_LINES, PERIOD_SECONDS * 1000, PERIOD_BYTES_PER_SECOND
)


def sanitize_output(text: str) -> str:
    """Pi ``sanitizeOutput``: escape sequences and control characters out;
    tabs and newlines stay."""
    return _INVALID_OUTPUT.sub("", _ESCAPE_SEQUENCE.sub("", text))


@dataclass(frozen=True, slots=True)
class OutputSlice:
    """Pi ``OutputSlice``: an exact slice of the input and what it left out."""

    text: str
    bytes: int
    dropped_bytes: int
    dropped_lines: int


def _encode(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeError:
        raise ProgressRefused("invalid_progress") from None


def _character_end(data: bytes, index: int) -> int:
    end = index
    while end > 0 and end < len(data) and data[end] & 0xC0 == 0x80:
        end -= 1
    return end


def _character_start(data: bytes, index: int) -> int:
    start = index
    while start < len(data) and data[start] & 0xC0 == 0x80:
        start += 1
    return start


def _line_count(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data[-1] == _NEWLINE else 1)


def _head_range(data: bytes, max_bytes: int, max_lines: int) -> tuple[int, int]:
    end, lines, index = len(data), 0, data.find(b"\n")
    while index != -1:
        lines += 1
        if lines == max_lines:
            end = index + 1
            break
        index = data.find(b"\n", index + 1)
    if end > max_bytes:
        newline = data.rfind(b"\n", 0, max_bytes)
        end = _character_end(data, max_bytes) if newline == -1 else newline + 1
    return 0, end


def _tail_range(data: bytes, max_bytes: int, max_lines: int) -> tuple[int, int]:
    # A trailing newline ends the last line rather than starting another.
    last = len(data) - 2 if data and data[-1] == _NEWLINE else len(data) - 1
    start, lines = 0, 1
    index = -1 if last < 0 else data.rfind(b"\n", 0, last + 1)
    while index != -1:
        if lines == max_lines:
            start = index + 1
            break
        lines += 1
        index = -1 if index == 0 else data.rfind(b"\n", 0, index)
    if len(data) - start > max_bytes:
        begin = len(data) - max_bytes
        newline = data.find(b"\n", begin - 1)
        # The first line starting inside the byte window, or a cut of the
        # last line when it alone is too long.
        start = (
            newline + 1
            if newline != -1 and newline + 1 < len(data)
            else _character_start(data, begin)
        )
    return start, len(data)


def _bound(data: bytes, max_bytes: int, max_lines: int, retain: Retain) -> OutputSlice:
    ranges = _head_range if retain == "head" else _tail_range
    start, end = ranges(data, max_bytes, max_lines)
    kept = data[start:end]
    return OutputSlice(
        kept.decode("utf-8"),
        len(kept),
        len(data) - len(kept),
        _line_count(data) - _line_count(kept),
    )


def bound_output(
    text: str, max_bytes: int, max_lines: int, retain: Retain
) -> OutputSlice:
    """Pi ``boundOutput``: whole lines within the limits, the first for
    ``head``, the last for ``tail``, the final newline included; one line
    over ``max_bytes`` is cut on a character boundary."""
    data = _encode(text)
    result = _bound(data, max_bytes, max_lines, retain)
    if result.bytes == len(data):
        return OutputSlice(text, result.bytes, 0, 0)
    return result


def _tail_margin(data: bytes, max_bytes: int, max_lines: int) -> bytes:
    """Pi ``tailMargin``: the shortest suffix with more than ``max_bytes``
    bytes or more than ``max_lines`` newlines, or all of it. The tail window
    of anything that follows it is the same as of the whole text."""
    byte_start = (
        _character_end(data, len(data) - max_bytes - 1) if len(data) > max_bytes else 0
    )
    line_start, newlines, index = 0, 0, data.rfind(b"\n")
    while index != -1:
        newlines += 1
        if newlines > max_lines:
            line_start = index
            break
        if index == 0:
            break
        index = data.rfind(b"\n", 0, index)
    return data[max(byte_start, line_start) :]


def _lines(newlines: int, terminated: bool) -> int:
    return newlines + (0 if terminated else 1)


@dataclass(frozen=True, slots=True)
class OutputWindow:
    """Pi ``OutputBuffer`` as a value: ``append`` and ``skip`` return the
    window after one more chunk, as native's ``Tail`` does, so the reporter
    swaps it under its lock. A head window stops storing once it is full; a
    tail window keeps only the margin the next window needs, so memory stays
    bounded by about twice the limits plus one chunk. ``text`` is the
    sanitized retained output, ``dropped_bytes`` and ``dropped_lines`` count
    what the whole stream lost."""

    max_bytes: int
    max_lines: int
    retain: Retain
    stored: str = ""
    _stored_bytes: int = 0
    _stored_newlines: int = 0
    _full: bool = False
    _total_bytes: int = 0
    _total_newlines: int = 0
    _ends_with_newline: bool = True
    text: str = field(default="", compare=False)
    dropped_bytes: int = field(default=0, compare=False)
    dropped_lines: int = field(default=0, compare=False)

    def _with(self, **changes: Any) -> OutputWindow:
        values: dict[str, Any] = {
            "stored": self.stored,
            "_stored_bytes": self._stored_bytes,
            "_stored_newlines": self._stored_newlines,
            "_full": self._full,
            "_total_bytes": self._total_bytes,
            "_total_newlines": self._total_newlines,
            "_ends_with_newline": self._ends_with_newline,
        }
        values.update(changes)
        data = values["stored"].encode("utf-8")
        kept = _bound(data, self.max_bytes, self.max_lines, self.retain)
        stored = values["stored"]
        kept_lines = (
            _lines(values["_stored_newlines"], stored == "" or stored.endswith("\n"))
            - kept.dropped_lines
        )
        return OutputWindow(
            self.max_bytes,
            self.max_lines,
            self.retain,
            text=sanitize_output(kept.text),
            dropped_bytes=values["_total_bytes"] - kept.bytes,
            dropped_lines=_lines(
                values["_total_newlines"], values["_ends_with_newline"]
            )
            - kept_lines,
            **values,
        )

    def append(self, value: str) -> OutputWindow:
        """Pi ``OutputBuffer.push`` of a string chunk."""
        if type(value) is not str:
            raise ProgressRefused("invalid_progress")
        if not value:
            return self
        size = len(_encode(value))
        newlines = value.count("\n")
        totals: dict[str, Any] = {
            "_total_bytes": self._total_bytes + size,
            "_total_newlines": self._total_newlines + newlines,
            "_ends_with_newline": value.endswith("\n"),
        }
        if self._full:
            # The kept text no longer changes; only the counts grow.
            kept_bytes = self._total_bytes - self.dropped_bytes
            kept_lines = (
                _lines(self._total_newlines, self._ends_with_newline)
                - self.dropped_lines
            )
            return replace(
                self,
                dropped_bytes=totals["_total_bytes"] - kept_bytes,
                dropped_lines=_lines(
                    totals["_total_newlines"], totals["_ends_with_newline"]
                )
                - kept_lines,
                **totals,
            )
        stored = self.stored + value
        stored_bytes = self._stored_bytes + size
        stored_newlines = self._stored_newlines + newlines
        full = False
        if self.retain == "head":
            # Nothing past a full window is ever needed.
            full = stored_bytes > self.max_bytes or stored_newlines >= self.max_lines
        elif stored_bytes > 2 * (self.max_bytes + 1) or stored_newlines > 2 * (
            self.max_lines + 1
        ):
            # Keep only the margin a later window can still need.
            margin = _tail_margin(
                stored.encode("utf-8"), self.max_bytes, self.max_lines
            )
            stored = margin.decode("utf-8")
            stored_bytes, stored_newlines = len(margin), margin.count(b"\n")
        return self._with(
            stored=stored,
            _stored_bytes=stored_bytes,
            _stored_newlines=stored_newlines,
            _full=full,
            **totals,
        )

    def skip(
        self, size: object, newlines: object, ends_with_newline: object
    ) -> OutputWindow:
        """Output an environment omitted before the next chunk (Pi
        ``OutputBuffer.push`` with ``skipped``): only a tail window takes
        it, and nothing stored before it stays in the window."""
        if (
            self.retain != "tail"
            or type(size) is not int
            or type(newlines) is not int
            or type(ends_with_newline) is not bool
            or not 0 <= newlines <= size
            or (size == 0 and ends_with_newline)
        ):
            raise ProgressRefused("invalid_progress")
        if size == 0:
            return self
        return self._with(
            stored="",
            _stored_bytes=0,
            _stored_newlines=0,
            _total_bytes=self._total_bytes + size,
            _total_newlines=self._total_newlines + newlines,
            _ends_with_newline=ends_with_newline,
        )


def is_pi(limits: dict[str, Any] | None) -> bool:
    """Whether stored limits ask for Pi's reporting."""
    return limits is not None and limits.get("bound") == "pi"


def window_for(limits: dict[str, Any] | None) -> Tail | OutputWindow:
    """The empty retained window of a registration's stored limits."""
    if not is_pi(limits):
        return Tail()
    assert limits is not None
    return OutputWindow(limits["maxBytes"], limits["maxLines"], limits["retain"])


def shell_window(window: Tail | OutputWindow) -> ShellOutputWindow | None:
    """Pi ``api.outputWindow``: what an environment may omit output
    outside. Pi offers only a tail window; a head window gets ``None``,
    so the environment delivers everything."""
    if type(window) is not OutputWindow:
        return NATIVE_WINDOW
    if window.retain != "tail":
        return None
    return ShellOutputWindow(
        window.max_bytes,
        window.max_lines,
        PERIOD_SECONDS * 1000,
        PERIOD_BYTES_PER_SECOND,
    )


def truncated(
    dropped_lines: int, dropped_bytes: int, retain: Retain | None
) -> tuple[Literal["warning"], str, str]:
    """Pi's ``truncated`` harness diagnostic (``warn`` is native's
    ``warning``); without ``retain`` (rebuilt from a slot) it does not say
    which end it kept."""
    kept = (
        ""
        if retain is None
        else " to its " + ("beginning" if retain == "head" else "end")
    )
    return (
        "warning",
        f"Output truncated{kept}: {dropped_lines} lines, {dropped_bytes} bytes dropped",
        "truncated",
    )


def truncated_tree(
    dropped_lines: int, dropped_bytes: int, retain: Retain | None
) -> dict[str, Any]:
    severity, message, code = truncated(dropped_lines, dropped_bytes, retain)
    return {"severity": severity, "message": message, "code": code}


def within_bound(text: str) -> bool:
    """Whether stored progress text could be a retained window: native's
    tail or Pi's window within the native bound."""
    if Tail().append(text).text == text:
        return True
    return bound_output(text, OUTPUT_BYTES, OUTPUT_LINES, "head").dropped_bytes == 0


def pi_limits(registration: Any) -> dict[str, Any] | None:
    """A resolved registration's stored limits when they are Pi's, for a
    result the Harness writes without running the tool (interrupted)."""
    limits = None if registration is None else registration.limits
    return limits if is_pi(limits) else None


def harness_result_diagnostics(
    limits: dict[str, Any] | None, retained: dict[str, Any], kept: bool, text: str
) -> list[dict[str, Any]]:
    """Pi ``afterHarnessResult`` for a result the Harness writes from a
    slot (an interrupted call) under Pi's limits: the slot's truncation,
    rebuilt without the kept end, while the hooks ``kept`` its output, then
    the limits' own cut of ``text``. Native limits add nothing."""
    if not is_pi(limits):
        return []
    assert limits is not None
    rows = []
    if kept and retained["droppedBytes"] > 0:
        rows.append(
            truncated_tree(retained["droppedLines"], retained["droppedBytes"], None)
        )
    cut = bound_output(text, limits["maxBytes"], limits["maxLines"], limits["retain"])
    if cut.dropped_bytes > 0:
        rows.append(
            truncated_tree(cut.dropped_lines, cut.dropped_bytes, limits["retain"])
        )
    return rows


def slot_truncation(
    limits: dict[str, Any] | None, retained: dict[str, Any], kept: bool
) -> list[dict[str, Any]]:
    """Pi ``finalResult`` for a thrown tool under Pi's limits: its result is
    the retained window, which says what it dropped while the hooks
    ``kept`` that output, unless the window already said so when the tool
    returned (``settle``). Native limits add nothing."""
    if not is_pi(limits) or not kept or retained["droppedBytes"] <= 0:
        return []
    assert limits is not None
    row = truncated_tree(
        retained["droppedLines"], retained["droppedBytes"], limits["retain"]
    )
    # Only the Harness's own row counts; a tool may report its own
    # ``truncated`` code (review round 3).
    return [] if retained["diagnostics"][-1:] == [row] else [row]
