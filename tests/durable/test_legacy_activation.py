"""DE41 activation: one routing record selects exactly one writable store."""

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from test_legacy_staging import (  # noqa: F401 - autouse isolation fixture
    isolated,
    legacy_source,
    profile,
    stage,
)

from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    activate_staged_session,
    validate_staged_session,
)
from pipy_harness.native.session_routes import (
    RouteRecoveryRequired,
    SessionMigrated,
    read_route,
)
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.session_tree_commands import delete_native_session
from pipy_harness.native.session_writer_fence import LegacyWriterBusy, claim_identity
from pipy_harness.sdk import DurableProductError, open_durable_product_session

IDENTITY = "de41-fixture"


def staged_and_validated(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    validate_staged_session(source, staged.path, workspace=workspace)
    return source, workspace, staged


def product_open(path, workspace):
    async def scenario():
        product = await open_durable_product_session(
            path, workspace=workspace, tools={}
        )
        try:
            # The imported history seeds a context (DE41), so input would be
            # admitted; this refusal comes before the first write, so the
            # store stays unchanged since activation.
            assert product._imported_refusal is None
            with pytest.raises(DurableProductError, match="idle"):
                await product.submit("after activation", when_idle="reject")
        finally:
            await product.close()

    asyncio.run(asyncio.wait_for(scenario(), 15))


def product_refused(path, workspace, code):
    async def scenario():
        await open_durable_product_session(path, workspace=workspace, tools={})

    with pytest.raises(DurableProductError, match=code):
        asyncio.run(asyncio.wait_for(scenario(), 15))


def assert_activated(source, workspace, staged):
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    assert route.path == str(staged.path) and route.sha256 == staged.sha256
    with pytest.raises(SessionMigrated):
        NativeSessionTree.open(source)
    with pytest.raises(SessionMigrated):
        NativeSessionTree.create(
            workspace, session_dir=source.parent, session_id=IDENTITY
        )
    deleted, message = delete_native_session(source, expected_id=IDENTITY)
    assert not deleted and "migrated" in message
    assert source.exists()
    product_open(staged.path, workspace)
    return route


def assert_legacy_writer(source, workspace, staged):
    assert read_route(IDENTITY) is None
    NativeSessionTree.open(source).close_writer()
    product_refused(staged.path, workspace, "staged_import")


def test_activation_switches_the_single_writer(tmp_path):
    source, workspace, staged = staged_and_validated(tmp_path)
    assert_legacy_writer(source, workspace, staged)
    route = activate_staged_session(source, staged.path, workspace=workspace)
    assert route.generation == 1
    assert assert_activated(source, workspace, staged) == route
    # Repeating the migration returns the same binding.
    assert activate_staged_session(source, staged.path, workspace=workspace) == route
    product_open(staged.path, workspace)
    # A second stage of the same session can neither be made nor take over.
    with pytest.raises(LegacyMigrationError, match="already migrated"):
        stage(tmp_path, source, workspace, tmp_path / "stores" / "other.sqlite")
    with pytest.raises(LegacyMigrationError, match="already migrated"):
        activate_staged_session(
            source, tmp_path / "stores" / "other.sqlite", workspace=workspace
        )
    assert read_route(IDENTITY) == route


def test_open_writer_and_second_migrator_block_activation(tmp_path):
    source, workspace, staged = staged_and_validated(tmp_path)
    tree = NativeSessionTree.open(source)
    try:
        with pytest.raises(LegacyWriterBusy):
            activate_staged_session(source, staged.path, workspace=workspace)
    finally:
        tree.close_writer()
    with claim_identity(IDENTITY, exclusive=True):
        with pytest.raises(LegacyWriterBusy):
            activate_staged_session(source, staged.path, workspace=workspace)
    assert_legacy_writer(source, workspace, staged)


def test_owned_destination_blocks_activation(tmp_path):
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, staged = staged_and_validated(tmp_path)
    storage = open_sqlite_storage(
        str(staged.path), mode="open", schema_policy="validate_current"
    )
    try:
        with pytest.raises(LegacyMigrationError, match="in use"):
            activate_staged_session(source, staged.path, workspace=workspace)
    finally:
        storage.close()
    assert_legacy_writer(source, workspace, staged)


def test_changed_source_cannot_be_activated(tmp_path):
    source, workspace, staged = staged_and_validated(tmp_path)
    tree = NativeSessionTree.open(source)
    try:
        tree.append_session_info("after validation")
    finally:
        tree.close_writer()
    with pytest.raises(LegacyMigrationError, match="source changed"):
        activate_staged_session(source, staged.path, workspace=workspace)
    assert read_route(IDENTITY) is None


@pytest.mark.parametrize("damage", [b"{", b'{"version":1}', b"[]"])
def test_damaged_route_refuses_every_writer(tmp_path, damage):
    from pipy_harness.native.session_routes import _route_path

    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)
    _route_path(IDENTITY).write_bytes(damage)
    with pytest.raises(RouteRecoveryRequired):
        NativeSessionTree.open(source)
    product_refused(staged.path, workspace, "recovery_required")
    with pytest.raises(LegacyMigrationError, match="recovery"):
        activate_staged_session(source, staged.path, workspace=workspace)
    deleted, _ = delete_native_session(source, expected_id=IDENTITY)
    assert not deleted and source.exists()


PROCESS = """
import os, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pipy_harness.native.session_migration as migration
import pipy_harness.native.session_routes as routes
cut, tmp = sys.argv[2], Path(sys.argv[3])
def hold(*args):
    print("ready", flush=True)
    # Racing operations run now; then the parent sends SIGKILL.
    threading.Event().wait(60)
    raise AssertionError("SIGKILL was not delivered")
if cut == "before_publish":
    migration.publish_route = hold
elif cut == "replace":
    routes._replace = hold
elif cut == "directory_sync":
    routes._sync_directory = hold
else:
    real_publish = migration.publish_route
    def after(route):
        real_publish(route)
        hold()
    migration.publish_route = after
migration.activate_staged_session(
    tmp / "sessions" / "legacy.jsonl",
    tmp / "stores" / "migrated.sqlite",
    workspace=tmp / "workspace",
)
"""

CUTS = ["before_publish", "replace", "directory_sync", "after_publish"]


@pytest.mark.parametrize("cut", CUTS)
def test_races_and_process_death_at_every_activation_cut(tmp_path, cut):
    source, workspace, staged = staged_and_validated(tmp_path)
    child = subprocess.Popen(
        [sys.executable, "-c", PROCESS, str(Path(__file__).parent), cut, str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "ready\n"
        # The migrator holds the exclusive fence: an already-open writer, a
        # second migrator and a stale picker are all refused at this cut.
        with pytest.raises(LegacyWriterBusy):
            NativeSessionTree.open(source)
        with pytest.raises(LegacyWriterBusy):
            activate_staged_session(source, staged.path, workspace=workspace)
        deleted, _ = delete_native_session(source, expected_id=IDENTITY)
        assert not deleted and source.exists()
        product_refused(staged.path, workspace, "store_guard_held|unavailable")
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL
    published = cut in ("directory_sync", "after_publish")
    if published:
        route = assert_activated(source, workspace, staged)
    else:
        assert_legacy_writer(source, workspace, staged)
        route = activate_staged_session(source, staged.path, workspace=workspace)
    # A retrying migrator gets the same single binding.
    assert activate_staged_session(source, staged.path, workspace=workspace) == route
    assert route.generation == 1
    assert_activated(source, workspace, staged)


def test_selected_store_must_be_the_activated_copy(tmp_path):
    source, workspace = legacy_source(tmp_path)
    copy = source.with_name("copy.jsonl")
    copy.write_bytes(source.read_bytes())
    destination = tmp_path / "stores" / "migrated.sqlite"
    # Another stage of the same session ID, bound to the same final path.
    other = stage(tmp_path, copy, workspace, destination)
    backup = tmp_path / "stores" / "backup.sqlite"
    os.replace(other.path, backup)
    staged = stage(tmp_path, source, workspace, destination)
    activate_staged_session(source, staged.path, workspace=workspace)
    with pytest.raises(LegacyMigrationError, match="already migrated"):
        stage(tmp_path, source, workspace, tmp_path / "stores" / "third.sqlite")
    os.replace(backup, staged.path)
    product_refused(staged.path, workspace, "recovery_required")
    with pytest.raises(LegacyMigrationError, match="recovery"):
        activate_staged_session(source, staged.path, workspace=workspace)
    staged.path.unlink()
    with pytest.raises(LegacyMigrationError, match="recovery"):
        activate_staged_session(source, staged.path, workspace=workspace)
    with pytest.raises(SessionMigrated):
        NativeSessionTree.open(source)


def test_route_is_owner_readable_under_any_umask(tmp_path):
    from pipy_harness.native.session_routes import _route_path

    source, workspace, staged = staged_and_validated(tmp_path)
    previous = os.umask(0o777)
    try:
        activate_staged_session(source, staged.path, workspace=workspace)
    finally:
        os.umask(previous)
    assert _route_path(IDENTITY).stat().st_mode & 0o777 == 0o600
    assert read_route(IDENTITY) is not None
    with pytest.raises(SessionMigrated):
        NativeSessionTree.open(source)


def test_fifo_route_refuses_without_blocking(tmp_path):
    from pipy_harness.native.session_routes import _route_path, route_directory

    source, workspace, staged = staged_and_validated(tmp_path)
    route_directory().mkdir(mode=0o700)
    os.mkfifo(_route_path(IDENTITY), 0o600)
    with pytest.raises(RouteRecoveryRequired):
        NativeSessionTree.open(source)


def test_publication_and_repeat_sync_the_whole_directory_chain(tmp_path, monkeypatch):
    import pipy_harness.native.session_routes as routes

    source, workspace, staged = staged_and_validated(tmp_path)
    synced = []
    real = routes._sync_path
    monkeypatch.setattr(
        routes, "_sync_path", lambda path: (synced.append(path), real(path))
    )
    activate_staged_session(source, staged.path, workspace=workspace)
    lock_root = tmp_path / "locks"
    assert {lock_root / "routes", lock_root} <= set(synced)
    synced.clear()
    # A repeated activation makes the visible record durable before it
    # acknowledges it, as every admission that reads a record does.
    activate_staged_session(source, staged.path, workspace=workspace)
    assert lock_root / "routes" in synced


def test_activation_syncs_the_stage_name_first(tmp_path, monkeypatch):
    import pipy_harness.native.session_migration as migration
    import pipy_harness.native.session_routes as routes

    source, workspace, staged = staged_and_validated(tmp_path)
    order = []
    real_sync, real_publish = migration._sync_directory, migration.publish_route
    monkeypatch.setattr(
        migration, "_sync_directory", lambda p: (order.append(p), real_sync(p))
    )
    monkeypatch.setattr(
        migration,
        "publish_route",
        lambda route: (order.append("publish"), real_publish(route)),
    )
    assert routes.read_route(IDENTITY) is None
    activate_staged_session(source, staged.path, workspace=workspace)
    assert order.index(staged.path.parent) < order.index("publish")


def test_route_to_another_tree_refuses_stage_and_activation(tmp_path):
    from pipy_harness.native.session_routes import Route, publish_route

    source, workspace, staged = staged_and_validated(tmp_path)
    copy = source.with_name("copy.jsonl")
    copy.write_bytes(source.read_bytes())
    with claim_identity(IDENTITY, exclusive=True):
        publish_route(
            Route(IDENTITY, 2, "jsonl", str(copy.resolve()), str(copy), "0" * 64)
        )
    with pytest.raises(LegacyMigrationError, match="another tree"):
        activate_staged_session(source, staged.path, workspace=workspace)
    with pytest.raises(LegacyMigrationError, match="another tree"):
        stage(tmp_path, source, workspace, tmp_path / "stores" / "other.sqlite")
    with pytest.raises(SessionMigrated, match="another tree"):
        NativeSessionTree.open(source)
    NativeSessionTree.open(copy).close_writer()


def test_traversal_only_ancestor_does_not_block_activation(tmp_path, monkeypatch):
    source, workspace, staged = staged_and_validated(tmp_path)
    # Above the lock root's parent nothing needs a sync.
    passage = tmp_path / "passage"
    (passage / "inner" / "locks").mkdir(parents=True, mode=0o700)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(passage / "inner" / "locks"))
    passage.chmod(0o100)
    try:
        activate_staged_session(source, staged.path, workspace=workspace)
        with pytest.raises(SessionMigrated):
            NativeSessionTree.open(source)
    finally:
        passage.chmod(0o700)


def test_unreadable_route_directory_is_repaired(tmp_path):
    from pipy_harness.native.session_routes import route_directory

    source, workspace, staged = staged_and_validated(tmp_path)
    # A publisher killed between mkdir and chmod under umask 0777.
    route_directory().parent.mkdir(mode=0o700, exist_ok=True)
    route_directory().mkdir(mode=0o700)
    route_directory().chmod(0)
    NativeSessionTree.open(source).close_writer()
    assert route_directory().stat().st_mode & 0o777 == 0o700
    route_directory().chmod(0)
    activate_staged_session(source, staged.path, workspace=workspace)
    assert route_directory().stat().st_mode & 0o777 == 0o700


def test_repeat_while_the_selected_store_is_open_reports_in_use(tmp_path):
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)
    storage = open_sqlite_storage(
        str(staged.path), mode="open", schema_policy="validate_current"
    )
    try:
        with pytest.raises(LegacyMigrationError, match="in use"):
            activate_staged_session(source, staged.path, workspace=workspace)
    finally:
        storage.close()


def test_new_lock_root_directories_are_synced_as_they_are_created(
    tmp_path, monkeypatch
):
    from pipy_harness.native.durable import ownership

    synced = []
    real = ownership._sync_directory

    def record(fd):
        synced.append(os.fstat(fd).st_ino)
        real(fd)

    monkeypatch.setattr(ownership, "_sync_directory", record)
    root = tmp_path / "new" / "deeper" / "locks"
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(root))
    claim_identity("fresh").close()
    parents = {p.stat().st_ino for p in (tmp_path, root.parent.parent, root.parent)}
    assert parents <= set(synced)


def test_selected_store_is_never_replaced_or_recreated(tmp_path):
    from pipy_harness.native.session_routes import SessionMigrated as Migrated
    from pipy_harness.native.session_writer_fence import (
        WriterFenceUnavailable,
        guard_replacement,
    )
    from pipy_harness.sdk import create_durable_product_session

    assert issubclass(Migrated, WriterFenceUnavailable)
    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)
    # An export may not overwrite the selected database.
    with pytest.raises(LegacyWriterBusy):
        with guard_replacement(staged.path, published_id="exporter"):
            pass
    moved = staged.path.with_name("moved.sqlite")
    os.replace(staged.path, moved)

    async def create():
        return await create_durable_product_session(
            staged.path, workspace=workspace, profile=profile(tmp_path), tools={}
        )

    with pytest.raises(DurableProductError, match="recovery_required"):
        asyncio.run(create())
    assert not staged.path.exists()
    # Its name is still in use (a lock file stays) and routed.
    with pytest.raises(LegacyMigrationError, match="already exists|selected"):
        _stage_other(tmp_path, source, workspace, staged.path)


def _stage_other(tmp_path, source, workspace, destination):
    other = source.with_name("other-id.jsonl")
    other.write_bytes(source.read_bytes().replace(b"de41-fixture", b"de41-other"))
    return stage(tmp_path, other, workspace, destination)


def test_activation_through_an_alias_records_the_staged_source(tmp_path):
    source, workspace, staged = staged_and_validated(tmp_path)
    alias = source.with_name("alias.jsonl")
    os.link(source, alias)
    route = activate_staged_session(alias, staged.path, workspace=workspace)
    assert route.source == str(source.resolve())
    product_open(staged.path, workspace)
    assert activate_staged_session(source, staged.path, workspace=workspace) == route


def test_missing_or_case_variant_selected_store_needs_recovery(tmp_path):
    from pipy_harness.sdk import create_durable_product_session

    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)
    os.replace(staged.path, staged.path.with_name("aside.sqlite"))
    product_refused(staged.path, workspace, "recovery_required")
    variant = staged.path.with_name(staged.path.name.upper())

    async def create():
        await create_durable_product_session(
            variant, workspace=workspace, profile=profile(tmp_path), tools={}
        )

    # Reserved on either kind of volume: a case-only variant of the name.
    with pytest.raises(DurableProductError, match="recovery_required"):
        asyncio.run(asyncio.wait_for(create(), 15))


def test_fifo_among_routes_fails_closed_without_blocking(tmp_path):
    from pipy_harness.native.session_routes import _route_path, route_directory
    from pipy_harness.sdk import create_durable_product_session

    route_directory().parent.mkdir(mode=0o700, exist_ok=True)
    route_directory().mkdir(mode=0o700)
    os.mkfifo(_route_path("someone-else"), 0o600)
    (tmp_path / "workspace").mkdir()

    async def create():
        await create_durable_product_session(
            tmp_path / "plain.sqlite",
            workspace=tmp_path / "workspace",
            profile=profile(tmp_path),
            tools={},
        )

    with pytest.raises(DurableProductError, match="recovery_required"):
        asyncio.run(asyncio.wait_for(create(), 15))


def test_stage_publication_waits_for_a_replacing_export(tmp_path):
    import threading

    from pipy_harness.native.session_writer_fence import claim_directory

    source, workspace = legacy_source(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    done = []
    with claim_directory(destination.parent, exclusive=True):
        worker = threading.Thread(
            target=lambda: done.append(stage(tmp_path, source, workspace, destination))
        )
        worker.start()
        worker.join(1.0)
        # The export holding the claim keeps the name free until it is done.
        assert worker.is_alive() and not destination.exists()
    worker.join(30)
    assert done and destination.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_unlistable_route_directory_does_not_block_ordinary_durable_stores(tmp_path):
    from pipy_harness.native.session_routes import route_directory
    from pipy_harness.sdk import create_durable_product_session

    (tmp_path / "workspace").mkdir()
    plain = tmp_path / "plain.sqlite"

    async def create():
        product = await create_durable_product_session(
            plain, workspace=tmp_path / "workspace", profile=profile(tmp_path), tools={}
        )
        await product.close()

    async def reopen():
        product = await open_durable_product_session(
            plain, workspace=tmp_path / "workspace", tools={}
        )
        await product.close()

    # A publisher killed between mkdir and chmod under umask 0777.
    route_directory().parent.mkdir(mode=0o700, exist_ok=True)
    route_directory().mkdir(mode=0o700)
    route_directory().chmod(0)
    try:
        asyncio.run(asyncio.wait_for(create(), 15))
        assert route_directory().stat().st_mode & 0o777 == 0o700
        route_directory().chmod(0)
        asyncio.run(asyncio.wait_for(reopen(), 15))
        assert route_directory().stat().st_mode & 0o777 == 0o700
        # Names listable, records not openable.
        (route_directory() / "x.json").write_text("{}")
        route_directory().chmod(0o400)
        with pytest.raises(DurableProductError, match="recovery_required"):
            # The foreign record itself still refuses, after the repair.
            asyncio.run(asyncio.wait_for(reopen(), 15))
        assert route_directory().stat().st_mode & 0o777 == 0o700
        (route_directory() / "x.json").unlink()
        route_directory().chmod(0o400)
        asyncio.run(asyncio.wait_for(reopen(), 15))
    finally:
        route_directory().chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_route_listing_retries_after_a_concurrent_repair(tmp_path, monkeypatch):
    import pipy_harness.native.session_routes as routes

    routes.route_directory().parent.mkdir(mode=0o700, exist_ok=True)
    routes.route_directory().mkdir(mode=0o700)
    routes.route_directory().chmod(0)
    real_listdir, calls = os.listdir, []

    def listdir(path):
        calls.append(path)
        if len(calls) == 1:
            # Another process repairs it right after this listing failed.
            try:
                return real_listdir(path)
            finally:
                routes.route_directory().chmod(0o700)
        return real_listdir(path)

    monkeypatch.setattr(routes, "_repair_directory", lambda _d: False)
    monkeypatch.setattr(routes.os, "listdir", listdir)
    try:
        assert routes.routes_selecting(tmp_path / "plain.sqlite") == []
    finally:
        routes.route_directory().chmod(0o700)
    assert len(calls) == 2
