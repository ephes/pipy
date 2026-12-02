"""DE41 validation: every branch of a staged store against its locked source."""

import json

import pytest
from test_legacy_staging import (  # noqa: F401 - autouse isolation fixture
    isolated,
    legacy_source,
    stage,
)

from pipy_harness.native.durable.legacy_import import ENTRY, IMPORT
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.session_migration import (
    LegacyMigrationError,
    validate_staged_session,
)
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.session_writer_fence import LegacyWriterBusy


def commit(path, body):
    session = Session(
        open_sqlite_storage(str(path), mode="open", schema_policy="validate_current")
    )
    try:
        session.commit(body)
    finally:
        session.close()


@pytest.mark.parametrize("header_only", [False, True])
def test_valid_stage_replays_every_branch(tmp_path, header_only):
    source, workspace = legacy_source(tmp_path, header_only=header_only)
    staged = stage(tmp_path, source, workspace)
    validated = validate_staged_session(source, staged.path, workspace=workspace)
    assert validated.identity == staged.identity
    assert validated.sha256 == staged.sha256
    assert validated.entries == (0 if header_only else 10)
    # Validation never makes the stage a product session or fences the tree.
    NativeSessionTree.open(source).close_writer()


def test_source_changed_after_staging_refuses(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    tree = NativeSessionTree.open(source)
    try:
        tree.append_session_info("after staging")
    finally:
        tree.close_writer()
    with pytest.raises(LegacyMigrationError, match="source changed"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_open_writer_refuses_validation(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    tree = NativeSessionTree.open(source)
    try:
        with pytest.raises(LegacyWriterBusy):
            validate_staged_session(source, staged.path, workspace=workspace)
    finally:
        tree.close_writer()


def test_damaged_row_refuses(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)

    def damage(tx):
        row = tx.doc(ENTRY, key="5", seed={})
        raw = json.loads(row["raw"])
        raw["opaqueField"] = "lost"
        row.update({"raw": json.dumps(raw, separators=(",", ":"))})

    commit(staged.path, damage)
    with pytest.raises(LegacyMigrationError, match="import record"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_consistently_rewritten_stage_still_differs_from_source(tmp_path):
    import hashlib

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    lines = source.read_bytes().decode().split("\n")
    changed = json.loads(lines[5])
    changed["opaqueField"] = "lost"
    lines[5] = json.dumps(changed, separators=(",", ":"))
    data = "\n".join(lines).encode()

    def rewrite(tx):
        tx.doc(ENTRY, key="5", seed={}).update({"raw": lines[5]})
        tx.doc(IMPORT).update(
            {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        )

    commit(staged.path, rewrite)
    with pytest.raises(LegacyMigrationError, match="source changed"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_copied_stage_and_wrong_workspace_refuse(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    copy = staged.path.with_name("copy.sqlite")
    copy.write_bytes(staged.path.read_bytes())
    copy.chmod(0o600)
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        validate_staged_session(source, copy, workspace=workspace)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(LegacyMigrationError, match="workspace"):
        validate_staged_session(source, staged.path, workspace=other)


def test_stage_of_another_source_path_refuses(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    moved = source.with_name("moved.jsonl")
    moved.write_bytes(source.read_bytes())
    with pytest.raises(LegacyMigrationError, match="another source"):
        validate_staged_session(moved, staged.path, workspace=workspace)


def test_missing_destination_refuses(tmp_path):
    source, workspace = legacy_source(tmp_path)
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        validate_staged_session(
            source, tmp_path / "stores" / "absent.sqlite", workspace=workspace
        )
    assert not (tmp_path / "stores" / "absent.sqlite").exists()


@pytest.mark.parametrize("extra", ["entry", "index", "session"])
def test_extra_import_documents_refuse(tmp_path, extra):
    from pipy_harness.native.durable.documents import define_doc
    from pipy_harness.native.durable.legacy_import import LEGACY_ID

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    stray = define_doc(
        "test.stray", 1, "session", lambda: {}, checkpoint_when=lambda *_: False
    )

    def add(tx):
        if extra == "entry":
            tx.doc(ENTRY, key="12", seed={"id": "late", "raw": "{}"})
        elif extra == "index":
            tx.doc(LEGACY_ID, key="late", seed={"seq": 3})
        else:
            tx.doc(stray).update({"x": 1})

    commit(staged.path, add)
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_queued_submission_is_execution_state(tmp_path):
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.records import OMITTED

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)

    storage = open_sqlite_storage(
        str(staged.path), mode="open", schema_policy="validate_current"
    )
    try:
        cid = header(storage, staged.path, workspace.resolve())["conversation"]
    finally:
        storage.close()

    def queue(tx):
        tx.create_submission(
            {
                "conversationId": cid,
                "type": "input",
                "status": "queued",
                "requestId": OMITTED,
            }
        )

    commit(staged.path, queue)
    with pytest.raises(LegacyMigrationError, match="execution state"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_damaged_header_template_refuses_as_migration_error(tmp_path):
    from pipy_harness.native.durable.recovery_catalog import HEADER

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    commit(staged.path, lambda tx: tx.doc(HEADER).update({"template": {}}))
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_unprojectable_history_refuses_replay(tmp_path):
    source, workspace = legacy_source(tmp_path)
    summary = {
        "type": "branch_summary",
        "id": "big",
        "parentId": "name",
        "timestamp": "2026-01-01T00:00:00Z",
        "fromId": "name",
        "summary": "x" * 262_144,
    }
    with source.open("a") as handle:
        handle.write(json.dumps(summary, separators=(",", ":")) + "\n")
    staged = stage(tmp_path, source, workspace)
    with pytest.raises(LegacyMigrationError, match="cannot be replayed"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_orphaned_conversation_document_is_execution_state(tmp_path):
    from pipy_harness.native.durable.documents import define_doc

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    run = define_doc(
        "test.run",
        1,
        "conversation",
        lambda: {},
        "latest",
        "current",
        checkpoint_when=lambda *_: False,
    )

    def orphan(tx):
        conversation = tx.create_conversation({"kind": "ownerless"})
        tx.doc(run, conversation_id=conversation.id).update({"x": 1})

    commit(staged.path, orphan)
    with pytest.raises(LegacyMigrationError, match="execution state"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_entry_of_another_document_version_refuses(tmp_path, monkeypatch):
    from pipy_harness.native.durable import legacy_import
    from pipy_harness.native.durable.documents import define_doc_family

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    # A reader expecting another version must refuse the stored version 1
    # rows, as the typed document reader does.
    newer = define_doc_family(
        ENTRY.kind, 2, "session", lambda seed: seed, checkpoint_when=lambda *_: False
    )
    monkeypatch.setattr(legacy_import, "ENTRY", newer)
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_replay_is_linear_in_a_long_history(tmp_path):
    from pipy_harness.native.session_migration import _replay

    lines = [
        json.dumps(
            {
                "type": "session",
                "version": 1,
                "id": "long",
                "cwd": "/x",
                "timestamp": "2026-01-01T00:00:00Z",
            }
        )
    ]
    parent = None
    for index in range(4000):
        lines.append(
            json.dumps(
                {
                    "type": "message",
                    "id": f"e{index}",
                    "parentId": parent,
                    "timestamp": "2026-01-01T00:00:00Z",
                    "message": {"role": "user", "content": "hi"},
                }
            )
        )
        parent = f"e{index}"
    raw = ("\n".join(lines) + "\n").encode()
    # Quadratic per-entry projections took seconds here; one branch is cheap.
    assert _replay(raw, raw) == 4000


@pytest.mark.parametrize("row", ["entry", "document"])
def test_rows_of_missing_owners_are_execution_state(tmp_path, row):
    import sqlite3
    from contextlib import closing

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    statement = {
        # Owners far beyond any minted ID and without a conversation row.
        "entry": "INSERT INTO entries VALUES (999999, 999998, NULL, 1, x'7b7d')",
        "document": "INSERT INTO documents (kind, family, key_value, scope_kind,"
        " owner_id, created_at, retired_at, record) SELECT kind, family,"
        " key_value, 'conversation', 999998, created_at, retired_at, record"
        " FROM documents LIMIT 1",
    }[row]
    with closing(sqlite3.connect(staged.path)) as db, db:
        db.execute(statement)
    with pytest.raises(LegacyMigrationError, match="execution state"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_compaction_cannot_mask_an_unprojectable_entry(tmp_path):
    source, workspace = legacy_source(tmp_path)
    records = [
        {
            "type": "branch_summary",
            "id": "big",
            "parentId": "name",
            "timestamp": "2026-01-01T00:00:00Z",
            "fromId": "name",
            "summary": "x" * 262_144,
        },
        {
            "type": "message",
            "id": "kept",
            "parentId": "big",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": "kept"},
        },
        {
            "type": "compaction",
            "id": "drop",
            "parentId": "kept",
            "timestamp": "2026-01-01T00:00:00Z",
            "summary": "dropped the summary",
            "firstKeptEntryId": "kept",
        },
    ]
    with source.open("a") as handle:
        for record in records:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
    staged = stage(tmp_path, source, workspace)
    with pytest.raises(LegacyMigrationError, match="cannot be replayed"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_nan_payload_validates(tmp_path):
    source, workspace = legacy_source(tmp_path)
    with source.open("a") as handle:
        handle.write(
            '{"type":"custom","id":"nan","parentId":"name",'
            '"timestamp":"2026-01-01T00:00:00Z","customType":"x","data":NaN}\n'
        )
    staged = stage(tmp_path, source, workspace)
    assert (
        validate_staged_session(source, staged.path, workspace=workspace).entries == 11
    )


def test_retired_session_document_refuses(tmp_path):
    import sqlite3
    from contextlib import closing

    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    with closing(sqlite3.connect(staged.path)) as db, db:
        db.execute(
            "INSERT INTO documents (kind, family, key_value, scope_kind, owner_id,"
            " created_at, retired_at, record) SELECT 'test.retired', family,"
            " key_value, scope_kind, owner_id, created_at, created_at, record"
            " FROM documents WHERE scope_kind = 'session' LIMIT 1"
        )
    with pytest.raises(LegacyMigrationError, match="not a valid staged store"):
        validate_staged_session(source, staged.path, workspace=workspace)


def test_unencodable_staged_row_refuses(tmp_path):
    source, workspace = legacy_source(tmp_path)
    staged = stage(tmp_path, source, workspace)
    lines = source.read_bytes().decode().split("\n")
    row = json.loads(lines[1])
    row["message"]["content"] = "\ud800"
    raw = json.dumps(row, ensure_ascii=False)

    commit(staged.path, lambda tx: tx.doc(ENTRY, key="1", seed={}).update({"raw": raw}))
    with pytest.raises(LegacyMigrationError):
        validate_staged_session(source, staged.path, workspace=workspace)
