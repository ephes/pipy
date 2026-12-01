"""Private DE41 rehearsal over synthetic native v1 history. No product binding."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pipy_harness.native.session_tree import NativeSessionTree, _entry_to_json

SOURCE = Path(__file__).parents[1] / "fixtures/durable/de41-native-tree.jsonl"


def _stage(source: Path, directory: Path) -> Path:
    # Validate exactly the bytes to be copied, even if the source changes.
    snapshot = directory / "snapshot"
    raw = source.read_bytes()
    snapshot.write_bytes(raw)
    tree = NativeSessionTree.open(snapshot, strict=True, persist=False)
    if not raw.endswith(b"\n"):
        raise ValueError("unterminated native session record")
    stage = directory / "stage.sqlite"
    with closing(sqlite3.connect(stage)) as db, db:
        db.execute("CREATE TABLE header (raw BLOB NOT NULL)")
        db.execute(
            "CREATE TABLE entries (seq INTEGER PRIMARY KEY, legacy_id TEXT UNIQUE, raw BLOB NOT NULL)"
        )
        lines = raw.split(b"\n")
        db.execute("INSERT INTO header VALUES (?)", (lines[0],))
        db.executemany(
            "INSERT INTO entries VALUES (?, ?, ?)",
            (
                (seq, entry.id, line)
                for seq, (entry, line) in enumerate(
                    zip(tree.entries, lines[1:-1], strict=True), 1
                )
            ),
        )
    return stage


def _export(stage: Path, target: Path) -> None:
    with closing(sqlite3.connect(f"{stage.as_uri()}?mode=ro", uri=True)) as db:
        (header,) = db.execute("SELECT raw FROM header").fetchone()
        rows = db.execute("SELECT raw FROM entries ORDER BY seq")
        target.write_bytes(b"\n".join([header, *(row[0] for row in rows), b""]))


@pytest.mark.parametrize("header_only", [False, True])
def test_private_staged_history(tmp_path: Path, header_only: bool) -> None:
    raw = SOURCE.read_bytes()
    if header_only:
        raw = raw.splitlines(keepends=True)[0]
    source = tmp_path / "legacy.jsonl"
    source.write_bytes(raw)
    source.chmod(0o400)
    before = NativeSessionTree.open(source, strict=True, persist=False)
    stage = _stage(source, tmp_path)
    restored = tmp_path / "export.jsonl"
    _export(stage, restored)
    after = NativeSessionTree.open(restored, strict=True, persist=False)
    assert source.read_bytes() == restored.read_bytes() == raw
    assert before.header == after.header
    assert before.leaf_id == after.leaf_id
    assert before.labels_by_id == after.labels_by_id
    for entry in before.entries:
        before.set_leaf(entry.id)
        after.set_leaf(entry.id)
        assert before.get_branch() == after.get_branch()
        assert before.build_context() == after.build_context()
        assert before.build_coding_context() == after.build_coding_context()
    if not header_only:
        # Negative controls for branch-only and typed-only copies.
        assert "image" not in {e.id for e in after.get_branch()}
        assert after.get_label("image") == "other branch result"
        extension = after.by_id["extension"]
        assert "opaqueField" not in _entry_to_json(extension)
        with closing(sqlite3.connect(stage)) as db:
            (label,) = db.execute(
                "SELECT raw FROM entries WHERE legacy_id = 'label'"
            ).fetchone()
            (result,) = db.execute(
                "SELECT raw FROM entries WHERE legacy_id = ?",
                (json.loads(label)["targetId"],),
            ).fetchone()
            assert json.loads(result)["message"]["blocks"][1]["mimeType"] == "image/png"
            seq, blob = db.execute(
                "SELECT seq, raw FROM entries WHERE legacy_id = 'extension'"
            ).fetchone()
            assert seq == 5 and json.loads(blob)["opaqueField"] == "preserve"


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("partial", "malformed JSON"),
        ("newline", "unterminated"),
        ("version", "version"),
        ("label", "unavailable"),
        ("cut", "compaction"),
    ],
)
def test_invalid_source_refused_before_stage(
    tmp_path: Path, damage: str, reason: str
) -> None:
    raw = SOURCE.read_bytes()
    damaged = {
        "partial": raw[:-6],
        "newline": raw[:-1],
        "version": raw.replace(b'"version":1', b'"version":2'),
        "label": raw.replace(b'"targetId":"image"', b'"targetId":"absent"'),
        "cut": raw.replace(
            b'"firstKeptEntryId":"other"', b'"firstKeptEntryId":"image"'
        ),
    }[damage]
    source = tmp_path / "legacy.jsonl"
    source.write_bytes(damaged)
    with pytest.raises(ValueError, match=reason):
        _stage(source, tmp_path)
    assert not (tmp_path / "stage.sqlite").exists()
    assert source.read_bytes() == damaged
