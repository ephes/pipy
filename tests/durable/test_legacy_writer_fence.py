"""Cross-process DE41 admission for the existing native JSONL writers."""

import hashlib
import io
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.export_distribution import import_native_session_jsonl
from pipy_harness.native.fake import FakeNativeProvider
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.session_tree_commands import (
    delete_native_session,
    resolve_startup_session,
)
from pipy_harness.native.session_writer_fence import LegacyWriterBusy, claim_identity
from pipy_harness.product_api import open_product_session

FIXTURE = Path(__file__).parents[1] / "fixtures/durable/de41-native-tree.jsonl"


def _probe(session_id: str) -> int:
    code = """
import sys
from pipy_harness.native.session_writer_fence import LegacyWriterBusy, claim_identity
try:
    with claim_identity(sys.argv[1], exclusive=True):
        pass
except LegacyWriterBusy:
    sys.exit(42)
"""
    return subprocess.run(
        [sys.executable, "-c", code, session_id], check=False
    ).returncode


def test_live_writer_excludes_another_process_until_close(tmp_path: Path) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert _probe(tree.session_id) == 42
    tree.close_writer()
    assert _probe(tree.session_id) == 0
    before = tree.get_entries()
    with pytest.raises(ValueError, match="closed"):
        tree.append_custom("stale")
    assert tree.get_entries() == before


def test_replaced_path_cannot_receive_an_old_handles_entry(tmp_path: Path) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    other = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert other.path is not None
    raw = other.path.read_bytes()
    os.replace(other.path, tree.path)
    with pytest.raises(ValueError, match="replaced"):
        tree.append_custom("stale")
    assert tree.path.read_bytes() == raw
    assert not tree.entries


@pytest.mark.parametrize(
    "operation",
    [
        "permissive",
        "strict",
        "sdk",
        "rename",
        "delete",
        "continue",
        "resume",
        "explicit",
        "session-id",
        "create",
        "fork",
        "import",
    ],
)
def test_exclusive_fence_precedes_legacy_mutations(
    tmp_path: Path, operation: str
) -> None:
    directory = tmp_path / "trees"
    path = directory / "old.jsonl"
    directory.mkdir()
    sid = hashlib.sha256(os.fsencode(tmp_path)).hexdigest()
    raw = (
        FIXTURE.read_bytes()
        .replace(b"de41-fixture", sid.encode())
        .replace(b"/synthetic", os.fsencode(tmp_path))
    )
    path.write_bytes(raw)
    alias = tmp_path / "older-name"
    alias.symlink_to(path)
    with claim_identity(sid, exclusive=True):
        assert (
            NativeSessionTree.open(alias, persist=False, strict=True).session_id == sid
        )
        if operation == "delete":
            ok, _detail = delete_native_session(path)
            assert not ok
        else:
            with pytest.raises(LegacyWriterBusy):
                if operation in {"permissive", "strict"}:
                    NativeSessionTree.open(alias, strict=operation == "strict")
                elif operation == "sdk":
                    open_product_session(
                        workspace=tmp_path,
                        session_path=alias,
                        provider=FakeNativeProvider(),
                    )
                elif operation == "rename":
                    NativeSessionTree.open(path).append_session_info("new name")
                elif operation in {"resume", "continue", "explicit", "session-id"}:
                    from pipy_harness.native.session_tree import (
                        default_native_session_dir,
                    )

                    catalog = default_native_session_dir(
                        tmp_path, sessions_root=tmp_path
                    )
                    catalog.mkdir(exist_ok=True)
                    (catalog / "old.jsonl").symlink_to(path)
                    mode = "session" if operation == "explicit" else operation
                    resolve_startup_session(
                        tmp_path, mode=mode, target=sid, sessions_root=tmp_path
                    )
                elif operation == "create":
                    NativeSessionTree.create(
                        tmp_path, session_dir=directory, session_id=sid
                    )
                elif operation == "fork":
                    NativeSessionTree.fork_from(
                        path, tmp_path, session_dir=directory, session_id=sid
                    )
                else:
                    import_native_session_jsonl(alias, session_dir=directory)
        assert list(directory.iterdir()) == [path]
        assert path.read_bytes() == raw


def test_sdk_close_and_switch_release_internally_opened_trees(tmp_path: Path) -> None:
    a = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    b = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert a.path and b.path
    a.close_writer()
    b.close_writer()
    session = open_product_session(
        workspace=tmp_path,
        session_path=a.path,
        provider=FakeNativeProvider(supports_tool_calls=True),
    )
    with session:
        assert _probe(a.session_id) == 42
        assert session.switch_session(b.path).status == "completed"
        assert _probe(a.session_id) == 0
        assert _probe(b.session_id) == 42
    assert _probe(b.session_id) == 0


def test_export_fences_actual_output_identity_and_existing_target(
    tmp_path: Path,
) -> None:
    from pipy_harness.native.export_distribution import export_native_branch_to_jsonl

    tree = NativeSessionTree.create(tmp_path, persist=False, session_id="sk-12345678")
    tree.append_custom("private")
    output = tmp_path / "export.jsonl"
    export_native_branch_to_jsonl(tree, output)
    exported = NativeSessionTree.open(output, persist=False)
    assert exported.session_id != tree.session_id
    output.unlink()
    with (
        claim_identity(exported.session_id, exclusive=True),
        pytest.raises(LegacyWriterBusy),
    ):
        export_native_branch_to_jsonl(tree, output)
    assert not output.exists()
    other = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert other.path is not None
    other.close_writer()
    before = other.path.read_bytes()
    with (
        claim_identity(other.session_id, exclusive=True),
        pytest.raises(LegacyWriterBusy),
    ):
        export_native_branch_to_jsonl(tree, other.path)
    assert other.path.read_bytes() == before


def test_import_destination_only_visible_after_full_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from typing import BinaryIO

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    tree.append_custom("metadata", {"extra": "keep"})
    assert tree.path is not None
    directory = tmp_path / "imports"
    partial, finish = threading.Event(), threading.Event()

    def copy(reader: BinaryIO, writer: BinaryIO) -> None:
        writer.write(reader.readline())
        writer.flush()
        partial.set()
        assert finish.wait(5)
        writer.write(reader.read())

    monkeypatch.setattr(shutil, "copyfileobj", copy)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(
            import_native_session_jsonl, tree.path, session_dir=directory
        )
        try:
            assert partial.wait(5)
            assert not list(directory.glob("*.jsonl"))
        finally:
            finish.set()
        imported = future.result(timeout=5)
        assert imported.entries == tree.entries


def test_permissive_header_and_stale_picker_delete(tmp_path: Path) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    raw = b"old prefix\x1e" + tree.path.read_bytes()
    tree.path.write_bytes(raw)
    with claim_identity(tree.session_id, exclusive=True):
        assert not delete_native_session(tree.path)[0]
    assert not delete_native_session(tree.path, expected_id="other-session")[0]
    assert tree.path.read_bytes() == raw


def test_headless_product_rejects_exact_legacy_file(tmp_path: Path) -> None:
    import asyncio

    from pipy_harness.durable_product_api import open_durable_product_session
    from pipy_harness.native.durable.product_values import DurableProductError

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    before = tree.path.read_bytes()
    with (
        claim_identity(tree.session_id, exclusive=True),
        pytest.raises(DurableProductError),
    ):
        asyncio.run(open_durable_product_session(tree.path, workspace=tmp_path))
    assert list(tmp_path.iterdir()) == [tree.path]
    assert tree.path.read_bytes() == before


def test_process_death_releases_exclusive_claim(tmp_path: Path) -> None:
    import select

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    code = """
import sys
from pipy_harness.native.session_writer_fence import claim_identity
with claim_identity(sys.argv[1], exclusive=True):
    print("ready", flush=True)
    sys.stdin.read()
"""
    with subprocess.Popen(
        [sys.executable, "-c", code, tree.session_id],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout and select.select([child.stdout], [], [], 10)[0]
            assert child.stdout.readline() == b"ready\n"
            assert _probe(tree.session_id) == 42
            with pytest.raises(LegacyWriterBusy):
                NativeSessionTree.open(tree.path)
        finally:
            child.kill()
            child.wait(timeout=10)
    reopened = NativeSessionTree.open(tree.path)
    reopened.append_custom("after-exit")
    assert _probe(tree.session_id) == 42


def test_sdk_refuses_retired_injected_writer_before_startup(tmp_path: Path) -> None:
    from pipy_harness.product_api import create_product_session

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    tree.close_writer()
    with (
        claim_identity(tree.session_id, exclusive=True),
        pytest.raises(ValueError, match="closed"),
    ):
        with create_product_session(
            workspace=tmp_path,
            tree=tree,
            provider=FakeNativeProvider(supports_tool_calls=True),
        ):
            pytest.fail("admitted a retired writer")


def _hold_writer(path: Path) -> subprocess.Popen[bytes]:
    """Keep a writable tree open in another process until it is killed."""
    import select

    code = """
import sys
from pathlib import Path
from pipy_harness.native.session_tree import NativeSessionTree
tree = NativeSessionTree.open(Path(sys.argv[1]))
print("ready", flush=True)
sys.stdin.read()
"""
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert child.stdout and select.select([child.stdout], [], [], 10)[0]
    assert child.stdout.readline() == b"ready\n"
    return child


def test_uncontended_paths_behave_as_before(tmp_path: Path) -> None:
    directory = tmp_path / "trees"
    tree = NativeSessionTree.create(tmp_path, session_dir=directory)
    assert tree.path is not None
    tree.append_session_info("first")
    tree.append_custom("note", {"n": 1})
    tree.close_writer()
    reopened = NativeSessionTree.open(tree.path)
    assert reopened.entries == tree.entries
    reopened.append_custom("note", {"n": 2})
    reopened.close_writer()
    lines = tree.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    imports = tmp_path / "imports"
    imported = import_native_session_jsonl(tree.path, session_dir=imports)
    assert imported.path == imports / tree.path.name
    assert imported.path.read_bytes() == tree.path.read_bytes()
    assert not [p for p in imports.iterdir() if p.name.startswith(".")]
    imported.append_custom("after-import")
    imported.close_writer()
    ok, _detail = delete_native_session(tree.path, expected_id=tree.session_id)
    assert ok and not tree.path.exists()


def test_delete_refuses_a_session_live_in_another_process(tmp_path: Path) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    before = tree.path.read_bytes()
    with _hold_writer(tree.path) as child:
        try:
            ok, detail = delete_native_session(tree.path, expected_id=tree.session_id)
            assert not ok
            assert "in use" in detail
            assert tree.path.read_bytes() == before
        finally:
            # SIGKILL: the cut releases the lease without any cleanup code.
            child.kill()
            child.wait(timeout=10)
    ok, _detail = delete_native_session(tree.path, expected_id=tree.session_id)
    assert ok and not tree.path.exists()


def test_delete_refuses_a_tree_open_in_this_process(tmp_path: Path) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    assert not delete_native_session(tree.path)[0]
    tree.append_custom("still-writing")
    tree.close_writer()
    assert delete_native_session(tree.path)[0]


def test_export_refuses_to_replace_a_live_session_file(tmp_path: Path) -> None:
    from pipy_harness.native.export_distribution import export_native_branch_to_jsonl

    source = NativeSessionTree.create(tmp_path, persist=False)
    source.append_custom("payload")
    live = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert live.path is not None
    before = live.path.read_bytes()
    with pytest.raises(LegacyWriterBusy):
        export_native_branch_to_jsonl(source, live.path)
    assert live.path.read_bytes() == before
    live.append_custom("unaffected")


def test_removed_backing_file_fails_in_the_replaced_family(tmp_path: Path) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.append_custom("kept")
    before = list(tree.entries)
    tree.path.unlink()
    with pytest.raises(ValueError, match="removed"):
        tree.append_custom("lost")
    with pytest.raises(ValueError, match="removed"):
        tree.require_writer()
    assert tree.entries == before
    assert not tree.path.exists()


def test_writer_in_another_process_fails_defined_after_external_removal(
    tmp_path: Path,
) -> None:
    """A file removed outside the fence ends the other writer with a ValueError."""
    import select

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    code = r"""
import os, sys
from pathlib import Path
from pipy_harness.native.session_tree import NativeSessionTree
tree = NativeSessionTree.open(Path(sys.argv[1]))
os.write(1, b"ready\n")  # one pipe write, so the bounded wait covers the line
sys.stdin.readline()
try:
    tree.append_custom("lost")
except BaseException as exc:
    print(f"{type(exc).__name__}: {exc}", flush=True)
else:
    print("appended", flush=True)
"""
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(tree.path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert child.stdout is not None and child.stdin is not None
        assert select.select([child.stdout], [], [], 10)[0]
        assert child.stdout.readline() == b"ready\n"
        # The fenced delete path refuses; an external ``rm`` does not ask.
        assert not delete_native_session(tree.path, expected_id=tree.session_id)[0]
        tree.path.unlink()
        out, _err = child.communicate(b"go\n", timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
    assert out.decode().strip() == "ValueError: native session file was removed"
    assert not tree.path.exists()


def test_import_falls_back_when_hard_links_are_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    tree.append_custom("payload")
    assert tree.path is not None
    imports = tmp_path / "imports"
    imports.mkdir()
    (imports / tree.path.name).write_text("taken\n")

    def no_link(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EPERM, "hard links not supported")

    real_lexists = os.path.lexists

    def stale_lexists(path: object) -> bool:
        # A creator outside the directory claim may appear after any check.
        if Path(str(path)).parent == imports:
            return False
        return real_lexists(path)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(os.path, "lexists", stale_lexists)
    imported = import_native_session_jsonl(tree.path, session_dir=imports)
    assert imported.path is not None
    assert imported.path.name == f"{tree.path.stem}-1{tree.path.suffix}"
    assert imported.path.read_bytes() == tree.path.read_bytes()
    assert (imports / tree.path.name).read_text() == "taken\n"
    assert sorted(p.name for p in imports.iterdir()) == sorted(
        [tree.path.name, imported.path.name]
    )
    imported.append_custom("after-import")
    assert NativeSessionTree.open(imported.path, persist=False).entries[-1].id == (
        imported.entries[-1].id
    )


def test_import_publication_failure_is_an_export_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno

    from pipy_harness.native import export_distribution
    from pipy_harness.native.export_distribution import NativeExportError

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    imports = tmp_path / "imports"

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EPERM, "refused")

    monkeypatch.setattr(os, "link", refuse)
    monkeypatch.setattr(
        export_distribution, "rename_no_replace", lambda *_args: refuse()
    )
    with pytest.raises(NativeExportError, match="could not publish"):
        import_native_session_jsonl(tree.path, session_dir=imports)
    assert list(imports.iterdir()) == []


def test_lock_root_follows_the_account_home_not_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pwd
    from types import SimpleNamespace

    from pipy_harness.native import session_writer_fence

    real_home = tmp_path / "account"
    monkeypatch.delenv("PIPY_NATIVE_WRITER_LOCK_DIR")
    monkeypatch.setenv("HOME", str(tmp_path / "other-home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "other-tmp"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "other-state"))
    monkeypatch.setattr(
        pwd, "getpwuid", lambda _uid: SimpleNamespace(pw_dir=str(real_home))
    )
    expected = real_home / ".local/state/pipy/native-writer-locks"
    assert session_writer_fence.writer_lock_root() == expected
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "trees")
    assert stat_mode(expected) == 0o700
    # Another process with its own HOME, TMPDIR and XDG state meets the lease.
    code = """
import os, pwd, sys
from types import SimpleNamespace
pwd.getpwuid = lambda _uid: SimpleNamespace(pw_dir=sys.argv[2])
from pipy_harness.native.session_writer_fence import LegacyWriterBusy, claim_identity
try:
    with claim_identity(sys.argv[1], exclusive=True):
        pass
except LegacyWriterBusy:
    sys.exit(42)
"""
    env = {
        **os.environ,
        "HOME": str(tmp_path / "third-home"),
        "TMPDIR": str(tmp_path),
        "XDG_STATE_HOME": str(tmp_path / "third-state"),
    }
    run = [sys.executable, "-c", code, tree.session_id, str(real_home)]
    assert subprocess.run(run, env=env, check=False).returncode == 42
    tree.close_writer()
    assert subprocess.run(run, env=env, check=False).returncode == 0


def stat_mode(path: Path) -> int:
    import stat

    return stat.S_IMODE(path.stat().st_mode)


def test_unavailable_lock_root_is_a_distinct_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipy_harness.native.session_writer_fence import WriterFenceUnavailable

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "linked-root"
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(link))
    with pytest.raises(WriterFenceUnavailable, match="lock directory"):
        NativeSessionTree.open(tree.path)
    readonly = tmp_path / "readonly"
    readonly.mkdir(mode=0o500)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(readonly / "locks"))
    try:
        with pytest.raises(WriterFenceUnavailable, match="lock directory"):
            NativeSessionTree.create(tmp_path, session_dir=tmp_path / "new")
        with pytest.raises(WriterFenceUnavailable, match="lock directory"):
            NativeSessionTree.open(tree.path)
    finally:
        readonly.chmod(0o700)
    assert not (tmp_path / "new").exists() or not list((tmp_path / "new").iterdir())


def test_lock_root_with_loose_mode_is_tightened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "locks"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(root))
    with claim_identity("loose-mode"):
        assert stat_mode(root) == 0o700


def test_claim_retries_when_the_lock_file_is_unlinked_before_locking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    from pipy_harness.native import session_writer_fence

    root = session_writer_fence.writer_lock_root()
    name = hashlib.sha256(b"raced").hexdigest()
    real_flock = fcntl.flock
    calls: list[int] = []

    def racing_flock(fd: int, operation: int) -> None:
        if not calls:
            # A cleaner removes the file between open() and flock().
            (root / name).unlink()
        calls.append(fd)
        real_flock(fd, operation)

    monkeypatch.setattr(fcntl, "flock", racing_flock)
    with claim_identity("raced") as handle:
        assert len(calls) == 2
        assert os.path.samestat(os.fstat(handle.fileno()), (root / name).stat())
        monkeypatch.setattr(fcntl, "flock", real_flock)
        assert _probe("raced") == 42


def test_missing_account_home_requires_an_explicit_lock_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pwd

    from pipy_harness.native.session_writer_fence import (
        WriterFenceUnavailable,
        writer_lock_root,
    )

    def no_entry(_uid: int) -> object:
        raise KeyError("no passwd entry")

    monkeypatch.delenv("PIPY_NATIVE_WRITER_LOCK_DIR")
    monkeypatch.setenv("HOME", "/somewhere/per-process")
    monkeypatch.setattr(pwd, "getpwuid", no_entry)
    with pytest.raises(WriterFenceUnavailable, match="PIPY_NATIVE_WRITER_LOCK_DIR"):
        writer_lock_root()


def test_picker_refuses_a_path_whose_listings_disagree(tmp_path: Path) -> None:
    from pipy_harness.native.session_tree_commands import (
        SessionListEntry,
        displayed_session_rows,
    )

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    tree.close_writer()
    project = [SessionListEntry(tree.path, tree.session_id, None, 0)]
    everywhere = [SessionListEntry(tree.path, "replacement-id", None, 0)]
    shown = displayed_session_rows(project, everywhere)
    with pytest.raises(ValueError, match="replaced"):
        shown(tree.path)
    agreed = displayed_session_rows(project, project)
    assert agreed(tree.path).session_id == tree.session_id
    with pytest.raises(ValueError, match="replaced"):
        agreed(tmp_path / "never-listed.jsonl")


def test_unreadable_import_source_is_an_export_error(tmp_path: Path) -> None:
    from pipy_harness.native.export_distribution import NativeExportError

    source = tmp_path / "binary.jsonl"
    source.write_bytes(b"\xff\xfe not utf-8\n")
    with pytest.raises(NativeExportError, match="cannot read import file"):
        import_native_session_jsonl(source, session_dir=tmp_path / "imports")
    source.write_text("{}\n")
    real_read = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self == source:
            raise PermissionError(13, "Permission denied", str(self))
        return real_read(self)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_bytes", denied)
        with pytest.raises(NativeExportError, match="cannot read import file"):
            import_native_session_jsonl(source, session_dir=tmp_path / "imports")
    real_stat = os.stat

    def unsearchable(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        # The source lies below a directory this user cannot search.
        if path == source or path == str(source):
            raise PermissionError(13, "Permission denied", str(path))
        return real_stat(path, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "stat", unsearchable)
        with pytest.raises(NativeExportError, match="cannot read import file"):
            import_native_session_jsonl(source, session_dir=tmp_path / "imports")


def test_relative_lock_dir_override_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipy_harness.native.session_writer_fence import WriterFenceUnavailable

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", "relative/locks")
    with pytest.raises(WriterFenceUnavailable, match="absolute"):
        claim_identity("relative-override")


@pytest.mark.parametrize("disagree", [True, False])
def test_active_rename_checks_the_displayed_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disagree: bool
) -> None:
    from types import SimpleNamespace

    from pipy_harness.native.repl import session_commands
    from pipy_harness.native.session_tree_commands import SessionListEntry

    active = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "trees")
    assert active.path is not None
    live = SessionListEntry(active.path, active.session_id, None, 0)
    other = SessionListEntry(active.path, "other-session", None, 0)
    # Either the two scans disagree, or both show a session that is no longer
    # the live tree's identity.
    monkeypatch.setattr(
        session_commands,
        "list_workspace_sessions",
        lambda _d, _w: [live if disagree else other],
    )
    monkeypatch.setattr(
        session_commands, "list_all_native_sessions", lambda _r: [other]
    )
    captured: dict[str, object] = {}

    def picker(**kwargs: object) -> None:
        captured.update(kwargs)

    ui = SimpleNamespace(
        components=SimpleNamespace(modals=SimpleNamespace(run_session_picker=picker))
    )
    session_commands.run_interactive_session_picker(
        session_tree=active,
        terminal_ui=ui,  # type: ignore[arg-type]
    )
    on_rename = captured["on_rename"]
    assert callable(on_rename)
    with pytest.raises(ValueError, match="replaced"):
        on_rename(active.path, "wrong")
    assert active.name is None


def test_import_source_with_nul_is_reported_missing(tmp_path: Path) -> None:
    from pipy_harness.native.export_distribution import NativeExportError

    with pytest.raises(NativeExportError, match="not found"):
        import_native_session_jsonl(
            tmp_path / "bad\x00name.jsonl", session_dir=tmp_path / "imports"
        )


def test_jsonl_export_can_refresh_its_own_previous_output(tmp_path: Path) -> None:
    from pipy_harness.native.export_distribution import export_native_branch_to_jsonl

    tree = NativeSessionTree.create(tmp_path, persist=False)
    tree.append_custom("first")
    output = tmp_path / "export.jsonl"
    export_native_branch_to_jsonl(tree, output)
    tree.append_custom("second")
    export_native_branch_to_jsonl(tree, output)
    refreshed = NativeSessionTree.open(output, persist=False)
    assert len(refreshed.entries) == 2
    live = NativeSessionTree.open(output)
    before = output.read_bytes()
    with pytest.raises(LegacyWriterBusy):
        export_native_branch_to_jsonl(tree, output)
    assert output.read_bytes() == before
    live.close_writer()


def test_jsonl_export_from_a_live_session_can_refresh_its_output(
    tmp_path: Path,
) -> None:
    from pipy_harness.native.export_distribution import export_native_branch_to_jsonl

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "trees")
    tree.append_custom("first")
    output = tmp_path / "export.jsonl"
    export_native_branch_to_jsonl(tree, output)
    assert NativeSessionTree.open(output, persist=False).session_id == tree.session_id
    tree.append_custom("second")
    export_native_branch_to_jsonl(tree, output)
    assert len(NativeSessionTree.open(output, persist=False).entries) == 2
    # The identity is live in the source tree, but the export file is not open.
    ok, _detail = delete_native_session(output)
    assert ok and not output.exists()
    tree.append_custom("source-unaffected")


def _failing_session_flock(
    monkeypatch: pytest.MonkeyPatch, directory: Path, operation: int
) -> None:
    """Make flock fail with ENOLCK for ``operation`` on session files only.

    A new session's header is locked under its private staging name.
    """
    import errno
    import fcntl

    real_flock = fcntl.flock

    def flock(fd: int, op: int) -> None:
        if op == operation:
            info = os.fstat(fd)
            if any(
                os.path.samestat(info, entry.stat())
                for pattern in ("*.jsonl", ".pipy-session-*")
                for entry in directory.glob(pattern)
            ):
                raise OSError(errno.ENOLCK, "No locks available")
        real_flock(fd, op)

    monkeypatch.setattr(fcntl, "flock", flock)


def test_delete_fails_closed_when_the_file_lock_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert tree.path is not None
    _failing_session_flock(monkeypatch, tmp_path, fcntl.LOCK_EX | fcntl.LOCK_NB)
    ok, detail = delete_native_session(tree.path)
    assert not ok and "lock" in detail
    assert tree.path.exists()
    tree.append_custom("still-writing")


def test_writer_admission_fails_closed_when_the_file_lock_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    from pipy_harness.native.session_writer_fence import WriterFenceUnavailable

    existing = NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert existing.path is not None
    existing.close_writer()
    _failing_session_flock(monkeypatch, tmp_path, fcntl.LOCK_SH | fcntl.LOCK_NB)
    with pytest.raises(WriterFenceUnavailable, match="lock"):
        NativeSessionTree.open(existing.path)
    with pytest.raises(WriterFenceUnavailable, match="lock"):
        NativeSessionTree.create(tmp_path, session_dir=tmp_path)
    assert list(tmp_path.iterdir()) == [existing.path]


def test_already_active_maps_backing_file_errors_to_a_load_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipy_harness.native.repl.session_transition import (
        ProductSessionTransitionError,
        _already_active,
    )

    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path)

    def denied() -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tree, "require_writer", denied)
    with pytest.raises(ProductSessionTransitionError) as caught:
        _already_active(tree, None, tree.session_id)  # type: ignore[arg-type]
    assert caught.value.failure.stage == "load"


def test_export_and_import_commands_report_an_unlockable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pipy_harness.native.agent import ProductContent
    from pipy_harness.native.repl import session_transfer
    from pipy_harness.native.session_writer_fence import WriterFenceUnavailable

    def unlockable(*_args: object, **_kwargs: object) -> None:
        raise WriterFenceUnavailable("native session file cannot be locked: x")

    monkeypatch.setattr(session_transfer, "export_native_branch_to_jsonl", unlockable)
    monkeypatch.setattr(session_transfer, "import_native_session_jsonl", unlockable)
    tree = NativeSessionTree.create(tmp_path, persist=False)
    tree.append_custom("payload")
    messages: list[str] = []
    session_transfer.export_session(
        ProductContent("out.jsonl"),
        session_tree=tree,
        cwd=tmp_path,
        system_prompt="",
        diagnostic=messages.append,
    )
    staged = session_transfer.stage_import_session(
        tmp_path / "in.jsonl",
        cwd=tmp_path,
        input_stream=io.StringIO(),
        error_stream=io.StringIO(),
        current_session_dir=lambda: tmp_path,
        diagnostic=messages.append,
    )
    assert staged is None
    assert messages == ["pipy: native session file cannot be locked: x"] * 2
