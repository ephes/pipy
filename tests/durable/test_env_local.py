"""The local execution environment's files and readers (DE32b1).

Ports Pi durable 1.5.0 ``env-node.test.ts`` ("NodeExecutionEnv filesystem",
"NodeExecutionEnv text line reader"), ``env-node-conformance.test.ts``
("NodeExecutionEnv readers") and runs the conformance cases of
``env_conformance`` on :class:`LocalExecutionEnv`.
"""

from __future__ import annotations

import errno
import operator
import os
import threading
from pathlib import Path
from typing import SupportsIndex
from urllib.request import pathname2url

import pytest
from env_conformance import ConformanceOptions, aborted, cases, error_code

from pipy_harness.native.durable.env import local
from pipy_harness.native.durable.env.decode import StreamDecoder
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.local_watch import LocalWatchOptions
from pipy_harness.native.durable.env.results import Err, FileError, Ok, get_or_throw
from pipy_harness.native.durable.env.types import FileSystem, TextLine


def _symlink(env: FileSystem, target: str, link: str) -> None:
    os.symlink(target, os.path.join(env.cwd, link))


OPTIONS = ConformanceOptions(symlink=_symlink)
FAST_WATCH = LocalWatchOptions(poll_interval_ms=100)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "cwd"
    path.mkdir()
    return path.resolve()


@pytest.fixture
def env(root: Path) -> LocalExecutionEnv:
    # Watch cases poll fast, as Pi's polling conformance run does (100 ms).
    return LocalExecutionEnv(cwd=str(root), watch=FAST_WATCH)


def test_the_local_environment_is_a_file_system(env: LocalExecutionEnv) -> None:
    fs: FileSystem = env
    assert fs.id == "local"
    assert LocalExecutionEnv(cwd="/").id == fs.id


@pytest.mark.parametrize("name", sorted(cases(OPTIONS)))
def test_conformance(name: str, env: LocalExecutionEnv) -> None:
    cases(OPTIONS)[name](env, OPTIONS)


# NodeExecutionEnv readers


def test_reads_ranges_spanning_several_internal_chunks_exactly(
    env: LocalExecutionEnv, root: Path
) -> None:
    data = bytes((index * 31) % 251 for index in range(int(2.5 * 1024 * 1024)))
    (root / "big.bin").write_bytes(data)
    reader = get_or_throw(env.open_binary_reader("big.bin"))
    try:
        assert get_or_throw(reader.read(0, len(data) + 10)) == data
        middle = get_or_throw(reader.read(1024 * 1024 - 3, 7))
        assert middle == data[1024 * 1024 - 3 : 1024 * 1024 + 4]
    finally:
        reader.close()


def test_refuses_a_fifo_without_waiting_for_a_writer(
    env: LocalExecutionEnv, root: Path
) -> None:
    os.mkfifo(root / "pipe")
    assert error_code(env.open_binary_reader("pipe")) == "invalid"


def test_a_read_never_allocates_more_than_the_file_yields(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "small.bin").write_bytes(b"abc")
    lengths: list[int] = []
    real = os.pread

    def pread(fd: int, length: int, offset: int) -> bytes:
        lengths.append(length)
        return real(fd, length, offset)

    monkeypatch.setattr(os, "pread", pread)
    reader = get_or_throw(env.open_binary_reader("small.bin"))
    try:
        assert get_or_throw(reader.read(0, 2**53 - 1)) == b"abc"
    finally:
        reader.close()
    assert max(lengths) == 1024 * 1024


def test_a_scan_stops_when_cancelled_between_chunks(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "big.txt").write_bytes(b"line\n" * 40000)
    cancel = threading.Event()
    real = os.pread

    def pread(fd: int, length: int, offset: int) -> bytes:
        cancel.set()
        return real(fd, length, offset)

    reader = get_or_throw(env.open_binary_reader("big.txt"))
    try:
        monkeypatch.setattr(os, "pread", pread)
        assert error_code(reader.scan_lines(0, cancel=cancel)) == "aborted"
        monkeypatch.undo()
        assert get_or_throw(reader.scan_lines(0)).newlines == 40000
    finally:
        reader.close()


# NodeExecutionEnv filesystem


def test_reads_writes_lists_and_removes(env: LocalExecutionEnv, root: Path) -> None:
    assert get_or_throw(env.absolute_path("nested/child")) == str(root / "nested/child")
    assert get_or_throw(env.join_path([str(root), "nested", "child"])) == str(
        root / "nested" / "child"
    )
    get_or_throw(env.create_dir("nested/child"))
    get_or_throw(env.write_file("nested/child/file.txt", "hel"))
    get_or_throw(env.append_file("nested/child/file.txt", "lo"))
    assert get_or_throw(env.read_text_file("nested/child/file.txt")) == "hello"
    assert get_or_throw(env.read_text_lines("nested/child/file.txt", max_lines=1)) == [
        "hello"
    ]
    assert get_or_throw(env.read_binary_file("nested/child/file.txt")) == b"hello"

    entries = get_or_throw(env.list_dir("nested/child"))
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.name, entry.path, entry.kind, entry.size) == (
        "file.txt",
        str(root / "nested/child/file.txt"),
        "file",
        5,
    )
    assert isinstance(entry.mtime_ms, float)

    assert get_or_throw(env.exists("nested/child/file.txt")) is True
    get_or_throw(env.remove("nested/child/file.txt"))
    assert get_or_throw(env.exists("nested/child/file.txt")) is False


def test_expands_home_relative_paths_and_file_urls(
    env: LocalExecutionEnv, root: Path
) -> None:
    home = os.path.expanduser("~")
    assert get_or_throw(env.absolute_path("~/pi-node-env-test")) == os.path.join(
        home, "pi-node-env-test"
    )
    assert get_or_throw(env.absolute_path("~")) == home
    file_path = str(root / "file with spaces.txt")
    url = "file://" + pathname2url(file_path)
    assert get_or_throw(env.absolute_path(url)) == file_path
    # A URL Node refuses stays an ordinary path instead of raising.
    assert get_or_throw(env.absolute_path("file://host/x")) == str(
        root / "file:/host/x"
    )
    assert get_or_throw(env.absolute_path("/a/../b//c/")) == "/b/c"
    assert get_or_throw(env.absolute_path("//a")) == "/a"


def test_joins_paths_as_node_does(env: LocalExecutionEnv) -> None:
    assert get_or_throw(env.join_path(["a", "/b"])) == "a/b"
    assert get_or_throw(env.join_path(["a", "b/"])) == "a/b/"
    assert get_or_throw(env.join_path(["/a/b", ".."])) == "/a"
    assert get_or_throw(env.join_path([])) == "."
    assert get_or_throw(env.join_path(["", ""])) == "."


def test_file_info_does_not_follow_symlinks(env: LocalExecutionEnv, root: Path) -> None:
    get_or_throw(env.create_dir("dir", recursive=True))
    get_or_throw(env.write_file("dir/file.txt", "hello"))
    os.symlink(root / "dir/file.txt", root / "file-link")
    os.symlink(root / "dir", root / "dir-link")

    def info(path: str) -> tuple[str, str, str]:
        value = get_or_throw(env.file_info(path))
        return value.name, value.path, value.kind

    assert info("dir") == ("dir", str(root / "dir"), "directory")
    assert get_or_throw(env.file_info("dir/file.txt")).size == 5
    assert info("file-link") == ("file-link", str(root / "file-link"), "symlink")
    assert info("dir-link") == ("dir-link", str(root / "dir-link"), "symlink")
    assert get_or_throw(env.canonical_path("file-link")) == os.path.realpath(
        root / "dir/file.txt"
    )


def test_lists_symlinks_as_symlinks(env: LocalExecutionEnv, root: Path) -> None:
    get_or_throw(env.write_file("target.txt", "hello"))
    os.symlink(root / "target.txt", root / "link.txt")
    entries = sorted((e.name, e.kind) for e in get_or_throw(env.list_dir(".")))
    assert entries == [("link.txt", "symlink"), ("target.txt", "file")]


def test_stops_reading_text_lines_at_the_limit(env: LocalExecutionEnv) -> None:
    get_or_throw(env.write_file("file.txt", "one\ntwo\nthree"))
    assert get_or_throw(env.read_text_lines("file.txt", max_lines=1)) == ["one"]
    assert get_or_throw(env.read_text_lines("file.txt", max_lines=0)) == []
    assert get_or_throw(env.read_text_lines("file.txt")) == ["one", "two", "three"]


def test_missing_paths(env: LocalExecutionEnv, root: Path) -> None:
    result = env.file_info("missing.txt")
    assert isinstance(result, Err)
    assert isinstance(result.error, FileError)
    assert (result.error.code, result.error.path) == (
        "not_found",
        str(root / "missing.txt"),
    )
    assert get_or_throw(env.exists("missing.txt")) is False
    assert error_code(env.canonical_path("missing.txt")) == "not_found"


def test_listing_a_file_is_not_directory(env: LocalExecutionEnv) -> None:
    get_or_throw(env.write_file("file.txt", "hello"))
    assert error_code(env.list_dir("file.txt")) == "not_directory"


def test_appends_to_new_files_and_creates_parents(env: LocalExecutionEnv) -> None:
    get_or_throw(env.append_file("new/nested/file.txt", "a"))
    get_or_throw(env.append_file("new/nested/file.txt", "b"))
    assert get_or_throw(env.read_text_file("new/nested/file.txt")) == "ab"


def test_renames_and_replaces_the_destination(env: LocalExecutionEnv) -> None:
    get_or_throw(env.write_file("source.txt", "new"))
    get_or_throw(env.write_file("destination.txt", "old"))
    get_or_throw(env.rename_file("source.txt", "destination.txt"))
    assert get_or_throw(env.exists("source.txt")) is False
    assert get_or_throw(env.read_text_file("destination.txt")) == "new"


def test_a_failed_rename_names_the_missing_source(
    env: LocalExecutionEnv, root: Path
) -> None:
    get_or_throw(env.write_file("destination.txt", "unchanged"))
    result = env.rename_file("missing-source.txt", "destination.txt")
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == (
        "not_found",
        str(root / "missing-source.txt"),
    )
    assert get_or_throw(env.read_text_file("destination.txt")) == "unchanged"


def test_creates_temporary_directories_and_files(env: LocalExecutionEnv) -> None:
    temp_dir = get_or_throw(env.create_temp_dir("node-env-test-"))
    try:
        assert os.path.isdir(temp_dir)
        assert os.path.basename(temp_dir).startswith("node-env-test-")
    finally:
        os.rmdir(temp_dir)
    temp_file = get_or_throw(env.create_temp_file(prefix="prefix-", suffix=".txt"))
    try:
        assert temp_file.endswith(".txt")
        assert os.path.basename(temp_file).startswith("prefix-")
        assert get_or_throw(env.read_text_file(temp_file)) == ""
    finally:
        os.remove(temp_file)
        os.rmdir(os.path.dirname(temp_file))


def test_create_dir_and_remove_options(env: LocalExecutionEnv) -> None:
    assert error_code(env.create_dir("missing/child", recursive=False)) == "not_found"
    get_or_throw(env.write_file("dir/child/file.txt", "hello"))
    assert isinstance(env.remove("dir", recursive=False), Err)
    get_or_throw(env.remove("dir", recursive=True))
    assert get_or_throw(env.exists("dir")) is False
    assert isinstance(env.remove("missing", force=False), Err)
    get_or_throw(env.remove("missing", force=True))


def test_remove_recursive_does_not_follow_a_link(
    env: LocalExecutionEnv, root: Path
) -> None:
    get_or_throw(env.write_file("kept/file.txt", "x"))
    os.symlink(root / "kept", root / "link")
    get_or_throw(env.remove("link", recursive=True))
    assert get_or_throw(env.read_text_file("kept/file.txt")) == "x"


def test_pre_aborted_operations_have_no_side_effects(
    env: LocalExecutionEnv, root: Path
) -> None:
    get_or_throw(env.write_file("file.txt", "hello"))
    cancel = aborted()
    results: list[Ok[object] | Err[Exception]] = [
        env.read_text_file("file.txt", cancel=cancel),
        env.read_text_lines("file.txt", cancel=cancel),
        env.read_binary_file("file.txt", cancel=cancel),
        env.open_text_line_reader("file.txt", cancel=cancel),
        env.write_file("other.txt", "hello", cancel=cancel),
        env.append_file("file.txt", " world", cancel=cancel),
        env.truncate_file("file.txt", 1, cancel=cancel),
        env.flush_file("file.txt", cancel=cancel),
        env.rename_file("file.txt", "renamed.txt", cancel=cancel),
        env.file_info("file.txt", cancel=cancel),
        env.list_dir(".", cancel=cancel),
        env.canonical_path("file.txt", cancel=cancel),
        env.exists("file.txt", cancel=cancel),
        env.create_dir("dir", cancel=cancel),
        env.remove("file.txt", cancel=cancel),
        env.create_temp_dir(cancel=cancel),
        env.create_temp_file(cancel=cancel),
        env.open_binary_reader("file.txt", cancel=cancel),
        env.open_dir_reader(".", cancel=cancel),
    ]
    assert [error_code(result) for result in results] == ["aborted"] * len(results)
    assert get_or_throw(env.read_text_file("file.txt")) == "hello"
    assert [e.name for e in get_or_throw(env.list_dir("."))] == ["file.txt"]


def test_truncates_and_extends_to_exact_sizes(env: LocalExecutionEnv) -> None:
    get_or_throw(
        env.write_file("file.bin", bytes([0x61, 0xC3, 0xA9, 0x0A, 0x62, 0x0A]))
    )
    get_or_throw(env.truncate_file("file.bin", 2))
    assert get_or_throw(env.read_binary_file("file.bin")) == bytes([0x61, 0xC3])
    get_or_throw(env.truncate_file("file.bin", 4))
    assert get_or_throw(env.read_binary_file("file.bin")) == bytes([0x61, 0xC3, 0, 0])
    get_or_throw(env.truncate_file("file.bin", 0))
    assert get_or_throw(env.file_info("file.bin")).size == 0


@pytest.mark.parametrize("size", [-1, 1.5, float("nan"), float("inf"), 2**53, True])
def test_rejects_invalid_truncation_sizes(
    env: LocalExecutionEnv, root: Path, size: object
) -> None:
    get_or_throw(env.write_file("file.txt", "hello"))
    result = env.truncate_file("file.txt", size)  # type: ignore[arg-type]
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == ("invalid", str(root / "file.txt"))
    assert get_or_throw(env.read_text_file("file.txt")) == "hello"


def test_truncating_never_creates_a_missing_file(
    env: LocalExecutionEnv, root: Path
) -> None:
    result = env.truncate_file("missing.txt", 0)
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == (
        "not_found",
        str(root / "missing.txt"),
    )
    assert get_or_throw(env.exists("missing.txt")) is False


def test_flushes_existing_files_and_reports_missing_paths(
    env: LocalExecutionEnv, root: Path
) -> None:
    get_or_throw(env.write_file("file.txt", "durable"))
    get_or_throw(env.flush_file("file.txt"))
    assert get_or_throw(env.read_text_file("file.txt")) == "durable"
    result = env.flush_file("missing.txt")
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == (
        "not_found",
        str(root / "missing.txt"),
    )
    assert get_or_throw(env.exists("missing.txt")) is False
    get_or_throw(env.create_dir("dir"))
    assert error_code(env.flush_file("dir")) == "is_directory"


def test_flushes_a_directorys_names(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_or_throw(env.create_dir("dir"))
    get_or_throw(env.write_file("file.txt", "x"))
    os.mkfifo(root / "fifo")
    synced: list[tuple[int, int]] = []
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        info = os.fstat(fd)
        synced.append((info.st_dev, info.st_ino))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    get_or_throw(env.flush_dir("dir"))
    info = (root / "dir").stat()
    assert synced == [(info.st_dev, info.st_ino)]
    # A FIFO is refused at the open, which would otherwise wait for a writer.
    for name in ("file.txt", "fifo"):
        assert error_code(env.flush_dir(name)) == "not_directory"
    assert error_code(env.flush_dir("missing")) == "not_found"
    assert len(synced) == 1


def test_a_listing_skips_an_entry_removed_while_it_is_read(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a", "b", "c"):
        (root / name).write_text(name)
    listdir = os.listdir

    def racing(path: str) -> list[str]:
        names = listdir(path)
        (root / "b").unlink(missing_ok=True)
        return names

    monkeypatch.setattr(os, "listdir", racing)
    infos = get_or_throw(env.list_dir("."))
    assert sorted(info.name for info in infos) == ["a", "c"]


def test_flush_returns_sync_failures_and_always_closes(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_or_throw(env.write_file("file.txt", "durable"))
    synced: list[int] = []
    closed: list[int] = []
    real_close = os.close

    def failing_fsync(fd: int) -> None:
        synced.append(fd)
        raise OSError(errno.EIO, "Input/output error")

    def close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(os, "fsync", failing_fsync)
    monkeypatch.setattr(os, "close", close)
    result = env.flush_file("file.txt")
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == ("unknown", str(root / "file.txt"))
    assert synced and synced == closed


def test_writes_text_as_node_encodes_a_javascript_string(
    env: LocalExecutionEnv,
) -> None:
    pair = "😀"  # a high and a low surrogate: one character in JS
    get_or_throw(env.write_file("pair.txt", f"a{pair}b"))
    assert get_or_throw(env.read_binary_file("pair.txt")) == "a😀b".encode()
    get_or_throw(env.write_file("lone.txt", "a\ud800b"))
    assert get_or_throw(env.read_binary_file("lone.txt")) == b"a\xef\xbf\xbdb"
    get_or_throw(env.append_file("lone.txt", "\udc00"))
    assert (
        get_or_throw(env.read_binary_file("lone.txt")) == b"a\xef\xbf\xbdb\xef\xbf\xbd"
    )


def test_reads_text_as_node_decodes_it(env: LocalExecutionEnv, root: Path) -> None:
    (root / "bom.txt").write_bytes(b"\xef\xbb\xbfa\xe2\x82\nb")
    # Node's readFile(…, "utf8") keeps a leading U+FEFF and replaces bad bytes.
    assert get_or_throw(env.read_text_file("bom.txt")) == "﻿a�\nb"


def test_cleanup_is_best_effort(env: LocalExecutionEnv) -> None:
    env.cleanup()
    env.cleanup()


# NodeExecutionEnv text line reader


def _lines(env: LocalExecutionEnv, path: str) -> list[TextLine]:
    reader = get_or_throw(env.open_text_line_reader(path))
    try:
        lines: list[TextLine] = []
        while (line := get_or_throw(reader.read_line())) is not None:
            lines.append(line)
        assert get_or_throw(reader.read_line()) is None
        return lines
    finally:
        reader.close()


def test_reports_terminated_lines_and_keeps_carriage_returns(
    env: LocalExecutionEnv,
) -> None:
    get_or_throw(env.write_file("lines.txt", "one\r\n\ntwo\npartial"))
    assert _lines(env, "lines.txt") == [
        TextLine("one\r", True),
        TextLine("", True),
        TextLine("two", True),
        TextLine("partial", False),
    ]


def test_empty_file_and_lone_newline(env: LocalExecutionEnv) -> None:
    get_or_throw(env.write_file("empty.txt", ""))
    get_or_throw(env.write_file("newline.txt", "\n"))
    assert _lines(env, "empty.txt") == []
    assert _lines(env, "newline.txt") == [TextLine("", True)]


def test_decodes_characters_split_across_chunks_and_long_lines(
    env: LocalExecutionEnv,
) -> None:
    first = "a" * (64 * 1024 - 2) + "😀tail"
    second = "é" * 100_000
    get_or_throw(env.write_file("large.txt", f"{first}\n{second}"))
    assert _lines(env, "large.txt") == [TextLine(first, True), TextLine(second, False)]


def test_drops_only_a_leading_byte_order_mark(
    env: LocalExecutionEnv, root: Path
) -> None:
    (root / "bom.txt").write_bytes(b"\xef\xbb\xbfa\n\xef\xbb\xbfb")
    assert _lines(env, "bom.txt") == [TextLine("a", True), TextLine("﻿b", False)]


def test_a_cancelled_read_does_not_consume_its_bytes(
    env: LocalExecutionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_or_throw(env.write_file("lines.txt", "one\ntwo\n"))
    reader = get_or_throw(env.open_text_line_reader("lines.txt"))
    cancel = threading.Event()
    real = os.pread

    def pread(fd: int, length: int, offset: int) -> bytes:
        cancel.set()  # aborted while the read is pending
        return real(fd, length, offset)

    try:
        monkeypatch.setattr(os, "pread", pread)
        assert error_code(reader.read_line(cancel=cancel)) == "aborted"
        monkeypatch.undo()
        assert get_or_throw(reader.read_line()) == TextLine("one", True)
        assert get_or_throw(reader.read_line()) == TextLine("two", True)
        assert get_or_throw(reader.read_line()) is None
    finally:
        reader.close()


class _Work:
    copied = 0
    searched = 0


class _Tracked(str):
    """Decoded text that counts the characters copied and searched."""

    def __getitem__(self, key: SupportsIndex | slice) -> str:
        result = str.__getitem__(self, key)
        _Work.copied += len(result)
        return _Tracked(result)

    def __add__(self, other: str) -> str:
        result = str.__add__(self, other)
        _Work.copied += len(result)
        return _Tracked(result)

    def __radd__(self, other: str) -> str:
        result = str.__add__(other, self)
        _Work.copied += len(result)
        return _Tracked(result)

    def find(
        self,
        sub: str,
        start: SupportsIndex | None = None,
        end: SupportsIndex | None = None,
    ) -> int:
        result = str.find(self, sub, start, end)
        first = 0 if start is None else operator.index(start)
        last = len(self) if result == -1 else result + len(sub)
        _Work.searched += max(0, last - first)
        return result


class _TrackingDecoder(StreamDecoder):
    def decode(self, data: bytes | None = None) -> str:
        return _Tracked(super().decode(data))


def _read_tracked(
    env: LocalExecutionEnv, path: str, monkeypatch: pytest.MonkeyPatch
) -> list[TextLine]:
    monkeypatch.setattr(local, "StreamDecoder", _TrackingDecoder)
    _Work.copied = _Work.searched = 0
    lines = _lines(env, path)
    return [TextLine(str(line.text), line.terminated) for line in lines]


def test_reading_many_short_lines_copies_each_character_once(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Re-slicing the rest of a 64 KiB chunk for each 16-byte line copies
    # about 2000 times the file; consuming the chunk by offset copies it once.
    line = "x" * 15
    data = f"{line}\n".encode() * (16 * 1024)
    (root / "short.txt").write_bytes(data)
    lines = _read_tracked(env, "short.txt", monkeypatch)
    assert len(lines) == 16 * 1024
    assert set(lines) == {TextLine(line, True)}
    assert _Work.copied <= 2 * len(data)
    assert _Work.searched <= 2 * len(data)


def test_reading_a_line_over_many_chunks_copies_each_character_once(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A 1 MiB line in 4 KiB chunks: concatenating and searching the whole
    # buffer per chunk touches about 128 times the line.
    monkeypatch.setattr(local, "_LINE_CHUNK", 4 * 1024)
    text = "y" * (1024 * 1024)
    data = f"{text}\nend".encode()
    (root / "long.txt").write_bytes(data)
    lines = _read_tracked(env, "long.txt", monkeypatch)
    assert lines == [TextLine(text, True), TextLine("end", False)]
    assert _Work.copied <= 2 * len(data)
    assert _Work.searched <= 2 * len(data)


def test_a_cancelled_read_inside_a_long_line_keeps_its_start(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(local, "_LINE_CHUNK", 4)
    (root / "lines.txt").write_bytes(b"abcdefghij\nk")
    reader = get_or_throw(env.open_text_line_reader("lines.txt"))
    cancel = threading.Event()
    real = os.pread
    calls = 0

    def pread(fd: int, length: int, offset: int) -> bytes:
        nonlocal calls
        calls += 1
        if calls == 2:
            cancel.set()  # aborted in the second chunk of the first line
        return real(fd, length, offset)

    try:
        monkeypatch.setattr(os, "pread", pread)
        assert error_code(reader.read_line(cancel=cancel)) == "aborted"
        assert get_or_throw(reader.read_line()) == TextLine("abcdefghij", True)
        assert get_or_throw(reader.read_line()) == TextLine("k", False)
        assert get_or_throw(reader.read_line()) is None
    finally:
        reader.close()


def test_rejects_reads_after_close(env: LocalExecutionEnv, root: Path) -> None:
    get_or_throw(env.write_file("lines.txt", "one\n"))
    reader = get_or_throw(env.open_text_line_reader("lines.txt"))
    reader.close()
    reader.close()
    result = reader.read_line()
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == (
        "invalid",
        str(root / "lines.txt"),
    )


def test_reports_missing_files_when_opening_a_reader(
    env: LocalExecutionEnv, root: Path
) -> None:
    result = env.open_text_line_reader("missing.txt")
    assert isinstance(result, Err)
    assert (result.error.code, result.error.path) == (
        "not_found",
        str(root / "missing.txt"),
    )


# Directory reader cancellation


class _CancelAfter(threading.Event):
    """Set once ``is_set`` has been asked ``checks`` times."""

    def __init__(self, checks: int) -> None:
        super().__init__()
        self._left = checks

    def is_set(self) -> bool:
        if self._left == 0:
            return True
        self._left -= 1
        return False


def test_a_cancelled_directory_page_keeps_its_entries_for_a_retry(
    env: LocalExecutionEnv,
) -> None:
    names = [f"{index}.txt" for index in range(7)]
    for name in names:
        get_or_throw(env.write_file(f"dir/{name}", name))
    # One check before the page, then one before each entry it takes.
    for checks in range(1, 4):
        reader = get_or_throw(env.open_dir_reader("dir"))
        try:
            seen: list[str] = []
            # Cancelled part way through the first page.
            assert error_code(reader.next(3, cancel=_CancelAfter(checks))) == (
                "aborted"
            )
            for _ in range(10):
                page = get_or_throw(reader.next(3))
                assert len(page.entries) <= 3
                seen.extend(entry.name for entry in page.entries)
                if page.done:
                    break
            assert sorted(seen) == sorted(names), checks
        finally:
            reader.close()


def test_a_retry_with_a_smaller_page_keeps_the_rest(env: LocalExecutionEnv) -> None:
    names = [f"{index}.txt" for index in range(5)]
    for name in names:
        get_or_throw(env.write_file(f"dir/{name}", name))
    reader = get_or_throw(env.open_dir_reader("dir"))
    try:
        assert error_code(reader.next(5, cancel=_CancelAfter(5))) == "aborted"
        first = get_or_throw(reader.next(1))
        assert (len(first.entries), first.done) == (1, False)
        rest = get_or_throw(reader.next(10))
        assert rest.done
        seen = [entry.name for entry in (*first.entries, *rest.entries)]
        assert sorted(seen) == sorted(names)
    finally:
        reader.close()
