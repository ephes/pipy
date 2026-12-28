"""Tests for Pi's tool path resolution (``path-utils.ts``, READ2)."""

from __future__ import annotations

import unicodedata
from pathlib import Path
from urllib.parse import quote

import pytest

from pipy_harness.native.path_spellings import path_spellings
from pipy_harness.native.tools.path_utils import (
    find_entry,
    normalize_path,
    read_candidates,
    resolve_read_path,
    resolve_to_cwd,
)

CWD = Path("/work/project")


@pytest.fixture(autouse=True)
def _home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", "/home/user")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("src/a.py", "/work/project/src/a.py"),
        ("./src/../README.md", "/work/project/README.md"),
        ("../sibling/x.txt", "/work/sibling/x.txt"),
        ("/etc/hosts", "/etc/hosts"),
        ("/tmp/../var/log/", "/var/log"),
        ("//double/slash", "/double/slash"),
        ("~", "/home/user"),
        ("~/notes.txt", "/home/user/notes.txt"),
        ("~//notes.txt", "/home/user/notes.txt"),
        ("~/", "/home/user"),
        ("~other/x", "/work/project/~other/x"),
        ("a~b", "/work/project/a~b"),
        # A leading @ is part of the name (Pi #12758).
        ("@types/a.ts", "/work/project/@types/a.ts"),
        ("@~/notes.txt", "/work/project/@~/notes.txt"),
        ("file:///tmp/My%20File.txt", "/tmp/My File.txt"),
        ("my file.txt", "/work/project/my file.txt"),
        # So are Unicode spaces.
        ("\u4f1a\u8b70\u3000memo.md", "/work/project/\u4f1a\u8b70\u3000memo.md"),
        ("my\u00a0notes.md", "/work/project/my\u00a0notes.md"),
        (".", "/work/project"),
        ("", "/work/project"),
    ],
)
def test_resolve_to_cwd_matches_pi(value: str, expected: str) -> None:
    assert resolve_to_cwd(value, CWD) == Path(expected)


def test_normalize_path_keeps_the_name_as_written() -> None:
    assert normalize_path("@x\u00a0y") == "@x\u00a0y"


@pytest.mark.parametrize(
    "value",
    [
        "file://[broken/x.png",
        "file://example.com/etc/hosts",
        "file://user@localhost/tmp/x",
        "file://localhost:123/tmp/x",
    ],
)
def test_file_urls_node_rejects_raise_value_error(value: str) -> None:
    with pytest.raises(ValueError):
        resolve_to_cwd(value, CWD)


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "LocalHost"])
def test_localhost_file_url_is_a_path(host: str) -> None:
    assert resolve_to_cwd(f"file://{host}/tmp/x", CWD) == Path("/tmp/x")


def _forms(path: str) -> list[str]:
    nfd = unicodedata.normalize("NFD", path)
    return [
        path,
        path.replace(" AM.", "\u202fAM."),
        nfd,
        path.replace("'", "\u2019"),
        nfd.replace("'", "\u2019"),
    ]


def test_spellings_are_tried_in_pis_order_and_once() -> None:
    path = "d'\u00e9\u3000 AM.txt"
    expected = dict.fromkeys([*_forms(path), *_forms("d'\u00e9  AM.txt")])
    assert path_spellings(path) == list(expected)
    assert path_spellings("plan.md") == ["plan.md"]


@pytest.mark.parametrize(
    ("typed", "on_disk"),
    [
        # macOS screenshot: narrow no-break space before AM/PM, any case.
        ("Shot 9.41.07 PM.png", "Shot 9.41.07\u202fPM.png"),
        ("Shot 9.41.07 am.png", "Shot 9.41.07\u202fam.png"),
        ("Capture d'ecran.png", "Capture d\u2019ecran.png"),
        # A plain space on disk, another one typed, and that name's variants.
        ("my\u00a0notes.md", "my notes.md"),
        ("Capture d'ecran\u00a01.png", "Capture d\u2019ecran 1.png"),
    ],
)
def test_a_name_typed_wrong_is_found(typed: str, on_disk: str, tmp_path: Path) -> None:
    (tmp_path / on_disk).write_text("x")
    assert resolve_read_path(typed, tmp_path) == tmp_path / on_disk


def test_a_decomposed_name_is_found() -> None:
    typed = "caf\u00e9.txt"
    disk = CWD / unicodedata.normalize("NFD", typed)

    def lstat(path: Path) -> None:
        if path != disk:
            raise FileNotFoundError

    assert find_entry(read_candidates(typed, CWD), lstat=lstat).path == disk


@pytest.mark.parametrize(
    ("name", "plain"),
    [
        ("\u4f1a\u8b70\u3000memo.md", "\u4f1a\u8b70 memo.md"),
        ("my\u00a0notes.md", "my notes.md"),
        ("Shot 10.00\u202fAM.png", "Shot 10.00 AM.png"),
    ],
)
def test_the_name_as_written_wins_over_its_sibling(
    name: str, plain: str, tmp_path: Path
) -> None:
    (tmp_path / name).write_text("real")
    (tmp_path / plain).write_text("sibling")
    assert resolve_read_path(name, tmp_path) == tmp_path / name
    assert resolve_read_path(plain, tmp_path) == tmp_path / plain


def test_nothing_found_stays_as_written(tmp_path: Path) -> None:
    name = "missing\u00a01 AM.txt"
    assert resolve_read_path(name, tmp_path) == tmp_path / name


def test_a_dangling_link_or_folder_named_as_written_wins(tmp_path: Path) -> None:
    (tmp_path / "a\u00a0b").symlink_to("missing")
    (tmp_path / "a b").write_text("sibling")
    assert resolve_read_path("a\u00a0b", tmp_path) == tmp_path / "a\u00a0b"


def test_a_file_where_a_folder_was_expected_ends_the_look_up(tmp_path: Path) -> None:
    (tmp_path / "my\u3000dir").write_text("a file")
    (tmp_path / "my dir").mkdir()
    (tmp_path / "my dir" / "f.md").write_text("sibling")
    found = resolve_read_path("my\u3000dir/f.md", tmp_path)
    assert found == tmp_path / "my\u3000dir" / "f.md"


def test_only_the_given_spelling_is_varied() -> None:
    cwd = Path("/work/O'Brien 10 AM.d")
    assert [c.path for c in read_candidates("plan.md", cwd)] == [cwd / "plan.md"]


def test_a_path_with_one_spelling_is_not_asked_about() -> None:
    def lstat(path: Path) -> None:
        raise AssertionError(path)

    assert find_entry(read_candidates("plan.md", CWD), lstat=lstat).path == (
        CWD / "plan.md"
    )


def test_file_url_forms_stay_urls() -> None:
    assert path_spellings("file:///C:/notes/10%20AM.txt")[:2] == [
        "file:///C:/notes/10%20AM.txt",
        "file:///C:/notes/10%E2%80%AFAM.txt",
    ]
    assert path_spellings("file://server/share/10%20AM.txt")[1] == (
        "file://server/share/10%E2%80%AFAM.txt"
    )


@pytest.mark.parametrize("name", ["Q%20A", "Q\\A", "Q\tA", "Q#A", "Q?A", "Q%2FA"])
def test_an_escaped_character_stays_in_a_file_urls_name(
    name: str, tmp_path: Path
) -> None:
    (tmp_path / f"{name} B.md").write_text("x")
    typed = quote(name + "\u3000B.md", safe="")
    url = f"file://{quote(str(tmp_path))}/{typed}"
    assert resolve_read_path(url, tmp_path) == tmp_path / f"{name} B.md"


def test_a_malformed_file_url_is_varied_as_a_path() -> None:
    assert path_spellings("file:///100%\u3000done.md") == [
        "file:///100%\u3000done.md",
        "file:///100% done.md",
    ]
