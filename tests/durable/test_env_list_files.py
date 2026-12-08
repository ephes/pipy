"""DE32b6: bounded listing on both adapters (Pi v1.5.0).

Pi: ``env/index.ts`` (``FileSystem.listFiles``, ``ListFilesOptions``,
``FileListing``), ``testing/env-conformance.ts`` (the ``listFiles`` cases),
and the implementation every Pi environment lists through, the pi-env
daemon's ``daemon/src/list.rs`` (the ``ignore`` crate's walk) with its
client ``env/src/list-files.ts`` (option validation, abort). The listing
cases run on :class:`LocalExecutionEnv` and on the fake remote; the native
rules below pin what the cases leave open, and a durable call lists
through its environment on Memory and SQLite.
"""

from __future__ import annotations

import os
import stat
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from env_conformance import ConformanceOptions, aborted, error_code, list_cases, listed
from test_env_call import Probe, Rig, Store, results
from test_tool_boundaries import isolated

from pipy_harness.native.durable.call_env import require_env
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env import list_files
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.remote import FakeRemote
from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.env.types import (
    ExecutionEnv,
    FileListEntry,
    FileListing,
    FileSystem,
)
from pipy_harness.native.tools.base import ToolExecutionResult


def _symlink(env: FileSystem, target: str, link: str) -> None:
    os.symlink(target, os.path.join(env.cwd, link))


OPTIONS = ConformanceOptions(symlink=_symlink)
ADAPTERS = ("local", "remote")


def _no_global_excludes(patch: pytest.MonkeyPatch, home: Path) -> None:
    """No global git excludes file: the walk reads ``HOME`` and
    ``XDG_CONFIG_HOME`` (the remote at its start)."""

    patch.setenv("HOME", str(home))
    patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))


@pytest.fixture(scope="module")
def remote(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeRemote]:
    home = tmp_path_factory.mktemp("remote-home")
    with pytest.MonkeyPatch.context() as patch:
        _no_global_excludes(patch, home)
        server = FakeRemote.start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _no_global_excludes(monkeypatch, tmp_path / "home")
    path = tmp_path / "cwd"
    path.mkdir()
    return path.resolve()


@pytest.fixture(params=ADAPTERS)
def env(request: pytest.FixtureRequest, root: Path) -> Iterator[ExecutionEnv]:
    if request.param == "local":
        yield LocalExecutionEnv(cwd=str(root))
        return
    remote: FakeRemote = request.getfixturevalue("remote")
    environment = remote.env(cwd=str(root))
    try:
        yield environment
    finally:
        environment.cleanup()


@pytest.fixture
def local_env(root: Path) -> LocalExecutionEnv:
    return LocalExecutionEnv(cwd=str(root))


def _tree(root: Path, *files: str) -> None:
    for file in files:
        path = root / file
        if file.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")


def _repo(root: Path) -> None:
    _tree(root, ".git/HEAD")


@pytest.mark.parametrize("name", sorted(list_cases(OPTIONS)))
def test_conformance(name: str, env: ExecutionEnv) -> None:
    list_cases(OPTIONS)[name](env, OPTIONS)


# -- values and options ---------------------------------------------------------


def test_a_listing_is_a_value(env: FileSystem, root: Path) -> None:
    _tree(root, "a/b.txt")
    listing = get_or_throw(env.list_files("."))
    assert listing == FileListing(
        (FileListEntry("a", "directory"), FileListEntry("a/b.txt", "file")), False
    )


@pytest.mark.parametrize("key", ["max_entries", "max_bytes", "timeout_ms"])
@pytest.mark.parametrize(
    "value", [-1, 1.5, 2.0, float("nan"), float("inf"), 2**53, True, "1"]
)
def test_bounds_must_be_non_negative_safe_integers(
    env: FileSystem, root: Path, key: str, value: object
) -> None:
    """Pi ``list-files.ts``: every bound is a non-negative safe integer,
    checked before the abort and before anything is listed; the error names
    the listed directory."""
    result = env.list_files(".", **{key: value}, cancel=aborted())  # type: ignore[arg-type]
    assert error_code(result) == "invalid"
    assert result.error.path == str(root)  # type: ignore[union-attr]
    assert key in result.error.message  # type: ignore[union-attr]


def test_the_largest_bounds_are_accepted(env: FileSystem, root: Path) -> None:
    _tree(root, "a")
    largest = 2**53 - 1
    assert listed(
        env, ".", max_entries=largest, max_bytes=largest, timeout_ms=largest
    ) == (["f a"], False)
    assert listed(env, ".", max_entries=None, max_bytes=None, timeout_ms=None) == (
        ["f a"],
        False,
    )


@pytest.mark.parametrize("exclude", ["node_modules", ["ok", 3], [b"x"], 7])
def test_exclude_must_be_a_list_of_names(env: FileSystem, exclude: object) -> None:
    assert error_code(env.list_files(".", exclude=exclude)) == "invalid"  # type: ignore[arg-type]


def test_the_defaults_are_pis() -> None:
    assert list_files.DEFAULT_MAX_ENTRIES == 50_000
    assert list_files.DEFAULT_MAX_BYTES == 4 * 1024 * 1024
    assert list_files.DEFAULT_TIMEOUT_MS == 10_000
    # The daemon's frame payload: 16 MiB less 64 KiB ("at most 15.9 MiB").
    assert list_files.MAX_BYTES == 16 * 1024 * 1024 - 64 * 1024


def test_max_bytes_counts_utf8_bytes_of_the_relative_path(
    env: FileSystem, root: Path
) -> None:
    _tree(root, "ä/ö")
    # "ä" is 2 bytes (+2), "ä/ö" 5 bytes (+2).
    assert listed(env, ".", max_bytes=4) == (["d ä"], True)
    assert listed(env, ".", max_bytes=10) == (["d ä"], True)
    assert listed(env, ".", max_bytes=11) == (["d ä", "f ä/ö"], False)


def test_a_zero_timeout_truncates_before_the_first_entry(
    env: FileSystem, root: Path
) -> None:
    _tree(root, "a")
    assert listed(env, ".", timeout_ms=0) == ([], True)
    # An empty directory has no entry to stop at.
    _tree(root, "empty/")
    assert listed(env, "empty", timeout_ms=0) == ([], False)


def test_a_timeout_ends_a_slow_listing(
    local_env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(root, "a", "b", "c")
    # The clock is read at the start and before each entry is added.
    clock = iter([0, 0, 5_000_000, 10_000_001])
    monkeypatch.setattr(list_files, "_clock", lambda: next(clock))
    assert listed(local_env, ".", timeout_ms=10) == (["f a", "f b"], True)


# -- order, kinds, names ----------------------------------------------------------


def test_siblings_are_in_byte_order(env: FileSystem, root: Path) -> None:
    # No two names differ only in case (case-insensitive file systems).
    _tree(root, "c", "B", "_", "a/", "a/x", "ä", "Z", "a.b")
    assert listed(env, ".")[0] == [
        "f B",
        "f Z",
        "f _",
        "d a",
        "f a/x",
        "f a.b",
        "f c",
        "f ä",
    ]


def test_other_kinds_are_not_listed(env: FileSystem, root: Path) -> None:
    _tree(root, "a")
    os.mkfifo(root / "fifo")
    assert listed(env, ".")[0] == ["f a"]


@pytest.mark.skipif(sys.platform == "darwin", reason="APFS refuses non-UTF-8 names")
def test_names_that_are_not_utf8_are_replaced(env: FileSystem, root: Path) -> None:
    os.close(os.open(os.fsencode(root) + b"/x\xffy", os.O_CREAT | os.O_WRONLY))
    assert listed(env, ".") == (["f x�y"], False)
    # The replaced path counts: 5 UTF-8 bytes plus two.
    assert listed(env, ".", max_bytes=6) == ([], True)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_unreadable_directories_are_listed_without_their_entries(
    env: FileSystem, root: Path
) -> None:
    _tree(root, "closed/inner", "open/inner")
    (root / "closed").chmod(0)
    try:
        assert listed(env, ".") == (
            ["d closed", "d open", "f open/inner"],
            False,
        )
        # An unreadable listed directory lists nothing, as Pi's walk does.
        assert listed(env, "closed") == ([], False)
    finally:
        (root / "closed").chmod(stat.S_IRWXU)


def test_links_are_named_by_their_own_kind(env: FileSystem, root: Path) -> None:
    """A link to a directory is not a directory: ``out/`` does not ignore
    it, and a link as the listed path must lead to a directory."""
    _tree(root, "real/x", "file")
    _repo(root)
    (root / ".gitignore").write_text("out/\n")
    os.symlink("real", root / "out")
    os.symlink("file", root / "file-link")
    os.symlink("missing", root / "dangling")
    assert "l out" in listed(env, ".")[0]
    assert error_code(env.list_files("file-link")) == "not_directory"
    assert error_code(env.list_files("dangling")) == "not_found"


# -- hidden, exclude, .git --------------------------------------------------------


def test_exclude_skips_names_at_any_depth_but_not_the_listed_directory(
    env: FileSystem, root: Path
) -> None:
    _tree(root, "skip/a", "keep/skip", "keep/skip2/x", "keep/y")
    assert listed(env, ".", exclude=["skip"])[0] == [
        "d keep",
        "d keep/skip2",
        "f keep/skip2/x",
        "f keep/y",
    ]
    assert listed(env, "skip", exclude=["skip"])[0] == ["f a"]


def test_hidden_false_skips_below_but_never_the_listed_directory(
    env: FileSystem, root: Path
) -> None:
    _tree(root, ".dot/a", ".dot/.b", "c")
    assert listed(env, ".", hidden=False)[0] == ["f c"]
    assert listed(env, ".dot", hidden=False)[0] == ["f a"]


def test_a_whitelisted_hidden_entry_is_listed(env: FileSystem, root: Path) -> None:
    """The ``ignore`` crate checks hidden names only when no ignore rule
    decided: a ``!`` line re-includes a hidden entry."""
    _repo(root)
    _tree(root, ".env", ".other")
    (root / ".gitignore").write_text("!.env\n")
    assert listed(env, ".", hidden=False)[0] == ["f .env"]


def test_git_is_never_listed_also_as_a_file(env: FileSystem, root: Path) -> None:
    _tree(root, "sub/.git", "sub/a", ".git/HEAD")
    for gitignore in (True, False):
        assert listed(env, ".", gitignore=gitignore)[0] == ["d sub", "f sub/a"]


# -- what git ignores ----------------------------------------------------------------


def test_rules_above_the_repository_root_do_not_apply(
    env: FileSystem, root: Path
) -> None:
    _tree(root, "repo/a.log", "repo/b.txt", "repo/.git/HEAD")
    (root / ".gitignore").write_text("*.log\n")
    assert listed(env, "repo")[0] == ["f a.log", "f b.txt"]
    # Nor at a nested repository inside the walk.
    _repo(root)
    assert listed(env, ".")[0] == [
        "f .gitignore",
        "d repo",
        "f repo/a.log",
        "f repo/b.txt",
    ]


def test_a_nested_repository_applies_its_own_exclude(
    env: FileSystem, root: Path
) -> None:
    _repo(root)
    _tree(root, "inner/.git/info/exclude", "inner/a", "inner/b", "a", "b")
    (root / "inner/.git/info/exclude").write_text("a\n")
    assert listed(env, ".")[0] == [
        "f a",
        "f b",
        "d inner",
        "f inner/b",
    ]


def test_a_linked_worktree_reads_the_common_exclude(
    env: FileSystem, root: Path
) -> None:
    """A ``.git`` file names the worktree's git directory; its
    ``commondir`` holds ``info/exclude``."""
    _tree(root, "main/info/exclude", "main/worktrees/w/commondir", "w/a", "w/b")
    (root / "main/info/exclude").write_text("a\n")
    (root / "main/worktrees/w/commondir").write_text("../..\n")
    (root / "w/.git").write_text(f"gitdir: {root}/main/worktrees/w\n")
    assert listed(env, "w")[0] == ["f b"]


def test_ignored_directories_are_skipped_with_their_entries(
    env: FileSystem, root: Path
) -> None:
    _repo(root)
    _tree(root, "build/keep.txt", "src/build", "src/a")
    (root / ".gitignore").write_text("build/\n!keep.txt\n")
    # `build/` only matches directories: the file src/build stays.
    assert listed(env, ".")[0] == [
        "f .gitignore",
        "d src",
        "f src/a",
        "f src/build",
    ]
    # Listing an ignored directory lists what its rules leave.
    assert listed(env, "build")[0] == ["f keep.txt"]


def test_a_deeper_rule_wins_and_anchored_rules_stay_in_their_directory(
    env: FileSystem, root: Path
) -> None:
    _repo(root)
    _tree(root, "x.txt", "sub/x.txt", "sub/deep/x.txt", "sub/y.txt")
    (root / ".gitignore").write_text("*.txt\n")
    (root / "sub/.gitignore").write_text("!*.txt\n/y.txt\n")
    assert listed(env, ".")[0] == [
        "f .gitignore",
        "d sub",
        "f sub/.gitignore",
        "d sub/deep",
        "f sub/deep/x.txt",
        "f sub/x.txt",
    ]


def test_gitignore_false_applies_no_rule(env: FileSystem, root: Path) -> None:
    _repo(root)
    _tree(root, "a.log", ".env")
    (root / ".gitignore").write_text("*.log\n!.env\n")
    assert listed(env, ".", gitignore=False)[0] == [
        "f .env",
        "f .gitignore",
        "f a.log",
    ]
    assert listed(env, ".", gitignore=False, hidden=False)[0] == ["f a.log"]


def test_the_global_excludes_apply_in_work_trees_only_and_lowest(
    local_env: LocalExecutionEnv, root: Path, tmp_path: Path
) -> None:
    """The global excludes file (``$XDG_CONFIG_HOME/git/ignore`` here) is
    rooted at the listed directory, applies only inside a work tree, and
    any ``.gitignore`` or ``info/exclude`` line beats it."""
    config = tmp_path / "home" / ".config" / "git"
    config.mkdir(parents=True)
    (config / "ignore").write_text("*.tmp\n/top.txt\nkeep.tmp\n")
    _tree(root, "a.tmp", "keep.tmp", "top.txt", "sub/top.txt", "sub/b.tmp")
    assert len(listed(local_env, ".")[0]) == 6
    _repo(root)
    (root / ".gitignore").write_text("!keep.tmp\n")
    assert listed(local_env, ".")[0] == [
        "f .gitignore",
        "f keep.tmp",
        "d sub",
        "f sub/top.txt",
    ]
    # Anchored lines are rooted at the listed directory.
    assert listed(local_env, "sub")[0] == []


# -- cancellation ----------------------------------------------------------------------


class _SetAfter(threading.Event):
    """An event that reads as set from its ``calls``-th check on."""

    def __init__(self, calls: int) -> None:
        super().__init__()
        self.calls = calls

    def is_set(self) -> bool:
        self.calls -= 1
        return self.calls < 0 or super().is_set()


def test_a_cancel_during_the_walk_answers_aborted(
    local_env: LocalExecutionEnv, root: Path
) -> None:
    _tree(root, *(f"d{n}/f{m}" for n in range(5) for m in range(5)))
    result = local_env.list_files(".", cancel=_SetAfter(10))
    assert error_code(result) == "aborted"
    assert result.error.path == str(root)  # type: ignore[union-attr]


def test_a_remote_lists_a_large_tree_and_answers_a_cancel(
    remote: FakeRemote, root: Path
) -> None:
    """Pi "cancels a listing in the daemon": a cancel already set crosses
    with the call and the remote answers ``aborted``; the next listing runs
    to its end, and a bound truncates it. (The walk checks the event before
    each entry, pinned above; the cancel message is b4's.)"""
    for n in range(100):
        directory = root / f"d{n}"
        directory.mkdir()
        for m in range(100):
            (directory / f"f{m}").write_text("")
    env = remote.env(cwd=str(root))
    result = env.list_files(".", cancel=aborted())
    assert error_code(result) == "aborted"
    assert result.error.path == str(root)  # type: ignore[union-attr]
    full = get_or_throw(env.list_files("."))
    assert (len(full.entries), full.truncated) == (10_100, False)
    bounded = get_or_throw(env.list_files(".", max_entries=5000))
    assert (len(bounded.entries), bounded.truncated) == (5000, True)


# -- a durable call lists through its environment ---------------------------------


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


class Lister:
    """A model tool that lists its environment's ``cwd``."""

    definition = Probe.definition

    def __init__(self) -> None:
        self.seen: list[object] = []

    def invoke(self, request, context):  # type: ignore[no-untyped-def]
        env = require_env(context)
        listing = get_or_throw(env.list_files(".", exclude=["note.txt"]))
        self.seen.append(listing)
        text = "\n".join(f"{entry.kind} {entry.path}" for entry in listing.entries)
        return ToolExecutionResult(
            request.tool_request_id,
            f"{text}\ntruncated={listing.truncated}",
            provider_correlation_id=request.provider_correlation_id,
        )


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_durable_call_lists_through_its_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    adapter: str,
    request: pytest.FixtureRequest,
) -> None:
    isolated(monkeypatch, tmp_path)
    _no_global_excludes(monkeypatch, tmp_path / "home")
    store = Store(tmp_path, backend)
    try:
        session = store.session
        remote: FakeRemote | None = (
            request.getfixturevalue("remote") if adapter == "remote" else None
        )

        def build(target):  # type: ignore[no-untyped-def]
            if remote is not None:
                return remote.env(cwd=target.cwd)
            return LocalExecutionEnv(cwd=target.cwd)

        Conversations(session, env=build)
        lister = Lister()
        rig = Rig(tmp_path, (("probe",), ()), lister)
        _tree(tmp_path / "one", "sub/a.txt", ".git/HEAD", "skip.log")
        (tmp_path / "one" / ".gitignore").write_text("*.log\n")
        conversation, _ = rig.admit(session)
        rig.run(session)
        (result,) = results(session, conversation)
        assert not result.is_error
        assert result.content.value == (
            "file .gitignore\ndirectory sub\nfile sub/a.txt\ntruncated=False"
        )
        assert isinstance(lister.seen[0], FileListing)
    finally:
        store.session.close(timeout=10)
