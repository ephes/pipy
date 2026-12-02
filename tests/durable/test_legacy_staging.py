"""DE41 staging: a native tree copied into a private, unselected durable store."""

import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from generation_support import SPEC, Wire

from pipy_harness.native.durable.legacy_import import legacy_entry, read_import
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    stage_legacy_session,
)
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.session_writer_fence import LegacyWriterBusy
from pipy_harness.sdk import (
    DurableProductError,
    DurableProviderProfile,
    open_durable_product_session,
)

FIXTURE = Path(__file__).parents[1] / "fixtures/durable/de41-native-tree.jsonl"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))


def profile(tmp_path):
    return DurableProviderProfile(
        SPEC,
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=Wire(),
    )


def legacy_source(tmp_path: Path, *, header_only: bool = False) -> tuple[Path, Path]:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    raw = FIXTURE.read_bytes().replace(
        b'"cwd":"/synthetic"', b'"cwd":' + json.dumps(str(workspace.resolve())).encode()
    )
    if header_only:
        raw = raw.splitlines(keepends=True)[0]
    sessions = tmp_path / "sessions"
    sessions.mkdir(exist_ok=True)
    source = sessions / "legacy.jsonl"
    source.write_bytes(raw)
    (tmp_path / "stores").mkdir(mode=0o700, exist_ok=True)
    return source, workspace


def stage(tmp_path, source, workspace, destination=None):
    destination = destination or tmp_path / "stores" / "migrated.sqlite"
    return stage_legacy_session(
        source,
        destination,
        workspace=workspace,
        profile=profile(tmp_path),
        tools={},
    )


def leftovers(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if ".stage-" in p.name)


def staged_rows(path: Path):
    storage = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        record, lines = read_import(storage)
        return storage, record, lines
    except BaseException:
        storage.close()
        raise


@pytest.mark.parametrize("header_only", [False, True])
def test_staged_copy_is_exact_and_bound_to_its_final_path(tmp_path, header_only):
    source, workspace = legacy_source(tmp_path, header_only=header_only)
    raw = source.read_bytes()
    staged = stage(tmp_path, source, workspace)
    assert staged.identity == "de41-fixture"
    assert source.read_bytes() == raw
    storage, record, lines = staged_rows(staged.path)
    try:
        bound = header(storage, staged.path, workspace.resolve())
        assert bound["path"] == str(staged.path)
        # Product openers that predate this key refuse the header outright.
        assert bound["legacy_import"] == staged.identity
        exported = "\n".join([record["header"], *(r for _, r in lines), ""])
        assert exported.encode() == raw
        assert record["identity"] == staged.identity
        assert record["sha256"] == staged.sha256
        assert record["source"] == str(source.resolve())
        if not header_only:
            # Off-branch and untyped records stay addressable by legacy ID.
            assert [i for i, _ in lines][4] == "extension"
            extension = legacy_entry(storage, "extension")
            assert extension is not None
            assert json.loads(extension)["opaqueField"] == "preserve"
            image = json.loads(legacy_entry(storage, "image") or "{}")
            assert image["message"]["blocks"][1]["mimeType"] == "image/png"
        assert legacy_entry(storage, "absent") is None
    finally:
        storage.close()


def test_staged_store_is_not_a_product_session_and_legacy_stays_writer(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)

    async def reopen():
        await open_durable_product_session(staged.path, workspace=workspace, tools={})

    with pytest.raises(DurableProductError, match="staged_import"):
        asyncio.run(reopen())
    tree = NativeSessionTree.open(source)
    try:
        tree.append_session_info("still the writer")
    finally:
        tree.close_writer()
    assert NativeSessionTree.open(source, persist=False).name == "still the writer"


def test_open_writer_refuses_staging_without_destination(tmp_path):
    source, workspace = legacy_source(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    tree = NativeSessionTree.open(source)
    try:
        with pytest.raises(LegacyWriterBusy):
            stage(tmp_path, source, workspace, destination)
    finally:
        tree.close_writer()
    assert not destination.exists()


def test_wrong_workspace_refuses(tmp_path):
    source, workspace = legacy_source(tmp_path)
    stage(tmp_path, source, workspace)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(LegacyMigrationError, match="workspace"):
        stage(tmp_path, source, other, tmp_path / "stores" / "second.sqlite")
    assert not (tmp_path / "stores" / "second.sqlite").exists()


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("partial", "malformed JSON"),
        ("newline", "unterminated"),
        ("version", "version"),
        ("label", "unavailable"),
        ("cut", "compaction"),
        ("separator", "line separated"),
    ],
)
def test_invalid_source_refused_before_any_store(tmp_path, damage, reason):
    source, workspace = legacy_source(tmp_path)
    raw = source.read_bytes()
    damaged = {
        "partial": raw[:-6],
        "newline": raw[:-1],
        "version": raw.replace(b'"version":1', b'"version":2'),
        "label": raw.replace(b'"targetId":"image"', b'"targetId":"absent"'),
        "cut": raw.replace(
            b'"firstKeptEntryId":"other"', b'"firstKeptEntryId":"image"'
        ),
        # Two records split by a bare carriage return are two records to the
        # strict reader but one newline-delimited line.
        "separator": raw[:-1].rsplit(b"\n", 1)[0]
        + b"\r"
        + raw[:-1].rsplit(b"\n", 1)[1]
        + b"\n",
    }[damage]
    source.write_bytes(damaged)
    destination = tmp_path / "stores" / "migrated.sqlite"
    with pytest.raises(LegacyMigrationError, match=reason):
        stage(tmp_path, source, workspace, destination)
    assert not destination.exists()
    assert source.read_bytes() == damaged


def test_failed_copy_leaves_no_store_and_retry_stages(tmp_path, monkeypatch):
    import pipy_harness.native.session_migration as migration

    source, workspace = legacy_source(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    real = migration.write_import

    def broken(*_args):
        raise RuntimeError("injected before the import commit")

    monkeypatch.setattr(migration, "write_import", broken)
    with pytest.raises(LegacyMigrationError, match="cannot be created"):
        stage(tmp_path, source, workspace, destination)
    assert not destination.exists()
    assert leftovers(destination.parent) == []
    monkeypatch.setattr(migration, "write_import", real)
    assert stage(tmp_path, source, workspace, destination).path == destination
    assert leftovers(destination.parent) == []


PROCESS = """
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import test_legacy_staging as t
import pipy_harness.native.session_migration as migration
cut, tmp = sys.argv[2], Path(sys.argv[3])
def stop(*args):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
setattr(migration, cut, stop)
t.stage(tmp, tmp / "sessions" / "legacy.jsonl", tmp / "workspace")
"""


@pytest.mark.parametrize("cut", ["write_import", "_publish", "_sync_directory"])
def test_process_death_during_staging(tmp_path, cut):
    source, workspace = legacy_source(tmp_path)
    raw = source.read_bytes()
    destination = tmp_path / "stores" / "migrated.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROCESS, str(Path(__file__).parent), cut, str(tmp_path)],
        timeout=30,
        env=os.environ,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    assert source.read_bytes() == raw
    # The fence died with the process; the legacy tree is still the writer.
    NativeSessionTree.open(source).close_writer()
    published = cut == "_sync_directory"
    assert destination.exists() == published
    if published:
        # The renamed store is complete; a repeated stage never replaces it.
        with pytest.raises(LegacyMigrationError, match="already exists"):
            stage(tmp_path, source, workspace, destination)
    else:
        stage(tmp_path, source, workspace, destination)
    storage, _, lines = staged_rows(destination)
    storage.close()
    assert len(lines) == raw.count(b"\n") - 1


def test_repeated_stage_refuses_the_completed_store(tmp_path):
    source, workspace = legacy_source(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    stage(tmp_path, source, workspace, destination)
    before = destination.read_bytes()
    with pytest.raises(LegacyMigrationError, match="already exists"):
        stage(tmp_path, source, workspace, destination)
    assert destination.read_bytes() == before


def test_existing_destination_is_never_removed(tmp_path):
    source, workspace = legacy_source(tmp_path)
    stores = tmp_path / "stores"
    empty = stores / "empty.sqlite"
    open_sqlite_storage(str(empty), mode="create").close()
    product = stores / "product.sqlite"

    async def create():
        from pipy_harness.sdk import create_durable_product_session

        session = await create_durable_product_session(
            product, workspace=workspace, profile=profile(tmp_path), tools={}
        )
        await session.close()

    asyncio.run(create())
    foreign = stores / "foreign.sqlite"
    foreign.write_bytes(b"not a store")
    journal = stores / "journal.sqlite-journal"
    journal.write_bytes(b"stale")
    for path in (empty, product, foreign, journal):
        before = path.read_bytes()
        target = stores / "journal.sqlite" if path == journal else path
        with pytest.raises(LegacyMigrationError, match="already exists"):
            stage(tmp_path, source, workspace, target)
        assert path.read_bytes() == before
    guard = stores / "guarded.sqlite-wal-shm"
    guard.write_bytes(b"")
    guard.chmod(0o600)
    with pytest.raises(LegacyMigrationError, match="already exists"):
        stage(tmp_path, source, workspace, stores / "guarded.sqlite")
    for name in ("other.sqlite-wal", "listed.jsonl"):
        with pytest.raises(LegacyMigrationError, match="cannot hold"):
            stage(tmp_path, source, workspace, stores / name)
        assert not (stores / name).exists()
    with pytest.raises(LegacyMigrationError, match="directory does not exist"):
        stage(tmp_path, source, workspace, stores / "missing" / "store.sqlite")
    assert not (stores / "missing").exists()
    assert not (stores / "guarded.sqlite").exists()
    assert not (stores / "journal.sqlite").exists()
    assert leftovers(stores) == []


def test_changed_source_does_not_replace_a_stage(tmp_path):
    source, workspace = legacy_source(tmp_path)
    first = stage(tmp_path, source, workspace)
    before = first.path.read_bytes()
    tree = NativeSessionTree.open(source)
    try:
        tree.append_session_info("after staging")
    finally:
        tree.close_writer()
    with pytest.raises(LegacyMigrationError, match="already exists"):
        stage(tmp_path, source, workspace, first.path)
    assert first.path.read_bytes() == before
    second = stage(tmp_path, source, workspace, tmp_path / "stores" / "second.sqlite")
    assert second.sha256 != first.sha256
    storage, record, lines = staged_rows(second.path)
    try:
        assert json.loads(lines[-1][1])["name"] == "after staging"
        assert record["sha256"] == second.sha256
    finally:
        storage.close()


def test_reading_a_stage_checks_each_legacy_id(tmp_path):
    from pipy_harness.native.durable.legacy_import import (
        ENTRY,
        LEGACY_ID,
        LegacyImportError,
    )
    from pipy_harness.native.durable.session_core import Session

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    storage, _, lines = staged_rows(staged.path)
    storage.close()
    legacy_id, raw = lines[0]

    def rename(tx):
        tx.doc(ENTRY, key="1", seed={}).update({"id": "renamed", "raw": raw})
        tx.doc(LEGACY_ID, key="renamed", seed={"seq": 1})

    session = Session(
        open_sqlite_storage(
            str(staged.path), mode="open", schema_policy="validate_current"
        )
    )
    try:
        session.commit(rename)
    finally:
        session.close()
    with pytest.raises(LegacyImportError, match="damaged"):
        staged_rows(staged.path)


def test_symlinked_source_records_its_target(tmp_path):
    source, workspace = legacy_source(tmp_path)
    link = tmp_path / "link.jsonl"
    link.symlink_to(source)
    staged = stage(tmp_path, link, workspace)
    assert staged.source == source.resolve()
    storage, record, _ = staged_rows(staged.path)
    storage.close()
    assert record["source"] == str(source.resolve())


def test_stage_of_another_session_is_not_replaced(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    other = source.with_name("other.jsonl")
    other.write_bytes(source.read_bytes().replace(b"de41-fixture", b"de41-other"))
    with pytest.raises(LegacyMigrationError, match="already exists"):
        stage(tmp_path, other, workspace, staged.path)


def test_long_destination_name_stages(tmp_path):
    source, workspace = legacy_source(tmp_path)
    destination = tmp_path / "stores" / ("n" * 230 + ".sqlite")
    assert stage(tmp_path, source, workspace, destination).path == destination


@pytest.mark.parametrize("seq", [2, True, 0, 12])
def test_legacy_entry_refuses_a_misdirected_index(tmp_path, seq):
    from pipy_harness.native.durable.legacy_import import (
        LEGACY_ID,
        LegacyImportError,
    )
    from pipy_harness.native.durable.session_core import Session

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    session = Session(
        open_sqlite_storage(
            str(staged.path), mode="open", schema_policy="validate_current"
        )
    )
    try:
        session.commit(
            lambda tx: tx.doc(LEGACY_ID, key="root", seed={}).update({"seq": seq})
        )
    finally:
        session.close()
    storage = open_sqlite_storage(
        str(staged.path), mode="open", schema_policy="validate_current"
    )
    try:
        with pytest.raises(LegacyImportError, match="damaged"):
            legacy_entry(storage, "root")
        with pytest.raises(LegacyImportError, match="damaged"):
            read_import(storage)
    finally:
        storage.close()


def test_staging_ignores_the_umask(tmp_path):
    source, workspace = legacy_source(tmp_path)
    previous = os.umask(0o777)
    try:
        staged = stage(tmp_path, source, workspace)
    finally:
        os.umask(previous)
    assert leftovers(staged.path.parent) == []
    assert staged.path.stat().st_mode & 0o777 == 0o600
    # The identity lock created under that umask still admits the writer.
    NativeSessionTree.open(source).close_writer()
    locks = list((tmp_path / "locks").iterdir())
    assert locks and all(p.stat().st_mode & 0o777 == 0o600 for p in locks)


def test_home_destination_is_expanded_before_it_is_split(tmp_path):
    source, workspace = legacy_source(tmp_path)
    (tmp_path / "HOME").mkdir()
    with pytest.raises(LegacyMigrationError, match="already exists"):
        stage(tmp_path, source, workspace, Path("~"))
    assert not (tmp_path / "~").exists()


def test_oversized_header_number_refuses_as_migration_error(tmp_path):
    source, workspace = legacy_source(tmp_path)
    raw = source.read_bytes()
    source.write_bytes(raw.replace(b'"version":1', b'"version":1' + b"0" * 5000, 1))
    with pytest.raises(LegacyMigrationError):
        stage(tmp_path, source, workspace)
