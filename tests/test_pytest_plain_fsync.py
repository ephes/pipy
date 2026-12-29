"""Tests for the plain-fsync plugin (tests/pytest_plugins)."""

from __future__ import annotations

import fcntl
import os
import sys
from pathlib import Path

import pytest

from pipy_harness.native.durable import ownership, sqlite_connection

macos = pytest.mark.skipif(sys.platform != "darwin", reason="F_FULLFSYNC is macOS")


def _pragmas(path: Path) -> dict[str, int]:
    database = sqlite_connection.open_owned_database(str(path), mode="create")
    try:
        names = ("synchronous", "fullfsync", "checkpoint_fullfsync")
        connection = database.connection()
        return {
            name: connection.execute(f"PRAGMA {name}").fetchone()[0] for name in names
        }
    finally:
        database.close()


def _flushes(directory: Path, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The ``fcntl`` commands of one directory flush."""
    commands: list[int] = []
    monkeypatch.setattr(fcntl, "fcntl", lambda fd, command: commands.append(command))
    fd = os.open(directory, os.O_RDONLY)
    try:
        ownership._sync_directory(fd)
    finally:
        os.close(fd)
    return commands


@pytest.mark.skipif(
    os.environ.get("PIPY_TEST_PRODUCT_FLUSH", "0") not in ("", "0"),
    reason="this run flushes as the product does",
)
def test_a_store_is_synced_without_emptying_the_drive_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _pragmas(tmp_path / "store.sqlite") == {
        "synchronous": 2,
        "fullfsync": 0,
        "checkpoint_fullfsync": 0,
    }
    assert _flushes(tmp_path, monkeypatch) == []


@macos
@pytest.mark.product_flush
def test_the_marker_keeps_the_product_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _pragmas(tmp_path / "store.sqlite") == {
        "synchronous": 2,
        "fullfsync": 1,
        "checkpoint_fullfsync": 1,
    }
    # The value of F_FULLFSYNC in <sys/fcntl.h>.
    assert _flushes(tmp_path, monkeypatch) == [51]
