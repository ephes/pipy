"""DE43d: the read-only viewer (U56) beside a live writer (option A).

The viewer opens an existing durable SQLite store without the store lease,
on one read-only connection, and reads committed state from WAL snapshots
while the store's writer (another process or a session in this process)
keeps writing. It never writes, recovers, resumes or wakes anything: write
and execution calls refuse ``read_only`` before storage, and a store a
killed writer left unfinished stays exactly as it was until a writer
reopens it. Product stores are SQLite only (WAL), so there is no Memory
variant at this level.
"""

from __future__ import annotations

import hashlib
import signal
import sqlite3
from contextlib import closing

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_product_process import (
    PROGRAM,
    REOPEN,
    SUPPORT,
    assert_interrupted_recovery,
    interrupted_authority,
)
from tool_support import counts

from pipy_harness.native.durable.inspection_values import (
    InspectionError,
    InspectionPage,
)
from pipy_harness.sdk import (
    DurableProductError,
    DurableProviderProfile,
    DurableViewer,
    create_durable_sync_session,
    open_durable_sync_session,
    open_durable_viewer,
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))


def profile(root, wire):
    return DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def texts(snapshot):
    return [m.decode().content.value for m in snapshot.messages]


def table_digest(path):
    """Every row of every table, read on a separate read-only connection."""
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        names = [
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        digest = hashlib.sha256()
        for name in names:
            for row in db.execute(f'SELECT * FROM "{name}" ORDER BY 1'):
                digest.update(repr(row).encode())
        return digest.hexdigest()


def test_viewer_refuses_a_store_this_process_owns(tmp_path):
    """A second connection beside this process's own writer is outside the
    ownership contract: the viewer is for another process than the writer."""
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as writer:
        with pytest.raises(DurableProductError) as refused:
            open_durable_viewer(path, workspace=tmp_path)
        assert refused.value.code == "busy"
        writer.submit("first")
        assert writer.resume().status == "terminal"
    with open_durable_viewer(path, workspace=tmp_path) as viewer:
        assert isinstance(viewer, DurableViewer)
        assert texts(viewer.completed()) == ["first", "done"]


def test_an_owner_open_beside_a_viewer_in_this_process_refuses(tmp_path):
    """The reverse rule: while a viewer of this process has the store open,
    an owner open here would drop the viewer's SQLite locks, so it refuses
    before touching the database; after the viewer closes it opens."""
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as writer:
        writer.submit("first")
        writer.resume()
    viewer = open_durable_viewer(path, workspace=tmp_path)
    second = open_durable_viewer(path, workspace=tmp_path)
    try:
        with pytest.raises(DurableProductError):
            open_durable_sync_session(path, workspace=tmp_path)
        viewer.close()
        # The other viewer of this process still holds its claim.
        with pytest.raises(DurableProductError):
            open_durable_sync_session(path, workspace=tmp_path)
        assert texts(second.completed()) == ["first", "done"]
    finally:
        viewer.close()
        second.close()
    with open_durable_sync_session(path, workspace=tmp_path) as writer:
        assert texts(writer.completed()) == ["first", "done"]


def test_an_unclosed_viewer_gives_its_claim_back_when_collected(tmp_path):
    import gc

    wire = Wire()
    path = tmp_path / "product.sqlite"
    create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ).close()
    viewer = open_durable_viewer(path, workspace=tmp_path)
    assert texts(viewer.completed()) == []
    del viewer
    gc.collect()
    with open_durable_sync_session(path, workspace=tmp_path) as writer:
        assert texts(writer.completed()) == []


@pytest.mark.parametrize(
    "call",
    [
        lambda v: v.submit("x"),
        lambda v: v.submit_continue(),
        lambda v: v.resume(),
        lambda v: v.authorize_retry(1, nonce="n"),
        lambda v: v.adjudicate_interrupted(1, nonce="n"),
        lambda v: v.commit(lambda tx: None),
        lambda v: v.steer("x"),
        lambda v: v.follow_up("x"),
        lambda v: v.abort(),
        lambda v: v.compact(),
        lambda v: v.configure(),
    ],
)
def test_writes_and_execution_refuse_read_only_before_storage(tmp_path, call):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as writer:
        writer.submit("first")
        writer.resume()
    before = table_digest(path)
    with open_durable_viewer(path, workspace=tmp_path) as viewer:
        with pytest.raises(DurableProductError) as refused:
            call(viewer)
        assert refused.value.code == "read_only"
    assert table_digest(path) == before


def test_viewer_refuses_after_close(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ).close()
    viewer = open_durable_viewer(path, workspace=tmp_path)
    assert texts(viewer.completed()) == []
    viewer.close()
    viewer.close()  # idempotent
    for call in (viewer.completed, viewer.inspect, viewer.changed):
        with pytest.raises(DurableProductError) as refused:
            call()
        assert refused.value.code == "closed"


def test_a_read_torn_by_a_commit_is_read_again(tmp_path, monkeypatch):
    """Inspection wraps a failure as ``unavailable``; when ``data_version``
    moved across it, the viewer reads again instead of refusing."""
    import pipy_harness.durable_viewer as viewer_module

    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as writer:
        writer.submit("first")
        writer.resume()
    version = [10]
    calls = []
    real = viewer_module.inspect_live

    def torn_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            version[0] += 1  # a writer committed during this read
            raise InspectionError()
        return real(*args, **kwargs)

    with open_durable_viewer(path, workspace=tmp_path) as viewer:
        monkeypatch.setattr(viewer, "_version", lambda: version[0])
        monkeypatch.setattr(viewer_module, "inspect_live", torn_once)
        page = viewer.inspect()
        assert isinstance(page, InspectionPage) and len(calls) == 2
        # Not torn: the inspection refusal keeps its code, as a product error.
        calls.clear()
        monkeypatch.setattr(
            viewer_module,
            "inspect_live",
            lambda *a, **k: (_ for _ in ()).throw(InspectionError("invalid_request")),
        )
        with pytest.raises(DurableProductError) as refused:
            viewer.inspect()
        assert refused.value.code == "invalid_request"


def test_viewer_refuses_a_missing_store_or_a_foreign_file(tmp_path):
    with pytest.raises(DurableProductError) as missing:
        open_durable_viewer(tmp_path / "absent.sqlite", workspace=tmp_path)
    assert missing.value.code == "not_found"
    assert not (tmp_path / "absent.sqlite").exists()
    foreign = tmp_path / "foreign.sqlite"
    with closing(sqlite3.connect(foreign)) as db:
        db.execute("CREATE TABLE t (x)")
        db.commit()
    with pytest.raises(DurableProductError) as refused:
        open_durable_viewer(foreign, workspace=tmp_path)
    assert refused.value.code == "incompatible"
    with pytest.raises(DurableProductError) as bad:
        open_durable_viewer(str(foreign), workspace=tmp_path)  # type: ignore[arg-type]
    assert bad.value.code == "invalid_request"


def test_viewer_checks_the_store_binding(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ).close()
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(DurableProductError) as refused:
        open_durable_viewer(path, workspace=other)
    assert refused.value.code == "incompatible"


def test_viewer_beside_a_live_writer_process_sees_its_later_commits(tmp_path):
    """A writer process holds the store and is blocked right after its
    admission: the viewer reads beside it and, by polling, sees the run the
    writer then finishes."""
    path = tmp_path / "product.sqlite"
    with Child(PROGRAM, str(tmp_path), SUPPORT, "admission", home=tmp_path) as child:
        child.expect("admission")
        with open_durable_viewer(path, workspace=tmp_path) as viewer:
            assert texts(viewer.completed()) == ["input"]
            assert [t.family for t in viewer.inspect().tasks] == ["generation"]
            assert not viewer.changed()
            child.send("release")
            # The fixture program raises once its run returned.
            assert child.wait() == 1
            child.wait_stdout_eof()
            assert viewer.wait_changed(15)
            final = viewer.completed()
            assert texts(final)[0] == "input" and texts(final)[-1] == "done"
            assert len(final.messages) == 5 and len(final.rounds) == 1
            assert viewer.inspect().tasks == ()


def wal_size(path):
    return (path.parent / (path.name + "-wal")).stat().st_size


def test_viewer_leaves_a_killed_writers_run_to_the_next_writer(tmp_path):
    """After a SIGKILL after the unsafe tool's effect, the viewer is the first
    connection on the crash-left WAL: it shows the unfinished run, recovers,
    folds and runs nothing, stays open while the next writer process
    recovers the run, and sees that recovery by polling."""
    path = tmp_path / "product.sqlite"
    with Child(
        PROGRAM,
        str(tmp_path),
        SUPPORT,
        "effect",
        home=tmp_path,
        sequential_rounds=True,
    ) as child:
        before = child.expect("effect")
        # Beside the live (blocked) writer process.
        with open_durable_viewer(path, workspace=tmp_path) as viewer:
            assert len(viewer.completed().messages) == 2
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    crash_wal = wal_size(path)
    assert crash_wal > 0
    viewer = open_durable_viewer(path, workspace=tmp_path)
    try:
        digest = table_digest(path)
        live = viewer.inspect()
        assert isinstance(live, InspectionPage)
        assert live.tasks and all(t.status != "terminal" for t in live.tasks)
        assert len(viewer.completed().messages) == 2
        assert table_digest(path) == digest and wal_size(path) == crash_wal
        assert counts(tmp_path) == before["counts"]
        authority = interrupted_authority(tmp_path, "effect")
        # The next writer opens while the viewer stays open.
        with Child(REOPEN, str(tmp_path), SUPPORT, "effect", home=tmp_path) as child:
            result = child.expect("reopened")
            assert result["counts"]["calls"] == 2
            assert result["counts"]["applications"] == 2
            assert child.wait() == 0
            child.wait_stdout_eof()
        assert viewer.wait_changed(15)
        final = viewer.completed()
        assert len(final.messages) == 5 and texts(final)[-1] == "done"
        assert viewer.inspect().tasks == ()
    finally:
        viewer.close()
    assert_interrupted_recovery(tmp_path, authority)
