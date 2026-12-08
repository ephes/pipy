"""Pi durable 1.5.0 ``createEnvConformance`` cases, ported (DE32b).

Runner-independent cases every execution environment must pass. A case
takes a fresh environment whose ``cwd`` is an empty writable directory and
the :class:`ConformanceOptions` of the adapter. DE32b1 ports the file and
reader cases, DE32b3 the shell cases; the watch and listing cases follow
with DE32b5 and DE32b6. Case names are Pi's.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    Ok,
    get_or_throw,
)
from pipy_harness.native.durable.env.types import (
    ExecutionEnv,
    FileInfo,
    FileSystem,
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputWindow,
)


@dataclass(frozen=True)
class ConformanceOptions:
    """What a case needs from its adapter beyond the environment."""

    # Create a symbolic link ``link`` to ``target`` (both relative to cwd);
    # ``None`` skips the symlink cases (Pi ``symlinks: false``).
    symlink: Callable[[FileSystem, str, str], None] | None = None
    # The shell argv prefix the exec cases run scripts with (Pi ``shell``).
    shell: tuple[str, ...] = ("sh", "-c")


Case = Callable[[ExecutionEnv, ConformanceOptions], None]


def aborted() -> threading.Event:
    event = threading.Event()
    event.set()
    return event


def error_code(result: Ok[object] | Err[Exception]) -> str | None:
    if isinstance(result, Ok):
        return None
    return getattr(result.error, "code", None)


def _decode(data: bytes, *, ignore_bom: bool = False) -> str:
    text = data.decode("utf-8", "replace")
    if not ignore_bom and text.startswith("﻿"):
        return text[1:]
    return text


def binary_reader_reads_byte_ranges(env: FileSystem, _: ConformanceOptions) -> None:
    get_or_throw(env.write_file("data.txt", "hello world"))
    reader = get_or_throw(env.open_binary_reader("data.txt"))
    info = get_or_throw(reader.info())
    assert (info.name, info.kind, info.size) == ("data.txt", "file", 11)
    assert get_or_throw(reader.read(0, 5)) == b"hello"
    assert get_or_throw(reader.read(6, 100)) == b"world"
    assert get_or_throw(reader.read(11, 4)) == b""
    assert get_or_throw(reader.read(50, 1)) == b""
    assert get_or_throw(reader.read(3, 0)) == b""
    assert error_code(reader.read(-1, 1)) == "invalid"
    assert error_code(reader.read(0, 1.5)) == "invalid"  # type: ignore[arg-type]
    assert error_code(reader.read(0, True)) == "invalid"
    assert error_code(reader.read(0, 1, cancel=aborted())) == "aborted"
    reader.close()
    reader.close()
    assert error_code(reader.read(0, 1)) == "invalid"
    assert error_code(reader.info()) == "invalid"


def binary_reader_scans_lines(env: FileSystem, _: ConformanceOptions) -> None:
    # A byte-order mark, an invalid sequence before a newline, an empty line,
    # a later U+FEFF, and no final newline.
    data = bytes(
        [0xEF, 0xBB, 0xBF, 0x61, 0x0A, 0xE2, 0x82, 0x0A, 0x0A]
        + [0xEF, 0xBB, 0xBF, 0x62, 0x0A, 0xC3, 0xA9]
    )
    get_or_throw(env.write_file("lines.txt", data))
    lines = _decode(data).split("\n")
    reader = get_or_throw(env.open_binary_reader("lines.txt"))
    try:
        for start_line, end_line in [
            (0, None),
            (0, 1),
            (1, 3),
            (2, 3),
            (3, None),
            (4, 9),
        ]:
            scan = get_or_throw(reader.scan_lines(start_line, end_line))
            selected = lines[start_line:end_line]

            def text(start: int, end: int) -> str:
                return _decode(data[start:end], ignore_bom=start > 0)

            assert scan.newlines == len(lines) - 1
            assert text(scan.start, scan.end) == "\n".join(selected)
            assert scan.selected_bytes == len("\n".join(selected).encode())
            assert text(scan.start, scan.first_line_end) == lines[start_line]
            assert scan.first_line_bytes == len(lines[start_line].encode())
        past = get_or_throw(reader.scan_lines(9))
        assert (past.start, past.end, past.selected_bytes) == (len(data), len(data), 0)
        assert error_code(reader.scan_lines(2, 2)) == "invalid"
    finally:
        reader.close()


def binary_reader_keeps_reading_after_rename(
    env: FileSystem, _: ConformanceOptions
) -> None:
    get_or_throw(env.write_file("a.txt", "one"))
    reader = get_or_throw(env.open_binary_reader("a.txt"))
    try:
        get_or_throw(env.rename_file("a.txt", "b.txt"))
        get_or_throw(env.write_file("a.txt", "two"))
        assert get_or_throw(reader.read(0, 10)) == b"one"
    finally:
        reader.close()


def binary_reader_refuses(env: FileSystem, _: ConformanceOptions) -> None:
    get_or_throw(env.create_dir("dir"))
    get_or_throw(env.write_file("file.txt", "x"))
    assert error_code(env.open_binary_reader("dir")) == "is_directory"
    assert error_code(env.open_binary_reader("missing.txt")) == "not_found"
    assert error_code(env.open_binary_reader("file.txt", cancel=aborted())) == "aborted"


def _read_all(
    env: FileSystem, path: str, max_entries: int
) -> tuple[list[list[FileInfo]], bool]:
    reader = get_or_throw(env.open_dir_reader(path))
    pages: list[list[FileInfo]] = []
    try:
        for _ in range(1000):
            page = get_or_throw(reader.next(max_entries))
            pages.append(list(page.entries))
            if page.done:
                return pages, True
        return pages, False
    finally:
        reader.close()


def dir_reader_pages_every_entry(env: FileSystem, _: ConformanceOptions) -> None:
    names = ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt"]
    for name in names:
        get_or_throw(env.write_file(name, name))
    get_or_throw(env.create_dir("sub"))
    pages, done = _read_all(env, ".", 2)
    assert done
    assert all(len(page) <= 2 for page in pages)
    entries = [entry for page in pages for entry in page]
    assert sorted(entry.name for entry in entries) == sorted([*names, "sub"])
    by_name = {entry.name: entry for entry in entries}
    assert by_name["sub"].kind == "directory"
    assert (by_name["a.txt"].kind, by_name["a.txt"].size) == ("file", 5)


def dir_reader_reports_the_end(env: FileSystem, _: ConformanceOptions) -> None:
    get_or_throw(env.create_dir("empty"))
    reader = get_or_throw(env.open_dir_reader("empty"))
    first = get_or_throw(reader.next(10))
    assert (first.entries, first.done) == ((), True)
    again = get_or_throw(reader.next(10))
    assert (again.entries, again.done) == ((), True)
    assert error_code(reader.next(0)) == "invalid"
    assert error_code(reader.next(1, cancel=aborted())) == "aborted"
    reader.close()
    reader.close()
    assert error_code(reader.next(1)) == "invalid"


def dir_reader_refuses(env: FileSystem, _: ConformanceOptions) -> None:
    get_or_throw(env.write_file("file.txt", "x"))
    assert error_code(env.open_dir_reader("missing")) == "not_found"
    assert error_code(env.open_dir_reader("file.txt")) == "not_directory"
    assert error_code(env.open_dir_reader(".", cancel=aborted())) == "aborted"


def dir_reader_skips_removed_entries(
    env: FileSystem, options: ConformanceOptions
) -> None:
    get_or_throw(env.create_dir("dir"))
    for name in ["x", "y", "z"]:
        get_or_throw(env.write_file(f"dir/{name}", name))
    reader = get_or_throw(env.open_dir_reader("dir"))
    try:
        for name in ["x", "y", "z"]:
            get_or_throw(env.remove(f"dir/{name}"))
        entries: list[FileInfo] = []
        for _ in range(10):
            page = get_or_throw(reader.next(10))
            entries.extend(page.entries)
            if page.done:
                break
        assert entries == []
    finally:
        reader.close()


def binary_reader_follows_symlinks(
    env: FileSystem, options: ConformanceOptions
) -> None:
    assert options.symlink is not None
    get_or_throw(env.write_file("target.txt", "target"))
    get_or_throw(env.create_dir("sub"))
    get_or_throw(env.write_file("sub/inner.txt", "inner"))
    options.symlink(env, "target.txt", "link.txt")
    options.symlink(env, "sub", "dirlink")

    followed = get_or_throw(env.open_binary_reader("link.txt"))
    assert get_or_throw(followed.read(0, 10)) == b"target"
    followed.close()

    assert error_code(env.open_binary_reader("link.txt", no_follow=True)) == "invalid"

    # Only the final component is refused; earlier symlinked directories resolve.
    inner = get_or_throw(env.open_binary_reader("dirlink/inner.txt", no_follow=True))
    assert get_or_throw(inner.read(0, 10)) == b"inner"
    inner.close()


@dataclass
class Collected:
    result: Ok[ShellExecResult] | Err[ExecutionError]
    stdout: str
    stderr: str


def exec_collect(
    env: ExecutionEnv, command: str | Sequence[str], cwd: str | None = None
) -> Collected:
    output = {"stdout": "", "stderr": ""}

    def on_output(text: str, info: ShellOutputInfo) -> None:
        output[info.stream] += text

    result = env.exec(command, cwd=cwd, on_output=on_output)
    return Collected(result, output["stdout"], output["stderr"])


def argv_exec_passes_arguments(env: ExecutionEnv, options: ConformanceOptions) -> None:
    hostile = "it's $(touch pwned) `touch pwned` *; touch pwned"
    collected = exec_collect(
        env, [*options.shell, 'printf "%s|%s" "$1" "$2"', "argv0", hostile, "a b"]
    )
    assert get_or_throw(collected.result).exit_code == 0
    assert collected.stdout == f"{hostile}|a b"
    assert get_or_throw(env.exists("pwned")) is False


def exec_reports_streams(env: ExecutionEnv, options: ConformanceOptions) -> None:
    script = "printf out; printf err >&2; printf more"
    argv = exec_collect(env, [*options.shell, script])
    assert get_or_throw(argv.result).exit_code == 0
    assert (argv.stdout, argv.stderr) == ("outmore", "err")
    string = exec_collect(env, script)
    assert get_or_throw(string.result).exit_code == 0
    assert (string.stdout, string.stderr) == ("outmore", "err")


def argv_exec_honors_cwd(env: ExecutionEnv, options: ConformanceOptions) -> None:
    get_or_throw(env.create_dir("sub"))
    made = exec_collect(env, [*options.shell, "printf x > made.txt; exit 3"], "sub")
    assert get_or_throw(made.result).exit_code == 3
    assert get_or_throw(env.read_text_file("sub/made.txt")) == "x"


def argv_exec_spawn_errors(env: ExecutionEnv, _: ConformanceOptions) -> None:
    assert error_code(env.exec(["pi-durable-conformance-missing-program"])) == (
        "spawn_error"
    )
    assert error_code(env.exec([])) == "spawn_error"


def windowed_exec_keeps_the_tail(
    env: ExecutionEnv, options: ConformanceOptions
) -> None:
    lines = 2000
    window = ShellOutputWindow(
        max_bytes=200, max_lines=5, min_interval_ms=0, bytes_per_second=1_000_000_000
    )
    counted = {"bytes": 0, "newlines": 0}
    tail = [""]

    def on_output(text: str, info: ShellOutputInfo) -> None:
        if info.skipped is not None:
            counted["bytes"] += info.skipped.bytes
            counted["newlines"] += info.skipped.newlines
            after = len(text.encode())
            assert after > window.max_bytes or text.count("\n") > window.max_lines, (
                "a skip is followed by more than the window"
            )
            tail[0] = ""
        counted["bytes"] += len(text.encode())
        counted["newlines"] += text.count("\n")
        tail[0] += text

    result = env.exec(
        [
            *options.shell,
            f"i=0; while [ $i -lt {lines} ]; do echo line-$i; i=$((i+1)); done",
        ],
        window=window,
        on_output=on_output,
    )
    assert get_or_throw(result).exit_code == 0
    expected = [f"line-{index}\n" for index in range(lines)]
    assert counted["bytes"] == len("".join(expected))
    assert counted["newlines"] == lines
    assert tail[0].endswith("".join(expected[-window.max_lines :]))


def argv_exec_timeout_and_abort(env: ExecutionEnv, options: ConformanceOptions) -> None:
    assert error_code(env.exec([*options.shell, "sleep 2"], timeout=0.1)) == "timeout"
    cancel = threading.Event()
    timer = threading.Timer(0.1, cancel.set)
    timer.start()
    try:
        assert error_code(env.exec([*options.shell, "sleep 2"], cancel=cancel)) == (
            "aborted"
        )
    finally:
        timer.cancel()


CASES: dict[str, Case] = {
    "binary reader reads byte ranges of the opened file": binary_reader_reads_byte_ranges,
    "binary reader scans lines like decoding the whole file": binary_reader_scans_lines,
    "binary reader keeps reading the file it opened after a rename": (
        binary_reader_keeps_reading_after_rename
    ),
    "binary reader refuses directories, missing files and aborted opens": binary_reader_refuses,
    "directory reader pages every entry exactly once": dir_reader_pages_every_entry,
    "directory reader reports the end and refuses use after close": dir_reader_reports_the_end,
    "directory reader refuses missing paths and files": dir_reader_refuses,
    "directory reader skips entries removed during enumeration": dir_reader_skips_removed_entries,
    "argv exec passes arguments to the program without shell parsing": (
        argv_exec_passes_arguments
    ),
    "exec reports the stream of every chunk in both forms": exec_reports_streams,
    "argv exec honors cwd and exit codes": argv_exec_honors_cwd,
    "argv exec reports missing programs and empty argv as spawn errors": (
        argv_exec_spawn_errors
    ),
    "windowed exec keeps the exact tail and counts what it skips": (
        windowed_exec_keeps_the_tail
    ),
    "argv exec distinguishes timeout from abort": argv_exec_timeout_and_abort,
}

SYMLINK_CASES: dict[str, Case] = {
    "binary reader follows symlinks unless noFollow refuses the final one": (
        binary_reader_follows_symlinks
    ),
}


def cases(options: ConformanceOptions) -> dict[str, Case]:
    """The cases that apply to an adapter with ``options``."""

    selected = dict(CASES)
    if options.symlink is not None:
        selected.update(SYMLINK_CASES)
    return selected
