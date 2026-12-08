"""The output window of an environment that omits (DE32b4).

Pi durable 1.5.0 ``ShellOutputInfo.skipped``: output omitted immediately
before a chunk; the chunk holds all output after the omission up to its
end and is more than the window by at least one byte or one line, so the
omitted text can never be in the kept tail. Bytes are UTF-8 bytes of the
decoded text (U+FFFD counts three); a chunk after an omission may span
both streams and then names the last one.
"""

from __future__ import annotations

import random

import pytest

from pipy_harness.native.durable.env.output_window import (
    OutputWindowBuffer,
    window_error,
)
from pipy_harness.native.durable.env.types import ShellOutputSkip, ShellOutputWindow


def window(max_bytes: int, max_lines: int) -> ShellOutputWindow:
    return ShellOutputWindow(
        max_bytes=max_bytes, max_lines=max_lines, min_interval_ms=0, bytes_per_second=1
    )


def test_output_within_the_window_is_delivered_by_stream() -> None:
    buffer = OutputWindowBuffer(window(100, 10))
    buffer.push("a\n", "stdout")
    buffer.push("b", "stdout")
    buffer.push("err", "stderr")
    buffer.push("c", "stdout")
    assert buffer.take() == [
        ("a\nb", "stdout", None),
        ("err", "stderr", None),
        ("c", "stdout", None),
    ]
    assert buffer.take() == []


def test_a_skip_keeps_the_shortest_suffix_past_the_byte_limit() -> None:
    buffer = OutputWindowBuffer(window(4, 100))
    buffer.push("0123456789", "stdout")
    assert buffer.take() == [
        (
            "56789",
            "stdout",
            ShellOutputSkip(bytes=5, newlines=0, ends_with_newline=False),
        )
    ]


def test_a_skip_keeps_the_shortest_suffix_past_the_line_limit() -> None:
    buffer = OutputWindowBuffer(window(1000, 2))
    buffer.push("a\nb\nc\nd\ne\n", "stdout")
    (chunk,) = buffer.take()
    assert chunk == (
        "\nd\ne\n",
        "stdout",
        ShellOutputSkip(bytes=5, newlines=2, ends_with_newline=False),
    )


def test_ends_with_newline_names_the_last_omitted_character() -> None:
    buffer = OutputWindowBuffer(window(2, 100))
    buffer.push("ab\ncde", "stdout")
    assert buffer.take() == [
        ("cde", "stdout", ShellOutputSkip(bytes=3, newlines=1, ends_with_newline=True))
    ]


def test_bytes_are_utf8_bytes_of_the_decoded_text() -> None:
    # U+FFFD is three bytes, an emoji four; a cut never splits a character.
    buffer = OutputWindowBuffer(window(5, 100))
    buffer.push("x�\U0001f600�", "stdout")
    (text, stream, skipped) = buffer.take()[0]
    assert (text, stream) == ("\U0001f600�", "stdout")
    assert skipped == ShellOutputSkip(bytes=4, newlines=0, ends_with_newline=False)


def test_a_chunk_after_a_skip_spans_both_streams_and_names_the_last() -> None:
    buffer = OutputWindowBuffer(window(4, 100))
    buffer.push("aaaa", "stdout")
    buffer.push("bb", "stderr")
    buffer.push("cc", "stdout")
    assert buffer.take() == [
        (
            "abbcc",
            "stdout",
            ShellOutputSkip(bytes=3, newlines=0, ends_with_newline=False),
        )
    ]


def test_omissions_accumulate_until_the_next_sample() -> None:
    buffer = OutputWindowBuffer(window(2, 100))
    for _ in range(1000):
        buffer.push("xyz\n", "stdout")
    # Memory stays bounded by the window, not by the output.
    assert buffer.pending_characters() <= 4
    (text, _stream, skipped) = buffer.take()[0]
    assert text == "yz\n"
    assert skipped == ShellOutputSkip(bytes=3997, newlines=999, ends_with_newline=False)


def test_zero_limits_keep_one_character() -> None:
    buffer = OutputWindowBuffer(window(0, 0))
    buffer.push("abc", "stdout")
    assert buffer.take() == [
        ("c", "stdout", ShellOutputSkip(bytes=2, newlines=0, ends_with_newline=False))
    ]


@pytest.mark.parametrize("seed", range(20))
def test_random_output_keeps_the_tail_and_counts_every_byte(seed: int) -> None:
    rng = random.Random(seed)
    limits = window(rng.randrange(0, 40), rng.randrange(0, 6))
    buffer = OutputWindowBuffer(limits)
    alphabet = ["a", "b", "\n", "é", "�", "\U0001f600"]
    produced = ""
    delivered = ""
    counted_bytes = 0
    counted_newlines = 0
    for _ in range(200):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 12)))
        produced += text
        buffer.push(text, rng.choice(["stdout", "stderr"]))
        if rng.random() < 0.2:
            for chunk, _stream, skipped in buffer.take():
                if skipped is not None:
                    counted_bytes += skipped.bytes
                    counted_newlines += skipped.newlines
                    omitted = produced[
                        len(delivered) : len(delivered)
                        + _characters(produced[len(delivered) :], skipped.bytes)
                    ]
                    assert skipped.newlines == omitted.count("\n")
                    assert skipped.ends_with_newline == omitted.endswith("\n")
                    delivered += omitted
                    assert (
                        len(chunk.encode()) > limits.max_bytes
                        or chunk.count("\n") > limits.max_lines
                    )
                assert produced[len(delivered) :].startswith(chunk)
                delivered += chunk
                counted_bytes += len(chunk.encode())
                counted_newlines += chunk.count("\n")
    for chunk, _stream, skipped in buffer.take():
        if skipped is not None:
            counted_bytes += skipped.bytes
            counted_newlines += skipped.newlines
            delivered += produced[
                len(delivered) : len(delivered)
                + _characters(produced[len(delivered) :], skipped.bytes)
            ]
        delivered += chunk
        counted_bytes += len(chunk.encode())
        counted_newlines += chunk.count("\n")
    assert delivered == produced
    assert counted_bytes == len(produced.encode())
    assert counted_newlines == produced.count("\n")


def _characters(text: str, byte_count: int) -> int:
    """How many leading characters of ``text`` make ``byte_count`` bytes."""

    total = 0
    for index, character in enumerate(text):
        if total == byte_count:
            return index
        total += len(character.encode())
    assert total == byte_count
    return len(text)


@pytest.mark.parametrize(
    "bad",
    [
        {"max_bytes": -1},
        {"max_bytes": 1.5},
        {"max_bytes": True},
        {"max_lines": -1},
        {"min_interval_ms": -1},
        {"min_interval_ms": float("nan")},
        {"min_interval_ms": float("inf")},
        {"bytes_per_second": 0},
        {"bytes_per_second": float("nan")},
        {"bytes_per_second": "1"},
    ],
)
def test_an_invalid_window_is_named(bad: dict[str, object]) -> None:
    values: dict[str, object] = {
        "max_bytes": 10,
        "max_lines": 2,
        "min_interval_ms": 0,
        "bytes_per_second": 1,
    }
    values.update(bad)
    assert window_error(ShellOutputWindow(**values)) is not None  # type: ignore[arg-type]


def test_a_valid_window_has_no_error() -> None:
    assert window_error(window(0, 0)) is None
    assert (
        window_error(
            ShellOutputWindow(
                max_bytes=1,
                max_lines=1,
                min_interval_ms=5.5,
                bytes_per_second=float("inf"),
            )
        )
        is None
    )
