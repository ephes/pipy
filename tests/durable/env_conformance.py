"""Pi durable 1.5.0 ``createEnvConformance`` cases, ported (DE32b).

Runner-independent cases every execution environment must pass. A case
takes a fresh environment whose ``cwd`` is an empty writable directory and
the :class:`ConformanceOptions` of the adapter. DE32b1 ports the file and
reader cases, DE32b3 the shell cases, DE32b5 the watch cases and DE32b6
the listing cases (:func:`list_cases`). Case names are Pi's. A watch case
waits up to ``WATCH_WAIT`` seconds per step for a change (Pi waits three;
the extra room is for loaded test machines), so the adapter under test
should poll well below a second.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    Ok,
    get_or_throw,
)
from pipy_harness.native.durable.env.types import (
    ExecutionEnv,
    FileChange,
    FileInfo,
    FileSystem,
    PathsChange,
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputWindow,
    WatchExclude,
    WatchTarget,
)

WATCH_WAIT = 6.0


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


# Watches (Pi: the ``watchCase`` cases and ``watching``).


def covers(change: FileChange, path: str) -> bool:
    """Whether a change reports ``path``: an overflow, or a reported path at
    or above it."""

    if change.kind == "overflow":
        return True
    if not isinstance(change, PathsChange):
        return False
    return any(
        path == reported or path.startswith(reported + "/") for reported in change.paths
    )


class Watching:
    """Changes reported to one watch, with Pi's ``expectChange``."""

    def __init__(self, env: FileSystem) -> None:
        self.env = env
        self.changes: list[FileChange] = []
        self._lock = threading.Lock()

    def record(self, change: FileChange) -> None:
        with self._lock:
            self.changes.append(change)

    def snapshot(self) -> list[FileChange]:
        with self._lock:
            return list(self.changes)

    def absolute(self, path: str) -> str:
        return get_or_throw(self.env.absolute_path(path))

    def expect_change(self, path: str, change: Callable[[], None]) -> None:
        """Run ``change``, then wait for a later change reporting ``path``."""

        target = self.absolute(path)
        start = len(self.snapshot())
        change()
        deadline = time.monotonic() + WATCH_WAIT
        while not any(covers(entry, target) for entry in self.snapshot()[start:]):
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"No change reported {target}; got {self.snapshot()[start:]}"
                )
            time.sleep(0.02)


@contextmanager
def watching(env: FileSystem, targets: Sequence[WatchTarget]) -> Iterator[Watching]:
    state = Watching(env)
    watcher = get_or_throw(env.watch(targets, state.record))
    try:
        yield state
    finally:
        watcher.stop()


def watch_reports_a_missing_files_lifecycle(
    env: FileSystem, _: ConformanceOptions
) -> None:
    with watching(env, [WatchTarget("AGENTS.md")]) as w:
        w.expect_change(
            "AGENTS.md", lambda: get_or_throw(env.write_file("AGENTS.md", "one"))
        )
        w.expect_change(
            "AGENTS.md", lambda: get_or_throw(env.write_file("AGENTS.md", "two!"))
        )

        # Editors replace a file by renaming a new one over it.
        def replace() -> None:
            get_or_throw(env.write_file("AGENTS.md.tmp", "three"))
            get_or_throw(env.rename_file("AGENTS.md.tmp", "AGENTS.md"))

        w.expect_change("AGENTS.md", replace)
        w.expect_change(
            "AGENTS.md", lambda: get_or_throw(env.write_file("AGENTS.md", "four"))
        )
        w.expect_change("AGENTS.md", lambda: get_or_throw(env.remove("AGENTS.md")))


def watch_reports_a_missing_target_whose_ancestors_are_created(
    env: FileSystem, _: ConformanceOptions
) -> None:
    with watching(env, [WatchTarget("a/b/c/AGENTS.md")]) as w:
        w.expect_change(
            "a/b/c/AGENTS.md",
            lambda: get_or_throw(env.write_file("a/b/c/AGENTS.md", "x")),
        )


def watch_follows_directories_created_with_their_contents(
    env: FileSystem, _: ConformanceOptions
) -> None:
    get_or_throw(env.create_dir("skills"))
    with watching(env, [WatchTarget("skills", recursive=True)]) as w:
        # Written before any watcher on the new directories can exist.
        w.expect_change(
            "skills/a/b/SKILL.md",
            lambda: get_or_throw(env.write_file("skills/a/b/SKILL.md", "one")),
        )
        w.expect_change(
            "skills/a/b/SKILL.md",
            lambda: get_or_throw(env.write_file("skills/a/b/SKILL.md", "two!")),
        )
        w.expect_change(
            "skills/a/b/c/SKILL.md",
            lambda: get_or_throw(env.write_file("skills/a/b/c/SKILL.md", "deeper")),
        )


def watch_keeps_watching_a_path_whose_parent_is_renamed(
    env: FileSystem, _: ConformanceOptions
) -> None:
    get_or_throw(env.write_file("proj/.pi/skills/x.md", "x"))
    with watching(env, [WatchTarget("proj/.pi/skills", recursive=True)]) as w:
        w.expect_change(
            "proj/.pi/skills",
            lambda: get_or_throw(env.rename_file("proj/.pi", "proj/old")),
        )
        w.expect_change(
            "proj/.pi/skills/y.md",
            lambda: get_or_throw(env.write_file("proj/.pi/skills/y.md", "y")),
        )
        w.expect_change(
            "proj/.pi/skills/y.md",
            lambda: get_or_throw(env.write_file("proj/.pi/skills/y.md", "yy")),
        )


def watch_skips_excluded_entries(env: FileSystem, _: ConformanceOptions) -> None:
    get_or_throw(env.create_dir("skills"))
    targets = [
        WatchTarget(
            "skills",
            recursive=True,
            exclude=WatchExclude(hidden=True, names=("node_modules",)),
        )
    ]
    with watching(env, targets) as w:
        get_or_throw(env.write_file("skills/node_modules/dep/SKILL.md", "dep"))
        get_or_throw(env.write_file("skills/.SKILL.md.tmp", "draft"))
        w.expect_change(
            "skills/SKILL.md",
            lambda: get_or_throw(
                env.rename_file("skills/.SKILL.md.tmp", "skills/SKILL.md")
            ),
        )
        hidden = [w.absolute("skills/node_modules"), w.absolute("skills/.SKILL.md.tmp")]
        for change in w.snapshot():
            if isinstance(change, PathsChange):
                for path in change.paths:
                    assert not any(path.startswith(excluded) for excluded in hidden), (
                        path
                    )


def watch_keeps_recursive_coverage_where_targets_overlap(
    env: FileSystem, _: ConformanceOptions
) -> None:
    get_or_throw(env.write_file("skills/a/one.md", "one"))
    targets = [WatchTarget("skills"), WatchTarget("skills", recursive=True)]
    with watching(env, targets) as w:
        w.expect_change(
            "skills/a/two.md",
            lambda: get_or_throw(env.write_file("skills/a/two.md", "two")),
        )


def watch_follows_a_directory_replaced_at_the_same_path(
    env: FileSystem, _: ConformanceOptions
) -> None:
    get_or_throw(env.write_file("skills/a/x.md", "x"))
    with watching(env, [WatchTarget("skills", recursive=True)]) as w:

        def replace() -> None:
            get_or_throw(env.rename_file("skills/a", "skills-old"))
            get_or_throw(env.create_dir("skills/a"))

        w.expect_change("skills/a", replace)
        w.expect_change(
            "skills/a/y.md", lambda: get_or_throw(env.write_file("skills/a/y.md", "y"))
        )
        w.expect_change(
            "skills/a/y.md", lambda: get_or_throw(env.write_file("skills/a/y.md", "yy"))
        )


def watch_stops_reporting_once_stopped(env: FileSystem, _: ConformanceOptions) -> None:
    changes: list[FileChange] = []
    watcher = get_or_throw(env.watch([WatchTarget("file.txt")], changes.append))
    assert watcher.mode in ("native", "polling")
    watcher.stop()
    watcher.stop()
    get_or_throw(env.write_file("file.txt", "x"))
    time.sleep(0.3)
    assert changes == []


def watch_reports_changes_to_a_linked_file(
    env: FileSystem, options: ConformanceOptions
) -> None:
    assert options.symlink is not None
    get_or_throw(env.write_file("data/real.md", "one"))
    get_or_throw(env.create_dir("config"))
    options.symlink(env, "../data/real.md", "config/AGENTS.md")
    with watching(env, [WatchTarget("config/AGENTS.md")]) as w:
        w.expect_change(
            "config/AGENTS.md",
            lambda: get_or_throw(env.write_file("data/real.md", "two!")),
        )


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
    "watch reports a missing file's creation, changes, replacement and removal": (
        watch_reports_a_missing_files_lifecycle
    ),
    "watch reports a missing target whose ancestors are created": (
        watch_reports_a_missing_target_whose_ancestors_are_created
    ),
    "watch follows directories created together with their contents": (
        watch_follows_directories_created_with_their_contents
    ),
    "watch keeps watching a path whose parent is renamed and recreated": (
        watch_keeps_watching_a_path_whose_parent_is_renamed
    ),
    "watch skips excluded entries and reports a rename out of them": (
        watch_skips_excluded_entries
    ),
    "watch keeps recursive coverage where a non-recursive target overlaps": (
        watch_keeps_recursive_coverage_where_targets_overlap
    ),
    "watch follows a directory replaced at the same path": (
        watch_follows_a_directory_replaced_at_the_same_path
    ),
    "watch stops reporting once stopped": watch_stops_reporting_once_stopped,
}

SYMLINK_CASES: dict[str, Case] = {
    "binary reader follows symlinks unless noFollow refuses the final one": (
        binary_reader_follows_symlinks
    ),
    "watch reports changes to the file a watched symbolic link points to": (
        watch_reports_changes_to_a_linked_file
    ),
}


def cases(options: ConformanceOptions) -> dict[str, Case]:
    """The cases that apply to an adapter with ``options``."""

    selected = dict(CASES)
    if options.symlink is not None:
        selected.update(SYMLINK_CASES)
    return selected


# DE32b6: Pi's listing cases (``options.listFiles``), run by
# ``test_env_list_files`` on both adapters.


def listed(env: FileSystem, path: str, **options: Any) -> tuple[list[str], bool]:
    """A listing as ``<kind letter> <path>`` lines, with its truncation."""

    listing = get_or_throw(env.list_files(path, **options))
    letter = {"file": "f", "directory": "d", "symlink": "l"}
    return (
        [f"{letter[entry.kind]} {entry.path}" for entry in listing.entries],
        listing.truncated,
    )


def _write_all(env: FileSystem, files: Sequence[str]) -> None:
    for file in files:
        get_or_throw(env.write_file(file, ""))


def list_files_depth_first(env: FileSystem, _: ConformanceOptions) -> None:
    _write_all(env, ["b.txt", "a/z.txt", "a/b/c.txt", ".hidden/x", "A.txt"])
    get_or_throw(env.create_dir("empty"))
    assert listed(env, ".") == (
        [
            "d .hidden",
            "f .hidden/x",
            "f A.txt",
            "d a",
            "d a/b",
            "f a/b/c.txt",
            "f a/z.txt",
            "f b.txt",
            "d empty",
        ],
        False,
    )
    assert listed(env, ".", hidden=False)[0] == [
        "f A.txt",
        "d a",
        "d a/b",
        "f a/b/c.txt",
        "f a/z.txt",
        "f b.txt",
        "d empty",
    ]
    expected = (["d b", "f b/c.txt", "f z.txt"], False)
    assert listed(env, "a") == expected
    assert listed(env, get_or_throw(env.absolute_path("a"))) == expected
    assert listed(env, "empty") == ([], False)


def list_files_skips_ignored(env: FileSystem, _: ConformanceOptions) -> None:
    _write_all(
        env,
        ["keep.txt", "out/x.js", "sub/keep.txt", "sub/drop.log", "node_modules/m/i.js"],
    )
    get_or_throw(env.write_file(".gitignore", "out/\n*.log\n"))
    get_or_throw(env.write_file("sub/.gitignore", "!keep.txt\n"))
    # Not a work tree yet: `.gitignore` files have no effect.
    assert "f out/x.js" in listed(env, ".")[0]
    get_or_throw(env.write_file(".git/HEAD", "ref: refs/heads/main\n"))
    get_or_throw(env.write_file(".git/info/exclude", "keep.txt\n"))
    assert listed(env, ".", exclude=["node_modules"])[0] == [
        "f .gitignore",
        "d sub",
        "f sub/.gitignore",
        "f sub/keep.txt",
    ]
    # A directory inside the work tree applies its parents' rules.
    assert listed(env, "sub")[0] == ["f .gitignore", "f keep.txt"]
    every = listed(env, ".", gitignore=False)[0]
    assert "f out/x.js" in every
    assert "f node_modules/m/i.js" in every
    assert "f keep.txt" in every
    assert not any(".git/" in entry or entry == "d .git" for entry in every)


def list_files_bounds(env: FileSystem, _: ConformanceOptions) -> None:
    _write_all(env, ["a", "b", "c"])
    assert listed(env, ".", max_entries=2) == (["f a", "f b"], True)
    assert listed(env, ".", max_entries=3) == (["f a", "f b", "f c"], False)
    # Each entry counts its path plus two bytes.
    assert listed(env, ".", max_bytes=6) == (["f a", "f b"], True)
    assert listed(env, ".", max_entries=0) == ([], True)
    assert error_code(env.list_files(".", max_entries=-1)) == "invalid"
    assert error_code(env.list_files(".", timeout_ms=1.5)) == "invalid"  # type: ignore[arg-type]


def list_files_failures(env: FileSystem, _: ConformanceOptions) -> None:
    get_or_throw(env.write_file("file.txt", ""))
    assert error_code(env.list_files("missing")) == "not_found"
    assert error_code(env.list_files("file.txt")) == "not_directory"
    assert error_code(env.list_files(".", cancel=aborted())) == "aborted"


def list_files_symlinks(env: FileSystem, options: ConformanceOptions) -> None:
    assert options.symlink is not None
    get_or_throw(env.write_file("dir/inner.txt", ""))
    options.symlink(env, "dir", "link")
    options.symlink(env, "missing", "dangling")
    options.symlink(env, "..", "dir/loop")
    assert listed(env, ".")[0] == [
        "l dangling",
        "d dir",
        "f dir/inner.txt",
        "l dir/loop",
        "l link",
    ]
    # The listed directory itself may be a link.
    assert listed(env, "link")[0] == ["f inner.txt", "l loop"]


LIST_CASES: dict[str, Case] = {
    "listFiles lists files and directories depth first in name order": (
        list_files_depth_first
    ),
    "listFiles skips what git ignores in work trees, .git, and excluded names": (
        list_files_skips_ignored
    ),
    "listFiles stops at its bounds and reports truncated": list_files_bounds,
    "listFiles fails on missing directories, files, and aborts": list_files_failures,
}

LIST_SYMLINK_CASES: dict[str, Case] = {
    "listFiles lists symbolic links without following them": list_files_symlinks,
}


def list_cases(options: ConformanceOptions) -> dict[str, Case]:
    """The listing cases (Pi ``listFiles: true``) for an adapter with
    ``options``."""

    selected = dict(LIST_CASES)
    if options.symlink is not None:
        selected.update(LIST_SYMLINK_CASES)
    return selected
