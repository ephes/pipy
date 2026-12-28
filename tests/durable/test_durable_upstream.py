"""``just durable-upstream``: reading releases and naming the distance."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


upstream = _load("durable_upstream")
LISTING = "\n".join(
    [
        f"{'1' * 40}\trefs/tags/v1.9.1",
        f"{'2' * 40}\trefs/tags/v1.12.0",
        "145f6b3a1f9239e82e587ad60a17290227ae1b55\trefs/tags/v1.12.0^{}",
        f"{'4' * 40}\trefs/tags/v2.0.0-beta.1",
        f"{'5' * 40}\trefs/tags/roam-v3.0.0",
        "f9a26365568127461c47a07a37dcb42c140a3ac5\trefs/tags/v1.5.0",
    ]
)


def test_releases_are_plain_versions_and_peeled_commits() -> None:
    tags = upstream.releases(LISTING)
    assert tags == {
        "v1.9.1": "1" * 40,
        "v1.12.0": "145f6b3a1f9239e82e587ad60a17290227ae1b55",
        "v1.5.0": "f9a26365568127461c47a07a37dcb42c140a3ac5",
    }
    assert upstream.newest(tags) == "v1.12.0"


@pytest.mark.parametrize(
    ("extra", "code", "text"),
    [
        ("", 0, "Newest Pi release:      v1.12.0"),
        (f"\n{'6' * 40}\trefs/tags/v1.13.0", 1, "Not in the bridge yet:  v1.13.0"),
    ],
)
def test_the_exit_code_tells_a_newer_release(
    extra: str,
    code: int,
    text: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def git(*args: str) -> str:
        return LISTING + extra if args[0] == "ls-remote" else " 2 files changed\n"

    monkeypatch.setattr(upstream, "_git", git)
    assert upstream.main(["--pi-source", str(tmp_path)]) == code
    assert text in capsys.readouterr().out


def test_unreadable_releases_exit_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def git(*args: str) -> str:
        raise OSError("offline")

    monkeypatch.setattr(upstream, "_git", git)
    assert upstream.main([]) == 2
    assert "offline" in capsys.readouterr().err


def test_the_pin_is_the_release_the_runner_executes() -> None:
    tags = upstream.releases(LISTING)
    runner = upstream.RUNNER.read_text(encoding="utf-8")
    assert upstream.pinned(tags, runner) == "v1.12.0"
    with pytest.raises(ValueError, match="no release"):
        upstream.pinned({}, runner)
