"""DE44a: one ordinary selector over JSONL trees and born-durable SQLite stores."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_legacy_staging import FIXTURE, profile

from pipy_harness import durable_viewer
from pipy_harness.native.durable import sqlite_connection
from pipy_harness.native.session_activity import marker_path, read_activity
from pipy_harness.native.session_discovery import (
    UNRANKED,
    DiscoveryBusy,
    SessionIdentityTaken,
    create_session_store,
    discover_sessions,
)
from pipy_harness.native.session_migration import (
    activate_staged_session,
    reverse_migration,
    stage_legacy_session,
    validate_staged_session,
)
from pipy_harness.native.session_policy import (
    RELEASED_DURABLE_DEFAULT,
    DurableDefaultInvalid,
    read_durable_default,
)
from pipy_harness.native.session_routes import _route_path, read_route, route_time
from pipy_harness.native.session_selection import (
    SessionRequest,
    SessionSelectionRefused,
    select_session,
    session_request,
)
from pipy_harness.native.session_tree import (
    NativeSessionTree,
    default_native_session_dir,
    native_sessions_root,
)
from pipy_harness.sdk import (
    DurableProductError,
    create_durable_product_session,
    open_durable_product_session,
)

LEGACY = "de41-fixture"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("PIPY_DURABLE_DEFAULT", raising=False)


def workspace_of(tmp_path: Path, name: str = "workspace") -> Path:
    workspace = tmp_path / name
    workspace.mkdir(exist_ok=True)
    return workspace.resolve()


def bucket_of(workspace: Path) -> Path:
    return default_native_session_dir(workspace, sessions_root=native_sessions_root())


def run(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 15))


def born(tmp_path: Path, workspace: Path, sid: str, *, opened: bool = True) -> Path:
    """Create a born-durable store; ``opened`` also opens and closes it once."""
    path = create_session_store(
        bucket_of(workspace),
        sid,
        workspace=workspace,
        profile=profile(tmp_path),
        tools={},
    )
    if opened:
        reopen(path, workspace)
    return path


def reopen(path: Path, workspace: Path) -> None:
    async def scenario() -> None:
        product = await open_durable_product_session(
            path, workspace=workspace, tools={}
        )
        await product.close()

    run(scenario())


def legacy(workspace: Path, sid: str, mtime: float) -> Path:
    tree = NativeSessionTree.create(
        workspace, session_dir=bucket_of(workspace), session_id=sid
    )
    tree.append_session_info(f"name {sid}")
    tree.close_writer()
    assert tree.path is not None
    os.utime(tree.path, (mtime, mtime))
    return tree.path


def migrated_source(tmp_path: Path, workspace: Path) -> Path:
    """The DE41 fixture tree, placed in the workspace bucket."""
    raw = FIXTURE.read_bytes().replace(
        b'"cwd":"/synthetic"', b'"cwd":' + json.dumps(str(workspace)).encode()
    )
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True, exist_ok=True)
    source = bucket / f"2026-01-01T00-00-00-000000+00-00_{LEGACY}.jsonl"
    source.write_bytes(raw)
    os.utime(source, (1000.0, 1000.0))
    return source


def activate(tmp_path: Path, workspace: Path, destination: Path) -> Path:
    source = migrated_source(tmp_path, workspace)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage_legacy_session(
        source, destination, workspace=workspace, profile=profile(tmp_path), tools={}
    )
    validate_staged_session(source, destination, workspace=workspace)
    activate_staged_session(source, destination, workspace=workspace)
    return source


def select(tmp_path, workspace, durable, confirm_fork=None, **flags):
    return select_session(
        workspace, session_request(**flags), durable=durable, confirm_fork=confirm_fork
    )


def agree(_candidate) -> bool:
    return True


# -- switch --------------------------------------------------------------------


def test_switch_reads_exactly_zero_or_one_and_defaults_to_the_released_value():
    # DE44h: the released default is durable.
    assert RELEASED_DURABLE_DEFAULT is True
    assert read_durable_default({}) is True
    assert read_durable_default() is True
    assert read_durable_default({"PIPY_DURABLE_DEFAULT": "0"}) is False
    assert read_durable_default({"PIPY_DURABLE_DEFAULT": "1"}) is True
    for value in ("", "true", "2", " 1", "yes"):
        with pytest.raises(DurableDefaultInvalid) as refused:
            read_durable_default({"PIPY_DURABLE_DEFAULT": value})
        assert "0 or 1" in str(refused.value)


# -- the ordinary selector table -----------------------------------------------

# DE44h: the table under each value of the switch, the variable absent
# included; each test gets the policy an entry point reads from it.
POLICIES = [
    pytest.param("0", id="0"),
    pytest.param("1", id="1"),
    pytest.param(None, id="absent"),
]


@pytest.fixture
def durable(request, monkeypatch) -> bool:
    if request.param is None:
        monkeypatch.delenv("PIPY_DURABLE_DEFAULT", raising=False)
    else:
        monkeypatch.setenv("PIPY_DURABLE_DEFAULT", request.param)
    return read_durable_default()


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
def test_new_and_ephemeral_follow_the_policy(tmp_path, durable):
    workspace = workspace_of(tmp_path)
    new = select(tmp_path, workspace, durable)
    assert new.action == "new" and new.kind == ("sqlite" if durable else "jsonl")
    assert new.bucket == bucket_of(workspace) and new.session_id
    if durable:
        assert new.path is not None and new.path.parent == new.bucket
        assert new.path.name.endswith(f"_{new.session_id}.sqlite")
    gone = select(tmp_path, workspace, durable, no_session=True)
    assert (gone.action, gone.kind) == ("ephemeral", "memory" if durable else "none")
    # -c and non-interactive -r create when there is nothing to continue.
    for flag in ("continue_recent", "resume"):
        made = select(tmp_path, workspace, durable, **{flag: True})
        assert made.action == "new" and made.kind == new.kind
    # Nothing was written by selection.
    assert not bucket_of(workspace).exists()


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
def test_latest_ranks_both_kinds_and_legacy_latest_needs_a_choice(tmp_path, durable):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "durable-one")
    marked = read_activity(store)
    assert marked is not None and marked.identity == "durable-one"
    older = legacy(workspace, "legacy-old", marked.time - 100)
    for flag in ("continue_recent", "resume"):
        chosen = select(tmp_path, workspace, durable, **{flag: True})
        assert (chosen.action, chosen.kind, chosen.path) == ("open", "sqlite", store)
    newer = legacy(workspace, "legacy-new", marked.time + 100)
    assert [c.session_id for c in discover_sessions(bucket_of(workspace))] == [
        "legacy-new",
        "durable-one",
        "legacy-old",
    ]
    if durable:
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, durable, continue_recent=True)
        assert refused.value.reason == "legacy_choice_required"
        assert "--session" in str(refused.value)
    else:
        chosen = select(tmp_path, workspace, durable, continue_recent=True)
        assert (chosen.kind, chosen.path) == ("jsonl", newer)
    # A deliberate selection opens a legacy tree under either policy.
    for ref in ("legacy-old", "legacy-o", str(older)):
        chosen = select(tmp_path, workspace, durable, session=ref)
        assert (chosen.action, chosen.kind, chosen.path) == ("open", "jsonl", older)


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
def test_session_reference_prefix_and_ambiguity_cover_both_kinds(tmp_path, durable):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "abc-store")
    legacy(workspace, "abc-tree", 5.0)
    for ref in ("abc-store", "abc-s", str(store)):
        chosen = select(tmp_path, workspace, durable, session=ref)
        assert (chosen.action, chosen.kind, chosen.path) == ("open", "sqlite", store)
        assert chosen.session_id == "abc-store"
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, durable, session="abc")
    assert refused.value.reason == "ambiguous"
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, durable, session="zzz")
    assert refused.value.reason == "not_found"
    # A stale picker choice: the row showed another identity.
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, durable, session=str(store), expected_id="other")
    assert refused.value.reason == "replaced"


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
def test_session_id_opens_either_kind_or_creates_with_the_policy(tmp_path, durable):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "exact-store")
    tree = legacy(workspace, "exact-tree", 5.0)
    chosen = select(tmp_path, workspace, durable, session_id="exact-store")
    assert (chosen.action, chosen.kind, chosen.path) == ("open", "sqlite", store)
    chosen = select(tmp_path, workspace, durable, session_id="exact-tree")
    assert (chosen.action, chosen.kind, chosen.path) == ("open", "jsonl", tree)
    made = select(tmp_path, workspace, durable, session_id="exact")
    assert made.action == "new" and made.session_id == "exact"
    assert made.kind == ("sqlite" if durable else "jsonl")
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, durable, session_id="../escape")
    assert refused.value.reason == "invalid"


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
def test_fork_child_kind_follows_its_source(tmp_path, durable):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "fork-store")
    tree = legacy(workspace, "fork-tree", 5.0)
    child = select(tmp_path, workspace, durable, fork="fork-store")
    assert (child.action, child.kind) == ("fork", "sqlite")
    assert child.source is not None and child.source.path == store
    child = select(tmp_path, workspace, durable, fork=str(tree), session_id="kid")
    assert (child.action, child.session_id) == ("fork", "kid")
    assert child.kind == ("sqlite" if durable else "jsonl")
    assert child.source is not None and child.source.path == tree
    for taken in ("fork-store", "fork-tree"):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, durable, fork="fork-tree", session_id=taken)
        assert refused.value.reason == "exists"


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
def test_foreign_workspace_match_asks_before_forking(tmp_path, durable):
    here = workspace_of(tmp_path)
    there = workspace_of(tmp_path, "elsewhere")
    store = born(tmp_path, there, "foreign-store")
    asked = []

    def decline(candidate):
        asked.append(candidate.session_id)
        return False

    with pytest.raises(SessionSelectionRefused) as refused:
        select_session(
            here,
            SessionRequest("session", "foreign"),
            durable=durable,
            confirm_fork=decline,
        )
    assert refused.value.reason == "aborted" and asked == ["foreign-store"]
    # Without a way to ask, the implicit copy is declined.
    with pytest.raises(SessionSelectionRefused) as refused:
        select_session(here, SessionRequest("session", "foreign"), durable=durable)
    assert refused.value.reason == "aborted"
    # An explicit --fork needs no confirmation.
    forked = select(tmp_path, here, durable, fork="foreign")
    assert forked.action == "fork" and forked.source is not None
    assert forked.source.path == store
    child = select_session(
        here,
        SessionRequest("session", "foreign"),
        durable=durable,
        confirm_fork=lambda _candidate: True,
    )
    assert (child.action, child.kind, child.bucket) == (
        "fork",
        "sqlite",
        bucket_of(here),
    )
    assert child.source is not None and child.source.path == store


def test_option_conflicts_match_the_ordinary_cli():
    with pytest.raises(SessionSelectionRefused, match="--fork cannot be combined"):
        session_request(fork="x", continue_recent=True)
    with pytest.raises(SessionSelectionRefused, match="--session-id cannot be"):
        session_request(session_id="x", session="y", no_session=True)
    assert session_request(fork="x", session_id="y") == SessionRequest("fork", "x", "y")
    assert session_request(continue_recent=True, resume=True).mode == "continue"
    assert session_request().mode == "new"


def test_session_dir_overrides_the_root(tmp_path):
    workspace = workspace_of(tmp_path)
    custom = tmp_path / "custom-root"
    chosen = select_session(
        workspace, SessionRequest("new"), durable=True, sessions_root=custom
    )
    assert chosen.bucket.parent == custom


# -- reservation ---------------------------------------------------------------


def make(tmp_path, bucket, sid, path=None, workspace=None):
    return create_session_store(
        bucket,
        sid,
        workspace=workspace or workspace_of(tmp_path),
        profile=profile(tmp_path),
        tools={},
        path=path,
    )


def test_one_identity_is_one_session_of_either_kind(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    store = born(tmp_path, workspace, "only-one")
    # A duplicate create of either kind is refused under the directory claim.
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, bucket, "only-one")
    with pytest.raises(SessionIdentityTaken):
        NativeSessionTree.create(workspace, session_dir=bucket, session_id="only-one")
    tree = legacy(workspace, "tree-one", 5.0)
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, bucket, "tree-one")
    # Two native creators of one ID: the second is refused under the claim,
    # also when the first tree was renamed (identity by header, as listed).
    tree.rename(bucket / "imported.jsonl")
    with pytest.raises(SessionIdentityTaken):
        NativeSessionTree.create(workspace, session_dir=bucket, session_id="tree-one")
    # A moved store binds its old name: discovery does not list it, so its
    # identity is free under the same rule.
    store.rename(bucket / "renamed.sqlite")
    assert "only-one" not in [c.session_id for c in discover_sessions(bucket)]
    NativeSessionTree.create(
        workspace, session_dir=bucket, session_id="only-one"
    ).close_writer()
    assert sorted(p.name for p in bucket.iterdir() if p.name.startswith(".")) == []


def test_concurrent_creators_of_one_identity_publish_once(tmp_path):
    import threading

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    outcomes = []
    gate = threading.Barrier(3)

    def create():
        gate.wait(5)
        try:
            outcomes.append(make(tmp_path, bucket, "raced"))
        except SessionIdentityTaken:
            outcomes.append("taken")

    threads = [threading.Thread(target=create) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(map(str, outcomes)).count("taken") == 2
    assert [c.session_id for c in discover_sessions(bucket)] == ["raced"]
    assert sorted(p.name for p in bucket.iterdir() if p.name.startswith(".")) == []


def test_a_selected_new_store_is_created_with_its_chosen_name(tmp_path):
    workspace = workspace_of(tmp_path)
    chosen = select(tmp_path, workspace, True, session_id="chosen")
    assert chosen.action == "new" and chosen.path is not None
    made = make(tmp_path, chosen.bucket, "chosen", chosen.path)
    assert made == chosen.path
    # A lost create acknowledgement: selecting the ID again opens the store,
    # which has zero inputs and no marker yet.
    again = select(tmp_path, workspace, True, session_id="chosen")
    assert (again.action, again.path, again.session_id) == ("open", made, "chosen")
    assert read_activity(made) is None
    with pytest.raises(ValueError, match="does not match"):
        make(tmp_path, chosen.bucket, "other", chosen.path)
    # A hidden name could never be found again, so it is not accepted.
    with pytest.raises(ValueError, match="does not match"):
        make(tmp_path, chosen.bucket, "hidden", chosen.bucket / ".x_hidden.sqlite")


def test_an_open_checks_the_selected_identity_under_the_lease(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "first")
    for suffix in ("", "-wal", "-shm", ".lock", "-wal-shm", "-active"):
        Path(f"{store}{suffix}").unlink(missing_ok=True)

    from pipy_harness.durable_product_store import create_bound_store

    create_bound_store(
        store,
        store,
        workspace=workspace,
        profile=profile(tmp_path),
        request_template=None,
        tools={},
        session_id="second",
    )

    async def opened(expected):
        product = await open_durable_product_session(
            store, workspace=workspace, tools={}, expected_binding=expected
        )
        await product.close()

    with pytest.raises(DurableProductError, match="stale"):
        run(opened(("first", None)))
    with pytest.raises(DurableProductError, match="stale"):
        run(opened(("second", 1)))
    with pytest.raises(DurableProductError, match="stale"):
        run(opened((None, None)))
    for invalid in ((None, 1), ("second",), "second", ("second", "1")):
        with pytest.raises(DurableProductError, match="invalid_request"):
            run(opened(invalid))
    run(opened(("second", None)))
    run(opened(None))


def test_a_creator_never_takes_an_existing_store_name(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "named")
    raw = store.read_bytes()
    clash = store.with_name(store.name.replace("_named", "_named"))
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, store.parent, "named", clash)
    assert store.read_bytes() == raw
    with pytest.raises(ValueError):
        make(tmp_path, store.parent, "../x")


def test_symlinked_and_hidden_names_are_not_candidates(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "real")
    bucket = bucket_of(workspace)
    (bucket / "2026-01-01_alias.sqlite").symlink_to(store)
    (bucket / ".pipy-stage-x.sqlite").write_bytes(store.read_bytes())
    assert [c.session_id for c in discover_sessions(bucket)] == ["real"]


# -- routed identities ---------------------------------------------------------


@pytest.mark.parametrize("inside", [True, False])
def test_a_migrated_identity_is_one_candidate_in_its_source_bucket(tmp_path, inside):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = (
        bucket / "migrated.sqlite"
        if inside
        else tmp_path / "stores" / "migrated.sqlite"
    )
    source = activate(tmp_path, workspace, destination)
    route = read_route(LEGACY)
    assert route is not None and route.generation == 1
    found = discover_sessions(bucket)
    assert [(c.session_id, c.kind, c.path, c.listed) for c in found] == [
        (LEGACY, "sqlite", destination, source)
    ]
    # Discovered right after route publication: ranked by activation's marker.
    marker = read_activity(destination)
    assert marker is not None and marker.generation == 1
    assert found[0].rank == marker.time
    for flags in (
        {"session": LEGACY},
        {"session": "de41"},
        {"session": str(source)},
        {"session_id": LEGACY},
        {"continue_recent": True},
        {"resume": True},
    ):
        for durable in (False, True):
            chosen = select(tmp_path, workspace, durable, **flags)
            assert (chosen.action, chosen.kind, chosen.path) == (
                "open",
                "sqlite",
                destination,
            ), flags
            assert chosen.generation == 1
    # After reverse the frozen tree is selected again; the store is not listed.
    reverse_migration(source, destination, workspace=workspace)
    found = discover_sessions(bucket)
    assert [(c.kind, c.path) for c in found] == [("jsonl", source)]
    chosen = select(tmp_path, workspace, False, continue_recent=True)
    assert (chosen.kind, chosen.path) == ("jsonl", source)
    with pytest.raises(DurableProductError, match="staged_import"):
        reopen(destination, workspace)


def test_routed_ranking_falls_back_to_the_route_record_then_follows_writes(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = tmp_path / "stores" / "migrated.sqlite"
    activate(tmp_path, workspace, destination)
    # Activated before this slice: no marker, ranked by its route record.
    marker_path(destination).unlink()
    (found,) = discover_sessions(bucket)
    assert found.rank == route_time(LEGACY)
    other = legacy(workspace, "between", found.rank + 50)
    assert discover_sessions(bucket)[0].listed == other
    # Its first writer open and close record a marker that ranks it again.
    reopen(destination, workspace)
    marker = read_activity(destination)
    assert marker is not None and marker.generation == 1
    assert marker.time > found.rank
    os.utime(other, (marker.time - 1, marker.time - 1))
    assert discover_sessions(bucket)[0].path == destination


def test_reactivation_ignores_the_marker_of_an_earlier_generation(
    tmp_path, monkeypatch
):
    from pipy_harness.native import session_migration

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    reverse_migration(source, destination, workspace=workspace)
    stale = read_activity(destination)
    assert stale is not None and stale.generation == 1
    # Cut between route publication and marker replacement.
    monkeypatch.setattr(session_migration, "record_or_report", lambda *a: None)
    route = activate_staged_session(source, destination, workspace=workspace)
    assert route.generation == 3 and read_activity(destination) == stale
    (found,) = discover_sessions(bucket)
    assert (found.kind, found.generation) == ("sqlite", 3)
    assert found.rank == route_time(LEGACY)


def test_a_damaged_route_is_one_candidate_that_refuses(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    _route_path(LEGACY).write_text("{damaged")
    (found,) = discover_sessions(bucket)
    assert found.recovery == "recovery_required" and found.listed == source
    for flags in ({"continue_recent": True}, {"session": LEGACY}, {"fork": LEGACY}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, **flags)
        assert refused.value.reason == "recovery_required"


# -- unmarked stores -----------------------------------------------------------


def test_a_store_restored_without_its_marker_ranks_oldest_until_reopened(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    store = born(tmp_path, workspace, "restored")
    marker_path(store).unlink()
    older = legacy(workspace, "ancient", 1.0)
    found = discover_sessions(bucket)
    assert [(c.session_id, c.rank) for c in found] == [
        ("ancient", 1.0),
        ("restored", UNRANKED),
    ]
    # Still reachable by ID, prefix and path.
    for ref in ("restored", "rest", str(store)):
        assert select(tmp_path, workspace, True, session=ref).path == store
    reopen(store, workspace)
    assert discover_sessions(bucket)[0].path == store
    assert older.exists()


def test_routed_aliases_and_generations_bind_one_identity(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    (bucket / f"2026-02-01T00-00-00-000000+00-00_{LEGACY}.jsonl").symlink_to(source)
    found = discover_sessions(bucket)
    assert [(c.session_id, c.listed) for c in found] == [(LEGACY, source)]
    chosen = select(tmp_path, workspace, True, session_id=LEGACY)
    assert (chosen.path, chosen.generation) == (destination, 1)
    # An exact path through a link elsewhere reaches the frozen tree too.
    outside = tmp_path / "outside-link.jsonl"
    outside.symlink_to(source)
    hard = tmp_path / "outside-hard.jsonl"
    os.link(source, hard)
    for linked in (outside, hard):
        chosen = select(tmp_path, workspace, True, session=str(linked))
        assert (chosen.kind, chosen.path, chosen.generation) == (
            "sqlite",
            destination,
            1,
        )

    async def opened(generation):
        product = await open_durable_product_session(
            destination,
            workspace=workspace,
            tools={},
            expected_binding=(LEGACY, generation),
        )
        await product.close()

    with pytest.raises(DurableProductError, match="stale"):
        run(opened(None))
    with pytest.raises(DurableProductError, match="stale"):
        run(opened(2))
    run(opened(1))


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_listing_never_repairs_an_unreadable_routes_directory(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    routes = _route_path(LEGACY).parent
    os.chmod(routes, 0)
    try:
        (found,) = discover_sessions(bucket)
        assert found.recovery == "recovery_required"
        assert os.stat(routes).st_mode & 0o777 == 0
    finally:
        os.chmod(routes, 0o700)


def test_a_routed_identity_is_listed_once_across_buckets(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    elsewhere = bucket_of(workspace_of(tmp_path, "other"))
    elsewhere.mkdir(parents=True)
    os.link(source, elsewhere / source.name)
    os.link(source, bucket / f"2026-03-01T00-00-00-000000+00-00_{LEGACY}.jsonl")
    assert [c.listed for c in discover_sessions(bucket)] == [source]
    assert discover_sessions(elsewhere) == []


def test_exact_store_paths_hand_the_writer_what_it_must_find(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    destination = tmp_path / "stores" / "migrated.sqlite"
    activate(tmp_path, workspace, destination)
    explicit = tmp_path / "stores" / "explicit.sqlite"

    async def create_explicit():
        product = await create_durable_product_session(
            explicit, workspace=workspace, profile=profile(tmp_path), tools={}
        )
        await product.close()

    run(create_explicit())
    for path, expected in ((destination, (LEGACY, 1)), (explicit, (None, None))):
        chosen = select(tmp_path, workspace, True, session=str(path))
        assert (chosen.action, chosen.kind, chosen.path) == ("open", "sqlite", path)
        assert (chosen.session_id, chosen.generation) == expected

        async def opened():
            product = await open_durable_product_session(
                path,
                workspace=workspace,
                tools={},
                expected_binding=chosen.binding,
            )
            await product.close()

        run(opened())


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_selecting_a_frozen_tree_by_path_never_repairs_routes(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    source = activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    routes = _route_path(LEGACY).parent
    os.chmod(routes, 0)
    try:
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, session=str(source))
        assert refused.value.reason == "recovery_required"
        assert os.stat(routes).st_mode & 0o777 == 0
    finally:
        os.chmod(routes, 0o700)


@pytest.mark.parametrize("suffix", ["-journal", "-wal", ".lock", "-wal-shm"])
def test_a_creator_refuses_a_name_with_leftover_files(tmp_path, suffix):
    bucket = bucket_of(workspace_of(tmp_path))
    bucket.mkdir(parents=True)
    final = bucket / "2026-01-01T00-00-00-000000+00-00_left.sqlite"
    leftover = Path(f"{final}{suffix}")
    leftover.write_bytes(b"leftover")
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, bucket, "left", final)
    assert leftover.read_bytes() == b"leftover"
    assert not final.exists()


def test_a_creator_refuses_a_name_a_route_reserves(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    final = bucket / "2026-01-01T00-00-00-000000+00-00_reserved.sqlite"
    activate(tmp_path, workspace, final)
    for suffix in ("", "-wal", "-shm", ".lock"):
        Path(f"{final}{suffix}").unlink(missing_ok=True)
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, bucket, "reserved", final)
    assert not final.exists()


@pytest.mark.parametrize(
    "body",
    [
        b"\xff\xfe not json\n",
        b"[" * 100_000 + b"\n",
        b'{"type": "session"\n',
        b'{"type": "session", "version": null, "id": "broken", "cwd": "/"}\n',
    ],
    ids=["undecodable", "deeply-nested", "truncated", "null-version"],
)
def test_a_damaged_tree_does_not_block_a_new_identity(tmp_path, body):
    bucket = bucket_of(workspace_of(tmp_path))
    bucket.mkdir(parents=True)
    (bucket / "2026-01-01T00-00-00-000000+00-00_broken.jsonl").write_bytes(body)
    assert discover_sessions(bucket) == []
    created = make(tmp_path, bucket, "fresh")
    assert created.name.endswith("_fresh.sqlite")
    tree = NativeSessionTree.create(
        workspace_of(tmp_path), session_dir=bucket, session_id="tree"
    )
    tree.close_writer()


WRITER = """
import asyncio, sys
from pathlib import Path
from pipy_harness.sdk import open_durable_product_session

async def main():
    product = await open_durable_product_session(
        Path(sys.argv[1]), workspace=Path(sys.argv[2]), tools={}
    )
    await product.close()

asyncio.run(main())
"""


def test_a_binding_read_retries_across_a_concurrent_commit(tmp_path, monkeypatch):
    from pipy_harness.native import session_discovery

    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "steady")
    real = session_discovery._checked_header
    calls = []

    def racing(storage, exact):
        calls.append(exact)
        if len(calls) == 1:
            # Another process's writer commits between the header reads.
            subprocess.run(
                [sys.executable, "-c", WRITER, str(store), str(workspace)],
                check=True,
                timeout=120,
                cwd=Path(__file__).parent,
            )
        return real(storage, exact)

    monkeypatch.setattr(session_discovery, "_checked_header", racing)
    bound = session_discovery.exact_binding(store)
    assert bound.session_id == "steady"
    assert len(calls) >= 2


def test_an_exact_store_path_opens_in_the_workspace_it_binds(tmp_path):
    home = workspace_of(tmp_path, "home")
    other = workspace_of(tmp_path, "other")
    store = born(tmp_path, home, "elsewhere")
    chosen = select(tmp_path, other, True, session=str(store))
    assert (chosen.action, chosen.workspace) == ("open", home)
    assert chosen.binding == ("elsewhere", None)

    async def opened():
        product = await open_durable_product_session(
            store,
            workspace=chosen.workspace,
            tools={},
            expected_binding=chosen.binding,
        )
        await product.close()

    run(opened())


def test_an_exact_path_refuses_what_it_cannot_bind(tmp_path):
    import sqlite3

    workspace = workspace_of(tmp_path)
    foreign = tmp_path / "foreign.sqlite"
    with sqlite3.connect(foreign) as connection:
        connection.execute("create table t (x)")
    connection.close()
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=str(foreign))
    assert refused.value.reason == "invalid"

    destination = tmp_path / "stores" / "migrated.sqlite"
    activate(tmp_path, workspace, destination)
    _route_path(LEGACY).write_text("{damaged")
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=str(destination))
    assert refused.value.reason == "recovery_required"


def test_a_header_discovery_rejects_reserves_no_identity(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    header = {
        "type": "session",
        "version": "three",
        "id": "odd",
        "timestamp": "2026-01-01T00:00:00Z",
        "cwd": str(workspace),
    }
    (bucket / "2026-01-01T00-00-00-000000+00-00_odd.jsonl").write_text(
        json.dumps(header) + "\n"
    )
    assert discover_sessions(bucket) == []
    chosen = select(tmp_path, workspace, True, session_id="odd")
    assert chosen.action == "new"
    assert make(tmp_path, bucket, "odd", chosen.path).exists()


def test_a_file_that_is_no_store_holds_no_identity(tmp_path):
    bucket = bucket_of(workspace_of(tmp_path))
    bucket.mkdir(parents=True)
    (bucket / "unrelated_resume.sqlite").write_text("plain text")
    assert discover_sessions(bucket) == []
    assert make(tmp_path, bucket, "resume").exists()


def test_a_tree_that_vanishes_during_listing_is_skipped(tmp_path, monkeypatch):
    from pipy_harness.native import session_discovery

    workspace = workspace_of(tmp_path)
    kept = legacy(workspace, "kept", 1_000.0)
    gone = legacy(workspace, "gone", 2_000.0)
    real = session_discovery._session_files

    def listed_then_gone(bucket):
        found = real(bucket)
        os.unlink(gone)
        return found

    # Listed, gone before it is read: no session, as the native listing.
    monkeypatch.setattr(session_discovery, "_session_files", listed_then_gone)
    assert [c.session_id for c in discover_sessions(kept.parent)] == ["kept"]


def test_a_bucket_alias_lists_a_routed_identity_once(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    (bucket.parent / "--alias--").symlink_to(bucket, target_is_directory=True)
    other = workspace_of(tmp_path, "other")
    chosen = select(tmp_path, other, True, fork=LEGACY)
    assert chosen.source is not None and chosen.source.session_id == LEGACY


def test_special_files_are_never_waited_on(tmp_path):
    import threading

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    fifo = bucket / "2026-01-01T00-00-00-000000+00-00_pipe.jsonl"
    os.mkfifo(fifo)
    outcome = []

    def probe():
        from pipy_harness.native.session_discovery import read_head, read_tree

        outcome.append(discover_sessions(bucket))
        try:
            select(tmp_path, workspace, True, session=str(fifo))
        except SessionSelectionRefused as refused:
            outcome.append(refused.reason)
        # A name renamed to a FIFO after the regular-file check: the readers
        # themselves never wait on it.
        outcome.append((read_tree(fifo), read_head(fifo)))

    worker = threading.Thread(target=probe, daemon=True)
    worker.start()
    worker.join(10)
    assert outcome == [[], "not_found", (None, None)]


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("truncated.sqlite", b"SQLite fo"),
        (
            "null.jsonl",
            b'{"type": "session", "version": null, "id": "n", "cwd": "/"}\n',
        ),
    ],
)
def test_an_exact_path_to_a_damaged_file_refuses_invalid(tmp_path, name, body):
    workspace = workspace_of(tmp_path)
    damaged = tmp_path / name
    damaged.write_bytes(body)
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=str(damaged))
    assert refused.value.reason == "invalid"


LOCKER = """
import sqlite3, sys
connection = sqlite3.connect(sys.argv[1], isolation_level=None)
connection.execute("PRAGMA locking_mode=EXCLUSIVE")
connection.execute("BEGIN EXCLUSIVE")
print("locked", flush=True)
sys.stdin.read()
"""


@pytest.fixture
def _impatient_sqlite(monkeypatch):
    """The locker holds its lock until the test ends: however long SQLite
    waits for it, the answer is the same."""
    for module in (sqlite_connection, durable_viewer):
        monkeypatch.setattr(module, "BUSY_TIMEOUT_SECONDS", 0.2)


@pytest.mark.usefixtures("_impatient_sqlite")
def test_a_store_locked_elsewhere_is_busy_never_skipped(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "locked")
    legacy(workspace, "older", 1.0)
    locker = subprocess.Popen(
        [sys.executable, "-c", LOCKER, str(store)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert locker.stdout is not None and locker.stdout.readline() == "locked\n"
        for flags in ({"continue_recent": True}, {"session_id": "locked"}):
            with pytest.raises(SessionSelectionRefused) as refused:
                select(tmp_path, workspace, False, **flags)
            assert refused.value.reason == "busy"
    finally:
        locker.communicate("", timeout=60)


def test_an_exact_path_detects_a_tree_by_content_not_name(tmp_path):
    workspace = workspace_of(tmp_path)
    tree = legacy(workspace, "renamed-tree", 1.0)
    moved = tmp_path / "kept.sqlite"
    os.rename(tree, moved)
    chosen = select(tmp_path, workspace, True, session=str(moved))
    assert (chosen.action, chosen.kind, chosen.path) == ("open", "jsonl", moved)


def test_a_directory_swapped_in_is_no_file(tmp_path):
    from pipy_harness.native.session_discovery import read_head, read_tree

    swapped = tmp_path / "swapped.jsonl"
    swapped.mkdir()
    assert (read_tree(swapped), read_head(swapped)) == (None, None)


@pytest.mark.usefixtures("_impatient_sqlite")
def test_a_busy_store_of_unknown_identity_refuses_creation(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "hidden-id")
    # A store under another name: its identity is only in its header.
    disguised = store.with_name("2026-01-01T00-00-00-000000+00-00_other.sqlite")
    os.rename(store, disguised)
    bucket = store.parent
    locker = subprocess.Popen(
        [sys.executable, "-c", LOCKER, str(disguised)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert locker.stdout is not None and locker.stdout.readline() == "locked\n"
        with pytest.raises(SessionIdentityTaken):
            make(tmp_path, bucket, "hidden-id")
        with pytest.raises(SessionIdentityTaken):
            NativeSessionTree.create(
                workspace, session_dir=bucket, session_id="hidden-id"
            )
    finally:
        locker.communicate("", timeout=60)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_an_unreadable_session_file_refuses_selection_and_creation(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "unreadable")
    legacy(workspace, "older", 1.0)
    bucket = store.parent
    store.chmod(0)
    try:
        with pytest.raises(DiscoveryBusy) as stopped:
            discover_sessions(bucket)
        assert stopped.value.reason == "unreadable"
        for flags in ({"continue_recent": True}, {"session_id": "unreadable"}):
            with pytest.raises(SessionSelectionRefused) as refused:
                select(tmp_path, workspace, True, **flags)
            assert refused.value.reason == "unreadable"
        with pytest.raises(SessionIdentityTaken):
            make(tmp_path, bucket, "unreadable")
        with pytest.raises(SessionIdentityTaken):
            NativeSessionTree.create(
                workspace, session_dir=bucket, session_id="unreadable"
            )
    finally:
        store.chmod(0o600)
    assert [c.session_id for c in discover_sessions(bucket)][0] == "unreadable"


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_a_store_sqlite_cannot_open_is_unreadable_never_skipped(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "walled")
    legacy(workspace, "older", 1.0)
    bucket = store.parent
    # A readable database whose WAL this process may not open.
    sidecars = [Path(f"{store}{suffix}") for suffix in ("-wal", "-shm")]
    for sidecar in sidecars:
        sidecar.touch()
        sidecar.chmod(0)
    try:
        with pytest.raises(DiscoveryBusy) as stopped:
            discover_sessions(bucket)
        assert stopped.value.reason == "unreadable"
        for flags in ({"session_id": "walled"}, {"session": str(store)}):
            with pytest.raises(SessionSelectionRefused) as refused:
                select(tmp_path, workspace, True, **flags)
            assert refused.value.reason == "unreadable"
        with pytest.raises(SessionIdentityTaken):
            NativeSessionTree.create(workspace, session_dir=bucket, session_id="walled")
    finally:
        for sidecar in sidecars:
            sidecar.unlink()


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_an_unlistable_bucket_is_unreadable_never_empty(tmp_path):
    from pipy_harness.native.session_discovery import identity_taken

    workspace = workspace_of(tmp_path)
    bucket = born(tmp_path, workspace, "listed").parent
    bucket.chmod(0)
    try:
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, session_id="listed")
        assert refused.value.reason == "unreadable"
        assert identity_taken(bucket, "listed")
    finally:
        bucket.chmod(0o700)
    # A bucket that does not exist yet is empty.
    assert discover_sessions(tmp_path / "absent") == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_a_listed_name_that_cannot_be_checked_is_unreadable(tmp_path):
    from pipy_harness.native.session_discovery import identity_taken

    workspace = workspace_of(tmp_path)
    tree = legacy(workspace, "linked", 1.0)
    bucket = tree.parent
    # The listed name is a link into a directory this process may not search.
    hidden = tmp_path / "hidden"
    hidden.mkdir()
    os.rename(tree, hidden / tree.name)
    tree.symlink_to(hidden / tree.name)
    hidden.chmod(0)
    try:
        with pytest.raises(DiscoveryBusy) as stopped:
            discover_sessions(bucket)
        assert stopped.value.reason == "unreadable"
        assert identity_taken(bucket, "linked")
    finally:
        hidden.chmod(0o700)
    # A bucket that may be listed but not searched hides every file.
    store = born(tmp_path, workspace, "unsearchable")
    os.unlink(tree)
    bucket.chmod(0o400)
    try:
        with pytest.raises(DiscoveryBusy) as stopped:
            discover_sessions(bucket)
        assert stopped.value.reason == "unreadable"
    finally:
        bucket.chmod(0o700)
    assert [c.path for c in discover_sessions(bucket)] == [store]


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_a_routed_store_refuses_alike_wherever_it_lives(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    activate(tmp_path, workspace, destination)
    sidecars = [Path(f"{destination}{suffix}") for suffix in ("-wal", "-shm")]
    for sidecar in sidecars:
        sidecar.touch()
        sidecar.chmod(0)
    try:
        for flags in ({"session_id": LEGACY}, {"session": str(destination)}):
            with pytest.raises(SessionSelectionRefused) as refused:
                select(tmp_path, workspace, True, **flags)
            assert refused.value.reason == "unreadable"
    finally:
        for sidecar in sidecars:
            sidecar.unlink()
    assert select(tmp_path, workspace, True, session_id=LEGACY).action == "open"


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_an_unlistable_sessions_root_is_unreadable_never_empty(tmp_path):
    there = workspace_of(tmp_path, "there")
    born(tmp_path, there, "far-away")
    here = workspace_of(tmp_path, "here")
    root = native_sessions_root()
    root.chmod(0o100)
    try:
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, here, True, session="far-away")
        assert refused.value.reason == "unreadable"
    finally:
        root.chmod(0o700)
    assert select(tmp_path, here, True, agree, session="far-away").action == "fork"


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_a_routed_store_in_an_unsearchable_directory_is_unreadable(tmp_path):
    workspace = workspace_of(tmp_path)
    stores = tmp_path / "stores"
    source = activate(tmp_path, workspace, stores / "migrated.sqlite")
    stores.chmod(0o600)
    try:
        for flags in ({"session_id": LEGACY}, {"session": str(source)}):
            with pytest.raises(SessionSelectionRefused) as refused:
                select(tmp_path, workspace, True, **flags)
            assert refused.value.reason == "unreadable"
    finally:
        stores.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
@pytest.mark.parametrize("kind", ["store", "tree"])
def test_an_exact_path_this_process_may_not_read_is_unreadable(tmp_path, kind):
    workspace = workspace_of(tmp_path)
    if kind == "store":
        path = born(tmp_path, workspace, "closed")
    else:
        path = legacy(workspace, "closed", 1.0)
    path.chmod(0)
    try:
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, session=str(path))
        assert refused.value.reason == "unreadable"
    finally:
        path.chmod(0o600)


def _case_insensitive(directory: Path) -> bool:
    probe = directory / "Case-Probe"
    probe.touch()
    try:
        return (directory / "case-probe").exists()
    finally:
        probe.unlink()


def _respelled(path: Path) -> Path:
    """Another spelling of ``path``'s last component (same entry here)."""
    return path.with_name(path.name.swapcase())


def test_a_respelled_bucket_holds_one_identity(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "spelled")
    bucket = store.parent
    if not _case_insensitive(bucket):
        pytest.skip("needs a case-insensitive file system")
    other = _respelled(bucket)
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, other, "spelled")
    (found,) = discover_sessions(other)
    assert (found.session_id, found.path) == ("spelled", store)
    reopen(found.path, workspace)


def test_a_migration_through_a_respelled_source_stays_listed(tmp_path):
    workspace = workspace_of(tmp_path)
    source = migrated_source(tmp_path, workspace)
    if not _case_insensitive(source.parent):
        pytest.skip("needs a case-insensitive file system")
    spelled = _respelled(source)
    destination = tmp_path / "stores" / "migrated.sqlite"
    destination.parent.mkdir(mode=0o700)
    stage_legacy_session(
        spelled, destination, workspace=workspace, profile=profile(tmp_path), tools={}
    )
    validate_staged_session(spelled, destination, workspace=workspace)
    activate_staged_session(spelled, destination, workspace=workspace)
    chosen = select(tmp_path, workspace, True, session_id=LEGACY)
    assert (chosen.action, chosen.kind, chosen.path) == ("open", "sqlite", destination)


def test_an_exact_path_spelled_otherwise_opens_its_store(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "case-only")
    if not _case_insensitive(store.parent):
        pytest.skip("needs a case-insensitive file system")
    chosen = select(tmp_path, workspace, True, session=str(_respelled(store)))
    assert (chosen.action, chosen.path, chosen.binding) == (
        "open",
        store,
        ("case-only", None),
    )


def test_a_normalization_respelled_name_is_the_same_entry(tmp_path):
    import unicodedata

    from pipy_harness.native.session_discovery import _same_entry

    composed = tmp_path / unicodedata.normalize("NFC", "café.sqlite")
    composed.write_text("x")
    decomposed = tmp_path / unicodedata.normalize("NFD", "café.sqlite")
    if not decomposed.exists():
        pytest.skip("needs a normalization-insensitive file system")
    assert _same_entry(decomposed, composed)


@pytest.mark.parametrize("ref", ["alias", "store"])
def test_a_hard_linked_store_is_never_opened_and_keeps_its_identity(tmp_path, ref):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "linked-store")
    bucket = store.parent
    alias = store.with_name("2026-01-01T00-00-00-000000+00-00_alias.sqlite")
    os.link(store, alias)
    # No writer opens a database with extra hard links: never listed
    # around, never read through the alias (no sidecars), never re-created.
    with pytest.raises(DiscoveryBusy) as stopped:
        discover_sessions(bucket)
    assert stopped.value.reason == "unreadable"
    target = alias if ref == "alias" else store
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=str(target))
    assert refused.value.reason == "unreadable"
    with pytest.raises(SessionIdentityTaken):
        NativeSessionTree.create(
            workspace, session_dir=bucket, session_id="linked-store"
        )
    assert sorted(p.name for p in bucket.iterdir() if "alias" in p.name) == [alias.name]


def test_a_reversed_tree_with_a_hard_link_is_one_session(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    reverse_migration(source, destination, workspace=workspace)
    os.link(source, source.with_name("2026-02-01T00-00-00-000000+00-00_copy.jsonl"))
    (found,) = discover_sessions(source.parent)
    assert (found.kind, found.path) == ("jsonl", source)
    chosen = select(tmp_path, workspace, True, session_id=LEGACY)
    assert (chosen.action, chosen.kind, chosen.path) == ("open", "jsonl", source)


def _point_route_at(identity: str, target: Path) -> None:
    record = _route_path(identity)
    body = json.loads(record.read_text())
    body["path"] = str(target)
    record.write_text(json.dumps(body))


def test_a_route_to_a_store_that_does_not_bind_it_needs_recovery(tmp_path):
    workspace = workspace_of(tmp_path)
    source = activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    store = born(tmp_path, workspace, "bystander")
    _point_route_at(LEGACY, store)
    found = {c.session_id: c for c in discover_sessions(source.parent)}
    assert found[LEGACY].recovery == "recovery_required"
    for flags in ({"session_id": LEGACY}, {"session": str(source)}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, **flags)
        assert refused.value.reason == "recovery_required"
    with pytest.raises(SessionIdentityTaken):
        NativeSessionTree.create(
            workspace, session_dir=store.parent, session_id="bystander"
        )

    # Limit: discovery lists the bystander store; the writer, which
    # reserves a path a route selects, refuses it at open.
    async def opened():
        await open_durable_product_session(
            store, workspace=workspace, tools={}, expected_binding=("bystander", None)
        )

    with pytest.raises(DurableProductError, match="recovery_required"):
        run(opened())


def test_a_damaged_route_with_a_linked_tree_is_one_candidate(tmp_path):
    workspace = workspace_of(tmp_path)
    source = activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    os.link(source, source.with_name("2026-02-01T00-00-00-000000+00-00_copy.jsonl"))
    _route_path(LEGACY).write_text("{damaged")
    (found,) = discover_sessions(source.parent)
    assert found.recovery == "recovery_required" and found.listed == source
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session_id=LEGACY)
    assert refused.value.reason == "recovery_required"


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file modes")
def test_listing_a_born_store_never_repairs_the_routes_directory(tmp_path):
    workspace = workspace_of(tmp_path)
    activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    store = born(tmp_path, workspace, "beside-routes")
    routes = _route_path(LEGACY).parent
    os.chmod(routes, 0)
    try:
        found = {c.session_id: c for c in discover_sessions(store.parent)}
        assert found["beside-routes"].recovery == "recovery_required"
        assert os.stat(routes).st_mode & 0o777 == 0
    finally:
        os.chmod(routes, 0o700)


def test_a_creator_syncs_the_bucket_chain_another_creator_left(tmp_path, monkeypatch):
    from pipy_harness.native import session_discovery

    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    # A creator died after making the bucket, before syncing its parent.
    bucket.mkdir(parents=True, mode=0o700)
    synced = []
    real = session_discovery._sync_directory

    def recorded(directory):
        synced.append(Path(directory))
        real(directory)

    monkeypatch.setattr(session_discovery, "_sync_directory", recorded)
    make(tmp_path, bucket, "chained")
    assert {bucket, bucket.parent, bucket.parent.parent} <= set(synced)


def test_a_routed_destination_that_is_no_database_needs_recovery(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    destination.unlink()
    destination.write_text("plain text")
    for flags in ({"session_id": LEGACY}, {"session": str(source)}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, **flags)
        assert refused.value.reason == "recovery_required"


def test_an_exact_path_to_a_copy_of_a_migrated_tree_is_refused(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "migrated.sqlite"
    source = activate(tmp_path, workspace, destination)
    copy = tmp_path / "copy.jsonl"
    copy.write_bytes(source.read_bytes())
    for flags in ({"session": str(copy)}, {"fork": str(copy)}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, **flags)
        assert refused.value.reason == "invalid"
    reverse_migration(source, destination, workspace=workspace)
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=str(copy))
    assert refused.value.reason == "invalid"
    chosen = select(tmp_path, workspace, True, session=str(source))
    assert (chosen.action, chosen.kind, chosen.path) == ("open", "jsonl", source)


def test_an_exact_path_to_an_import_stage_is_refused(tmp_path):
    workspace = workspace_of(tmp_path)
    source = migrated_source(tmp_path, workspace)
    stage = tmp_path / "stores" / "stage.sqlite"
    stage.parent.mkdir(mode=0o700)
    stage_legacy_session(
        source, stage, workspace=workspace, profile=profile(tmp_path), tools={}
    )
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=str(stage))
    assert refused.value.reason == "invalid"


def test_a_link_at_a_stores_recorded_name_is_never_opened(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, "moved-away")
    moved = store.with_name("2026-01-01T00-00-00-000000+00-00_moved-away.sqlite")
    os.rename(store, moved)
    store.symlink_to(moved)
    for flags in ({"session_id": "moved-away"}, {"session": str(store)}):
        try:
            chosen = select(tmp_path, workspace, True, **flags)
        except SessionSelectionRefused:
            continue
        assert chosen.action != "open", flags


def test_a_routed_session_opens_in_its_stores_bound_workspace(tmp_path):
    from pipy_harness.native.session_discovery import exact_binding

    workspace = workspace_of(tmp_path)
    alias = tmp_path / "alias"
    alias.symlink_to(workspace)
    destination = tmp_path / "stores" / "bound.sqlite"
    source = activate(tmp_path, workspace, destination)
    # The frozen tree's header names another workspace spelling than the
    # store binds (edited after activation).
    source.write_bytes(
        source.read_bytes().replace(
            json.dumps(str(workspace)).encode(), json.dumps(str(alias)).encode()
        )
    )
    bound = Path(exact_binding(destination).workspace)
    assert bound == workspace
    for flags in ({"session_id": LEGACY}, {"session": str(source)}):
        chosen = select(tmp_path, workspace, True, **flags)
        assert (chosen.action, chosen.workspace) == ("open", bound), flags


def test_a_local_prefix_match_beats_a_foreign_exact_one(tmp_path):
    workspace = workspace_of(tmp_path)
    legacy(workspace, "prefix-local", 2.0)
    legacy(workspace_of(tmp_path, "other"), "prefix", 1.0)
    chosen = select(tmp_path, workspace, False, session="prefix")
    assert (chosen.action, chosen.session_id) == ("open", "prefix-local")


@pytest.mark.parametrize("durable", POLICIES, indirect=True)
@pytest.mark.parametrize("make", [born, legacy], ids=["sqlite", "jsonl"])
def test_a_workspace_with_the_same_bucket_name_is_another_workspace(
    tmp_path, durable, make
):
    (tmp_path / "foo").mkdir()
    there = workspace_of(tmp_path, "foo/bar")
    here = workspace_of(tmp_path, "foo-bar")
    assert bucket_of(here) == bucket_of(there)
    if make is born:
        born(tmp_path, there, "theirs")
    else:
        legacy(there, "theirs", 9e9)
    # Nothing of this workspace yet: -c and non-interactive -r start new.
    for flag in ("continue_recent", "resume"):
        assert select(tmp_path, here, durable, **{flag: True}).action == "new"
    # Its own older session is the latest one.
    store = born(tmp_path, here, "ours")
    os.utime(store, (1.0, 1.0))
    chosen = select(tmp_path, here, durable, continue_recent=True)
    assert (chosen.action, chosen.session_id) == ("open", "ours")
    # By name it is a match in another workspace; its id stays taken here.
    for flags, reason in (
        ({"session": "theirs"}, "aborted"),
        ({"session_id": "theirs"}, "exists"),
    ):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, here, durable, **flags)
        assert refused.value.reason == reason
    child = select(tmp_path, here, durable, agree, session="theirs")
    assert (child.action, child.workspace) == ("fork", here)


def test_a_local_bucket_alias_keeps_its_sessions_local(tmp_path):
    workspace = workspace_of(tmp_path)
    foreign = legacy(workspace_of(tmp_path, "aaa-first"), "shared-dir", 1.0)
    # This workspace's bucket is another name of the foreign bucket.
    bucket_of(workspace).symlink_to(foreign.parent)
    chosen = select(tmp_path, workspace, False, session="shared-dir")
    assert (chosen.action, chosen.session_id) == ("open", "shared-dir")


def test_a_route_whose_files_are_gone_needs_recovery(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "gone.sqlite"
    source = activate(tmp_path, workspace, destination)
    source.unlink()
    for leftover in destination.parent.iterdir():
        leftover.unlink()
    for flags in ({"session_id": LEGACY}, {"session": LEGACY}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, **flags)
        assert refused.value.reason == "recovery_required", flags


def test_a_migrated_id_of_another_workspace_is_never_new(tmp_path):
    workspace = workspace_of(tmp_path)
    activate(tmp_path, workspace, tmp_path / "stores" / "elsewhere.sqlite")
    other = workspace_of(tmp_path, "other")
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, other, True, session_id=LEGACY)
    assert refused.value.reason == "exists"


def test_a_fork_into_an_id_a_route_reserves_is_refused(tmp_path):
    workspace = workspace_of(tmp_path)
    activate(tmp_path, workspace, tmp_path / "stores" / "reserved.sqlite")
    other = workspace_of(tmp_path, "other")
    legacy(other, "fork-source", 1.0)
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, other, True, fork="fork-source", session_id=LEGACY)
    assert refused.value.reason == "exists"


def test_a_route_to_a_damaged_destination_needs_recovery_elsewhere(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "damaged.sqlite"
    activate(tmp_path, workspace, destination)
    for leftover in destination.parent.iterdir():
        leftover.unlink()
    destination.mkdir()
    other = workspace_of(tmp_path, "other")
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, other, True, session_id=LEGACY)
    assert refused.value.reason == "recovery_required"


def _staged_elsewhere(tmp_path, name: str) -> tuple[Path, Path, Path]:
    """The DE41 fixture staged and validated from another workspace."""
    elsewhere = workspace_of(tmp_path, "aaa-source")
    source = migrated_source(tmp_path, elsewhere)
    destination = tmp_path / "stores" / name
    destination.parent.mkdir(mode=0o700, exist_ok=True)
    stage_legacy_session(
        source, destination, workspace=elsewhere, profile=profile(tmp_path), tools={}
    )
    validate_staged_session(source, destination, workspace=elsewhere)
    return elsewhere, source, destination


def test_a_routed_id_never_names_another_session_with_that_id(tmp_path):
    workspace = workspace_of(tmp_path)
    born(tmp_path, workspace, LEGACY)
    elsewhere, source, destination = _staged_elsewhere(tmp_path, "gone.sqlite")
    activate_staged_session(source, destination, workspace=elsewhere)
    for leftover in destination.parent.iterdir():
        leftover.unlink()
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=LEGACY)
    assert refused.value.reason == "recovery_required"


def test_an_activation_never_races_a_store_creation(tmp_path, monkeypatch):
    from pipy_harness.native import session_discovery

    workspace = workspace_of(tmp_path)
    elsewhere, source, destination = _staged_elsewhere(tmp_path, "racing.sqlite")
    real = session_discovery.rename_no_replace
    activated = []

    def activate_first(staged, final):
        try:
            activate_staged_session(source, destination, workspace=elsewhere)
            activated.append(True)
        except Exception:  # noqa: BLE001 - the fence refuses it
            activated.append(False)
        return real(staged, final)

    monkeypatch.setattr(session_discovery, "rename_no_replace", activate_first)
    try:
        make(tmp_path, bucket_of(workspace), LEGACY)
        created = True
    except SessionIdentityTaken:
        created = False
    assert not (created and activated == [True])


def test_a_born_store_with_a_routed_id_is_not_listed(tmp_path):
    workspace = workspace_of(tmp_path)
    store = born(tmp_path, workspace, LEGACY)
    elsewhere, source, destination = _staged_elsewhere(tmp_path, "owned.sqlite")
    activate_staged_session(source, destination, workspace=elsewhere)
    assert LEGACY not in [c.session_id for c in discover_sessions(store.parent)]
    chosen = select(tmp_path, workspace, True, agree, session=LEGACY[:8])
    assert chosen.action == "fork"
    assert chosen.source is not None and chosen.source.path == destination


def test_a_frozen_tree_copied_over_its_store_is_one_recovery_row(tmp_path):
    workspace = workspace_of(tmp_path)
    bucket = bucket_of(workspace)
    destination = bucket / "2026-01-01T00-00-00-000000+00-00_copied.sqlite"
    source = activate(tmp_path, workspace, destination)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{destination}{suffix}").unlink(missing_ok=True)
    destination.write_bytes(source.read_bytes())
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, session=LEGACY[:8])
    assert refused.value.reason == "recovery_required"


def test_a_fork_into_a_damaged_routed_id_needs_recovery(tmp_path):
    workspace = workspace_of(tmp_path)
    destination = tmp_path / "stores" / "deleted.sqlite"
    activate(tmp_path, workspace, destination)
    for leftover in destination.parent.iterdir():
        leftover.unlink()
    legacy(workspace, "healthy", 1.0)
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, workspace, True, fork="healthy", session_id=LEGACY)
    assert refused.value.reason == "recovery_required"


def test_an_unrelated_damaged_route_never_blocks_an_exact_tree(tmp_path):
    workspace = workspace_of(tmp_path)
    activate(tmp_path, workspace_of(tmp_path, "other"), tmp_path / "s" / "o.sqlite")
    healthy = legacy(workspace, "healthy", 1.0)
    _route_path("unrelated").write_text("{damaged")
    chosen = select(tmp_path, workspace, False, session=str(healthy))
    assert (chosen.action, chosen.session_id) == ("open", "healthy")


def test_a_route_naming_an_impossible_path_needs_recovery(tmp_path):
    from pipy_harness.native.session_routes import Route, publish_route

    workspace = workspace_of(tmp_path)
    activate(tmp_path, workspace_of(tmp_path, "other"), tmp_path / "s" / "o.sqlite")
    tree = legacy(workspace, "nul-route", 1.0)
    publish_route(
        Route("nul-route", 1, "sqlite", "/x\0y/s.sqlite", str(tree), "0" * 64, 1)
    )
    found = discover_sessions(tree.parent)
    assert [(c.session_id, c.recovery) for c in found] == [
        ("nul-route", "recovery_required")
    ]


def test_no_store_is_created_at_a_reversed_routes_tree(tmp_path):
    workspace = workspace_of(tmp_path)
    # The tree carries a store's name for another ID (any suffix is a tree's).
    original = migrated_source(tmp_path, workspace)
    source = original.with_name("2026-01-01T00-00-00-000000+00-00_replacement.sqlite")
    os.rename(original, source)
    destination = tmp_path / "stores" / "reversed.sqlite"
    destination.parent.mkdir(mode=0o700)
    stage_legacy_session(
        source, destination, workspace=workspace, profile=profile(tmp_path), tools={}
    )
    validate_staged_session(source, destination, workspace=workspace)
    activate_staged_session(source, destination, workspace=workspace)
    reverse_migration(source, destination, workspace=workspace)
    source.unlink()
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, source.parent, "replacement", path=source)
    assert not source.exists()


def test_a_route_path_the_file_system_cannot_encode_needs_recovery(tmp_path):
    from pipy_harness.native.session_routes import Route, publish_route

    workspace = workspace_of(tmp_path)
    activate(tmp_path, workspace_of(tmp_path, "other"), tmp_path / "s" / "o.sqlite")
    tree = legacy(workspace, "surrogate-route", 1.0)
    publish_route(
        Route(
            "surrogate-route", 1, "sqlite", "/x/\ud800.sqlite", str(tree), "0" * 64, 1
        )
    )
    found = discover_sessions(tree.parent)
    assert [(c.session_id, c.recovery) for c in found] == [
        ("surrogate-route", "recovery_required")
    ]


def test_a_born_store_whose_id_a_route_takes_later_is_stale(tmp_path):
    here = workspace_of(tmp_path)
    store = born(tmp_path, here, LEGACY)
    chosen = select(tmp_path, here, True, session_id=LEGACY)
    assert (chosen.path, chosen.binding) == (store, (LEGACY, None))
    # The same ID migrated in another workspace afterwards: the route now
    # names the session, so the earlier selection no longer opens the store.
    there = workspace_of(tmp_path, "there")
    activate(tmp_path, there, tmp_path / "stores" / "migrated.sqlite")
    assert discover_sessions(bucket_of(here)) == []

    async def opened():
        product = await open_durable_product_session(
            store, workspace=here, tools={}, expected_binding=chosen.binding
        )
        await product.close()

    with pytest.raises(DurableProductError, match="stale"):
        run(opened())


def test_an_exact_path_to_a_born_store_a_route_shadows_refuses(tmp_path):
    here = workspace_of(tmp_path)
    store = born(tmp_path, here, LEGACY)
    there = workspace_of(tmp_path, "there")
    activate(tmp_path, there, tmp_path / "stores" / "migrated.sqlite")
    # The writer would refuse the store's identity as stale; so does the
    # selector, before any writer is bound.
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, here, True, session=str(store))
    assert refused.value.reason == "invalid"
    _route_path(LEGACY).write_text("{damaged")
    with pytest.raises(SessionSelectionRefused) as refused:
        select(tmp_path, here, True, session=str(store))
    assert refused.value.reason == "recovery_required"


def test_a_reserved_name_matches_in_any_normalization(tmp_path):
    import unicodedata

    from pipy_harness.native.session_routes import _same_name

    composed = unicodedata.normalize("NFC", "café.sqlite")
    decomposed = unicodedata.normalize("NFD", "café.sqlite")
    # The route's store is gone: only the name can be compared.
    assert _same_name(tmp_path / decomposed, str(tmp_path / composed))
    assert _same_name(tmp_path / "CAFÉ.sqlite", str(tmp_path / composed))
    assert not _same_name(tmp_path / "cafe.sqlite", str(tmp_path / composed))
    # An existing selected file is matched by identity only: another file
    # in the same directory whose name folds alike is not it.
    # (A normalization-sensitive file system keeps both as two files;
    # simulated here by reporting them as distinct.)
    from pipy_harness.native import session_routes

    selected = tmp_path / composed
    selected.write_text("selected")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(session_routes, "same_file", lambda *_args: False)
        assert not _same_name(tmp_path / decomposed, str(selected))


def test_a_deeply_nested_route_record_needs_recovery(tmp_path):
    workspace = workspace_of(tmp_path)
    source = activate(tmp_path, workspace, tmp_path / "stores" / "migrated.sqlite")
    _route_path(LEGACY).write_text("[" * 100_000)
    (found,) = discover_sessions(source.parent)
    assert found.recovery == "recovery_required"
    for flags in ({"session_id": LEGACY}, {"session": str(source)}):
        with pytest.raises(SessionSelectionRefused) as refused:
            select(tmp_path, workspace, True, **flags)
        assert refused.value.reason == "recovery_required"
    # Creation cannot tell which path the damaged record reserves: it
    # refuses (fail closed) instead of crashing.
    with pytest.raises(SessionIdentityTaken):
        make(tmp_path, bucket_of(workspace), "unrelated")
