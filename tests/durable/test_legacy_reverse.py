"""DE41 guarded reverse migration: reselect the frozen tree before new writes."""

import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from test_legacy_activation import (
    IDENTITY,
    assert_activated,
    product_refused,
    staged_and_validated,
)
from test_legacy_staging import isolated  # noqa: F401 - autouse isolation fixture

from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    activate_staged_session,
    reverse_migration,
)
from pipy_harness.native.session_routes import SessionMigrated, read_route
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.session_tree_commands import delete_native_session
from pipy_harness.native.session_writer_fence import LegacyWriterBusy


def activated(tmp_path):
    source, workspace, staged = staged_and_validated(tmp_path)
    route = activate_staged_session(source, staged.path, workspace=workspace)
    return source, workspace, staged, route


def assert_reversed(source, workspace, staged, generation):
    route = read_route(IDENTITY)
    assert route is not None and route.store == "jsonl"
    assert route.path == str(source.resolve()) and route.generation == generation
    product_refused(staged.path, workspace, "staged_import")
    tree = NativeSessionTree.open(source)
    tree.close_writer()
    return route


def test_reverse_reselects_the_frozen_tree(tmp_path):
    source, workspace, staged, _ = activated(tmp_path)
    route = reverse_migration(source, staged.path, workspace=workspace)
    assert assert_reversed(source, workspace, staged, 2) == route
    # Repeating it returns the same record; the record is never deleted.
    assert reverse_migration(source, staged.path, workspace=workspace) == route
    # The unchanged tree can be activated again with the next generation.
    again = activate_staged_session(source, staged.path, workspace=workspace)
    assert again.generation == 3
    assert_activated(source, workspace, staged)


def test_reverse_requires_an_activated_session(tmp_path):
    source, workspace, staged = staged_and_validated(tmp_path)
    with pytest.raises(LegacyMigrationError, match="not migrated"):
        reverse_migration(source, staged.path, workspace=workspace)
    assert read_route(IDENTITY) is None


def test_reverse_refuses_a_changed_frozen_tree(tmp_path):
    source, workspace, staged, route = activated(tmp_path)
    # Only a writer outside the fence (an older binary) can change it now.
    with source.open("a") as handle:
        handle.write(
            '{"type":"session_info","id":"late","parentId":"name",'
            '"timestamp":"2026-01-01T00:00:00Z","name":"late"}\n'
        )
    with pytest.raises(LegacyMigrationError, match="frozen native session changed"):
        reverse_migration(source, staged.path, workspace=workspace)
    assert read_route(IDENTITY) == route


def test_reverse_refuses_new_durable_writes(tmp_path):
    from test_legacy_validation import commit

    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.records import OMITTED
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    source, workspace, staged, route = activated(tmp_path)
    storage = open_sqlite_storage(
        str(staged.path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, staged.path, workspace.resolve())["conversation"]
    finally:
        storage.close()
    commit(
        staged.path,
        lambda tx: tx.create_submission(
            {
                "conversationId": cid,
                "type": "input",
                "status": "queued",
                "requestId": OMITTED,
            }
        ),
    )
    with pytest.raises(LegacyMigrationError, match="new writes"):
        reverse_migration(source, staged.path, workspace=workspace)
    assert read_route(IDENTITY) == route


def test_open_product_session_and_other_store_refuse_reverse(tmp_path):
    import asyncio

    from pipy_harness.sdk import open_durable_product_session

    source, workspace, staged, route = activated(tmp_path)

    async def scenario():
        product = await open_durable_product_session(
            staged.path, workspace=workspace, tools={}
        )
        try:
            with pytest.raises(LegacyMigrationError, match="in use"):
                await asyncio.to_thread(
                    reverse_migration, source, staged.path, workspace=workspace
                )
        finally:
            await product.close()

    asyncio.run(asyncio.wait_for(scenario(), 15))
    with pytest.raises(LegacyMigrationError, match="another store"):
        reverse_migration(
            source, tmp_path / "stores" / "other.sqlite", workspace=workspace
        )
    assert read_route(IDENTITY) == route


PROCESS = """
import sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import pipy_harness.native.session_migration as migration
import pipy_harness.native.session_routes as routes
cut, tmp = sys.argv[2], Path(sys.argv[3])
def hold(*args):
    print("ready", flush=True)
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
migration.reverse_migration(
    tmp / "sessions" / "legacy.jsonl",
    tmp / "stores" / "migrated.sqlite",
    workspace=tmp / "workspace",
)
"""


@pytest.mark.parametrize(
    "cut", ["before_publish", "replace", "directory_sync", "after_publish"]
)
def test_races_and_process_death_at_every_reverse_cut(tmp_path, cut):
    source, workspace, staged, route = activated(tmp_path)
    child = subprocess.Popen(
        [sys.executable, "-c", PROCESS, str(Path(__file__).parent), cut, str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "ready\n"
        with pytest.raises(LegacyWriterBusy):
            NativeSessionTree.open(source)
        with pytest.raises(LegacyWriterBusy):
            reverse_migration(source, staged.path, workspace=workspace)
        with pytest.raises(LegacyWriterBusy):
            activate_staged_session(source, staged.path, workspace=workspace)
        deleted, _ = delete_native_session(source, expected_id=IDENTITY)
        assert not deleted and source.exists()
        product_refused(staged.path, workspace, "store_guard_held|unavailable")
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL
    if cut in ("directory_sync", "after_publish"):
        reversed_route = assert_reversed(source, workspace, staged, 2)
    else:
        assert read_route(IDENTITY) == route
        assert_activated(source, workspace, staged)
        reversed_route = reverse_migration(source, staged.path, workspace=workspace)
    assert reverse_migration(source, staged.path, workspace=workspace) == (
        reversed_route
    )
    assert_reversed(source, workspace, staged, 2)


def test_any_commit_after_activation_refuses_reverse(tmp_path):
    from test_legacy_validation import commit

    from pipy_harness.native.durable.recovery_catalog import HEADER

    source, workspace, staged, route = activated(tmp_path)
    commit(staged.path, lambda tx: tx.doc(HEADER).update({"selection": ["x"]}))
    # A store with writes is only reselected through a proven export, which
    # needs a valid product header.
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        reverse_migration(source, staged.path, workspace=workspace)
    assert read_route(IDENTITY) == route


def test_product_open_alone_keeps_reverse_possible(tmp_path):
    from test_legacy_activation import product_open

    source, workspace, staged, _ = activated(tmp_path)
    product_open(staged.path, workspace)
    product_open(staged.path, workspace)
    reverse_migration(source, staged.path, workspace=workspace)
    assert_reversed(source, workspace, staged, 2)


def test_reversed_route_admits_only_the_selected_tree(tmp_path):
    source, workspace, staged, _ = activated(tmp_path)
    copy = source.with_name("copy.jsonl")
    copy.write_bytes(source.read_bytes())
    reverse_migration(source, staged.path, workspace=workspace)
    # Another spelling of the selected file is the same tree.
    alias = source.parent / ".." / source.parent.name / source.name
    NativeSessionTree.open(alias).close_writer()
    with pytest.raises(SessionMigrated, match="another tree"):
        NativeSessionTree.open(copy)
    with pytest.raises(SessionMigrated, match="another tree"):
        NativeSessionTree.create(
            workspace, session_dir=source.parent, session_id=IDENTITY
        )


def test_reverse_syncs_the_tree_before_publishing(tmp_path, monkeypatch):
    import pipy_harness.native.session_migration as migration

    source, workspace, staged, _ = activated(tmp_path)
    order = []
    real_sync, real_publish = migration._sync_tree, migration.publish_route
    monkeypatch.setattr(
        migration, "_sync_tree", lambda p: (order.append(p), real_sync(p))
    )
    monkeypatch.setattr(
        migration,
        "publish_route",
        lambda route: (order.append("publish"), real_publish(route)),
    )
    reverse_migration(source, staged.path, workspace=workspace)
    assert order == [source.resolve(), "publish"]


def test_route_without_commit_baseline_refuses_reverse(tmp_path):
    from dataclasses import replace

    from pipy_harness.native.session_routes import publish_route
    from pipy_harness.native.session_writer_fence import claim_identity

    source, workspace, staged, route = activated(tmp_path)
    with claim_identity(IDENTITY, exclusive=True):
        publish_route(replace(route, seq=None))
    with pytest.raises(LegacyMigrationError, match="predates commit tracking"):
        reverse_migration(source, staged.path, workspace=workspace)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_reverse_refuses_a_tree_that_cannot_be_appended_to(tmp_path):
    source, workspace, staged, route = activated(tmp_path)
    source.chmod(0o400)
    try:
        with pytest.raises(LegacyMigrationError, match="appended"):
            reverse_migration(source, staged.path, workspace=workspace)
    finally:
        source.chmod(0o600)
    assert read_route(IDENTITY) == route


def test_case_variant_of_the_selected_tree_is_the_same_tree(tmp_path):
    source, workspace, staged, _ = activated(tmp_path)
    variant = source.with_name(source.name.upper())
    if not variant.exists():
        pytest.skip("case-sensitive filesystem")
    route = reverse_migration(variant, staged.path, workspace=workspace)
    assert route.store == "jsonl"
    NativeSessionTree.open(variant).close_writer()
    assert reverse_migration(source, staged.path, workspace=workspace) == route


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_traversal_only_ancestor_does_not_block_reverse(tmp_path):
    # pipy never creates a directory it cannot list, so it needs no sync.
    passage = tmp_path / "passage"
    base = passage / "inner"
    base.mkdir(parents=True)
    source, workspace, staged, _ = activated(base)
    passage.chmod(0o100)
    try:
        reverse_migration(source, staged.path, workspace=workspace)
        assert_reversed(source, workspace, staged, 2)
    finally:
        passage.chmod(0o700)


def test_reselected_tree_can_be_deleted_again(tmp_path, monkeypatch):
    import shutil

    source, workspace, staged, _ = activated(tmp_path)
    copy = source.with_name("copy.jsonl")
    copy.write_bytes(source.read_bytes())
    reverse_migration(source, staged.path, workspace=workspace)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    # A copy with the same session ID is still not the selected tree.
    deleted, message = delete_native_session(copy, expected_id=IDENTITY)
    assert not deleted and "another tree" in message and copy.exists()
    deleted, message = delete_native_session(source, expected_id=IDENTITY)
    assert deleted, message
    assert not source.exists()


def test_reselected_tree_is_never_replaced_by_an_export(tmp_path):
    from pipy_harness.native.session_writer_fence import guard_replacement

    source, workspace, staged, _ = activated(tmp_path)
    reverse_migration(source, staged.path, workspace=workspace)
    before = source.read_bytes()
    # An HTML export publishes no session ID; a JSONL export publishes one.
    for published in (None, IDENTITY, "another-session"):
        with pytest.raises(SessionMigrated, match="not replaced|another tree"):
            with guard_replacement(source, published_id=published):
                pass
    with pytest.raises(SessionMigrated, match="selects this tree"):
        with guard_replacement(source):
            pass
    assert source.read_bytes() == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_traversal_only_tree_directory_refuses_reverse(tmp_path):
    source, workspace, staged, route = activated(tmp_path)
    # A native writer could not take its directory claim there.
    source.parent.chmod(0o100)
    try:
        with pytest.raises(LegacyMigrationError, match="synced"):
            reverse_migration(source, staged.path, workspace=workspace)
    finally:
        source.parent.chmod(0o700)
    assert read_route(IDENTITY) == route


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_writable_unlistable_ancestor_refuses_reverse(tmp_path):
    # Native creation under umask 0477 leaves such a directory unsynced.
    passage = tmp_path / "passage"
    base = passage / "inner"
    base.mkdir(parents=True)
    source, workspace, staged, route = activated(base)
    passage.chmod(0o300)
    try:
        with pytest.raises(LegacyMigrationError, match="synced"):
            reverse_migration(source, staged.path, workspace=workspace)
    finally:
        passage.chmod(0o700)
    assert read_route(IDENTITY) == route


@pytest.mark.skipif(
    sys.platform != "darwin" or os.geteuid() == 0, reason="macOS ACLs as a user"
)
def test_acl_writable_traversal_only_ancestor_refuses_reverse(tmp_path):
    import pwd

    passage = tmp_path / "passage"
    base = passage / "inner"
    base.mkdir(parents=True)
    source, workspace, staged, route = activated(base)
    user = pwd.getpwuid(os.getuid()).pw_name
    # Mode bits say traversal only; the ACL still lets pipy create entries.
    subprocess.run(
        ["chmod", "+a", f"user:{user} allow add_file,add_subdirectory", passage],
        check=True,
    )
    passage.chmod(0o100)
    try:
        with pytest.raises(LegacyMigrationError, match="synced"):
            reverse_migration(source, staged.path, workspace=workspace)
    finally:
        passage.chmod(0o700)
        subprocess.run(["chmod", "-N", passage], check=True)
    assert read_route(IDENTITY) == route
