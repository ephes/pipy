"""A new native session file is staged privately and published without replace."""

import errno
import os
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native import session_writer_fence
from pipy_harness.native.session_tree import NativeSessionTree, SessionHeader
from pipy_harness.native.session_writer_fence import rename_no_replace

SESSION_ID = "header-publish"
TIMESTAMP = "2026-12-01T12:00:00.000000+00:00"
FINAL_NAME = "2026-12-01T12-00-00-000000+00-00_header-publish.jsonl"


def _create(directory: Path) -> NativeSessionTree:
    return NativeSessionTree.create(
        directory,
        session_dir=directory,
        session_id=SESSION_ID,
        timestamp=TIMESTAMP,
    )


def _fail_header_write(monkeypatch: pytest.MonkeyPatch, observe: Any = None) -> None:
    def failing(_self: SessionHeader) -> dict[str, Any]:
        if observe is not None:
            observe()
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(SessionHeader, "to_json_dict", failing)


def test_failed_header_write_never_shows_the_final_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    final = tmp_path / FINAL_NAME
    visible: list[bool] = []
    _fail_header_write(monkeypatch, lambda: visible.append(final.exists()))
    with pytest.raises(OSError, match="disk full"):
        _create(tmp_path)
    assert visible == [False]
    assert list(tmp_path.iterdir()) == []


def test_failed_header_write_never_removes_a_foreign_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    final = tmp_path / FINAL_NAME
    foreign = tmp_path.parent / f"{tmp_path.name}-foreign.jsonl"
    foreign.write_text("foreign\n")
    real_stat = os.stat
    swapped: list[bool] = []

    def racing_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        # A process outside the directory claim renames its own file onto the
        # final name right after any check of that name.
        result = real_stat(path, *args, **kwargs)
        if not swapped and isinstance(path, (str, Path)) and Path(path) == final:
            swapped.append(True)
            os.replace(foreign, final)
        return result

    _fail_header_write(monkeypatch)
    monkeypatch.setattr(os, "stat", racing_stat)
    with pytest.raises(OSError, match="disk full"):
        _create(tmp_path)
    monkeypatch.setattr(os, "stat", real_stat)
    survivors = [p for p in (foreign, final) if p.exists()]
    assert [p.read_text() for p in survivors] == ["foreign\n"]
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]


def test_a_name_taken_during_the_header_write_is_kept_and_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    final = tmp_path / FINAL_NAME
    real = SessionHeader.to_json_dict

    def racing(self: SessionHeader) -> dict[str, Any]:
        final.write_text("foreign\n")
        return real(self)

    monkeypatch.setattr(SessionHeader, "to_json_dict", racing)
    with pytest.raises(FileExistsError):
        _create(tmp_path)
    assert final.read_text() == "foreign\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == [FINAL_NAME]


def _round_trip(tree: NativeSessionTree) -> None:
    assert tree.path is not None and tree.path.name == FINAL_NAME
    tree.require_writer()
    tree.append_custom("note", {"n": 1})
    tree.close_writer()
    reopened = NativeSessionTree.open(tree.path)
    assert reopened.entries == tree.entries
    reopened.append_custom("note", {"n": 2})
    reopened.close_writer()
    assert len(tree.path.read_text(encoding="utf-8").splitlines()) == 3
    assert sorted(p.name for p in tree.path.parent.iterdir()) == [FINAL_NAME]


def test_header_is_published_by_hard_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_link = os.link
    links: list[tuple[str, str]] = []

    def recording_link(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
        links.append((Path(source).name, Path(target).name))
        real_link(source, target, *args, **kwargs)

    monkeypatch.setattr(os, "link", recording_link)
    tree = _create(tmp_path)
    assert [target for _source, target in links] == [FINAL_NAME]
    assert links[0][0].startswith(".")
    _round_trip(tree)


def test_header_falls_back_to_the_no_replace_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    renames: list[str] = []

    def no_link(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EPERM, "hard links not supported")

    def recording_rename(source: Path, target: Path) -> None:
        try:
            rename_no_replace(source, target)
        except OSError as exc:
            # Production would fall back to the in-place create here, which
            # this test must not mistake for a rename publication.
            unsupported = (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS)
            if exc.errno in unsupported:
                pytest.skip("no exclusive rename on this filesystem")
            raise
        renames.append(target.name)

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(session_writer_fence, "rename_no_replace", recording_rename)
    tree = _create(tmp_path)
    assert renames == [FINAL_NAME]
    _round_trip(tree)


def test_header_falls_back_to_a_direct_create_without_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[str] = []

    def no_link(*_args: object, **_kwargs: object) -> None:
        attempts.append("link")
        raise OSError(errno.EPERM, "hard links not supported")

    def no_rename(_source: Path, _target: Path) -> None:
        attempts.append("rename")
        raise OSError(errno.ENOTSUP, "no exclusive rename on this platform")

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(session_writer_fence, "rename_no_replace", no_rename)
    tree = _create(tmp_path)
    assert attempts == ["link", "rename"]
    _round_trip(tree)


def test_direct_create_fallback_still_refuses_a_taken_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_link(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EPERM, "hard links not supported")

    def no_rename(_source: Path, _target: Path) -> None:
        raise OSError(errno.ENOTSUP, "no exclusive rename on this platform")

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(session_writer_fence, "rename_no_replace", no_rename)
    (tmp_path / FINAL_NAME).write_text("foreign\n")
    with pytest.raises(FileExistsError):
        _create(tmp_path)
    assert (tmp_path / FINAL_NAME).read_text() == "foreign\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == [FINAL_NAME]


def test_unexpected_rename_error_is_reported_and_cleaned_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_link(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EPERM, "hard links not supported")

    def broken_rename(_source: Path, _target: Path) -> None:
        raise OSError(errno.EIO, "input/output error")

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(session_writer_fence, "rename_no_replace", broken_rename)
    with pytest.raises(OSError, match="input/output error"):
        _create(tmp_path)
    assert list(tmp_path.iterdir()) == []
