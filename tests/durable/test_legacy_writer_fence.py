"""Cross-process DE41 admission for the existing native JSONL writers."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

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
