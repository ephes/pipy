"""Slice 12 tests for the local-path extension package manager."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pipy_harness.native.package_manager import (
    PackageSettingsError,
    PackageSourceError,
    cached_git_source_path,
    canonical_local_source,
    configure_resource_filter,
    format_package_listing,
    git_cache_path,
    install_package,
    install_package_source,
    is_local_path_source,
    list_packages,
    parse_git_source,
    remove_package,
    resource_filters,
)
from pipy_harness.native.package_resources import (
    REASON_MISSING_SOURCE,
    resolve_package_roots,
)
from pipy_harness.native.settings import SettingsManager


def _settings(tmp_path: Path, name: str) -> Path:
    return tmp_path / name / "settings.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _commit_all(repo: Path, message: str) -> None:
    _git("add", ".", cwd=repo)
    _git(
        "-c",
        "user.name=pipy",
        "-c",
        "user.email=pipy@example.invalid",
        "commit",
        "-m",
        message,
        cwd=repo,
    )


def _make_git_package(tmp_path: Path) -> Path:
    repo = tmp_path / "git-src" / "demo"
    (repo / "skills").mkdir(parents=True)
    (repo / "skills" / "one.md").write_text(
        "---\nname: one\ndescription: d\n---\none\n", encoding="utf-8"
    )
    _git("init", "-b", "main", cwd=repo)
    _commit_all(repo, "initial")
    return repo


def test_install_records_source(tmp_path: Path) -> None:
    user = _settings(tmp_path, "user")

    assert install_package("../pkg-a", user) == "Installed ../pkg-a"
    assert _read(user)["packages"] == ["../pkg-a"]


def test_install_deduplicates(tmp_path: Path) -> None:
    user = _settings(tmp_path, "user")
    install_package("../pkg-a", user)
    install_package("../pkg-a", user)
    install_package("../pkg-b", user)

    assert _read(user)["packages"] == ["../pkg-a", "../pkg-b"]


def test_install_preserves_other_settings(tmp_path: Path) -> None:
    user = _settings(tmp_path, "user")
    user.parent.mkdir(parents=True)
    user.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")

    install_package("../pkg", user)
    data = _read(user)
    assert data["theme"] == "dark"
    assert data["packages"] == ["../pkg"]


def test_remove_only_matching(tmp_path: Path) -> None:
    user = _settings(tmp_path, "user")
    install_package("../pkg-a", user)
    install_package("../pkg-b", user)

    assert remove_package("../pkg-a", user) == "Removed ../pkg-a"
    assert _read(user)["packages"] == ["../pkg-b"]
    # Removing a source that is not configured returns None (CLI exits != 0).
    assert remove_package("../pkg-missing", user) is None


def test_list_user_and_project_and_empty(tmp_path: Path) -> None:
    user = _settings(tmp_path, "user")
    project = _settings(tmp_path, "project")

    assert format_package_listing(
        list_packages(user_path=user, project_path=project)
    ) == ("No packages installed.")

    install_package("../user-pkg", user)
    install_package("../project-pkg", project)
    listing = list_packages(user_path=user, project_path=project)
    assert listing.user == ("../user-pkg",)
    assert listing.project == ("../project-pkg",)
    rendered = format_package_listing(listing)
    assert "user:" in rendered and "../user-pkg" in rendered
    assert "project:" in rendered and "../project-pkg" in rendered


def test_config_writes_filters_and_toggles(tmp_path: Path) -> None:
    user = _settings(tmp_path, "user")

    configure_resource_filter(
        settings_path=user, kind="skills", pattern="lint", enable=False
    )
    assert resource_filters(user, "skills") == ("-lint",)

    # Toggling the same pattern flips its sign in place (no duplicate).
    configure_resource_filter(
        settings_path=user, kind="skills", pattern="lint", enable=True
    )
    assert resource_filters(user, "skills") == ("+lint",)

    configure_resource_filter(
        settings_path=user, kind="extensions", pattern="*", enable=False
    )
    assert resource_filters(user, "extensions") == ("-*",)


def test_local_source_resolution_and_existence(tmp_path: Path) -> None:
    pkg = tmp_path / "pkgs" / "mypkg"
    pkg.mkdir(parents=True)

    resolved = canonical_local_source("pkgs/mypkg", tmp_path)
    assert resolved == pkg.resolve()
    # A missing source fails closed.
    assert canonical_local_source("pkgs/missing", tmp_path) is None


def test_git_and_pypi_sources_are_not_local(tmp_path: Path) -> None:
    for source in (
        "git:foo",
        "git+https://x/y",
        "https://x/y.tgz",
        "npm:foo",
        "pypi:demo",
        "cargo:crate",
    ):
        assert is_local_path_source(source) is False
        assert canonical_local_source(source, tmp_path) is None
    assert is_local_path_source("../local-path") is True


def test_parse_git_source_and_cache_path_are_safe(tmp_path: Path) -> None:
    parsed = parse_git_source("git:github.com/org/repo@main")
    assert parsed is not None
    assert parsed.repo == "https://github.com/org/repo"
    assert parsed.host == "github.com"
    assert parsed.path == "org/repo"
    assert parsed.ref == "main"

    cache = git_cache_path(
        parsed,
        workspace_root=tmp_path / "ws",
        config_home=tmp_path / "cfg",
        local=True,
    )
    assert (
        cache
        == (tmp_path / "ws" / ".pipy" / "git" / "github.com" / "org" / "repo").resolve()
    )

    assert parse_git_source("https://user:token@example.com/org/repo") is None
    assert parse_git_source("git:example.com/org/../repo") is None


def test_writes_refuse_to_clobber_corrupt_settings(tmp_path: Path) -> None:
    # A present-but-unparseable settings file must not be silently overwritten
    # (matching SettingsManager's clobber-refusal); a missing file is fine.
    user = _settings(tmp_path, "user")
    user.parent.mkdir(parents=True)
    user.write_text("{ this is not json", encoding="utf-8")

    with pytest.raises(PackageSettingsError):
        install_package("../pkg", user)
    with pytest.raises(PackageSettingsError):
        remove_package("../pkg", user)
    with pytest.raises(PackageSettingsError):
        configure_resource_filter(
            settings_path=user, kind="skills", pattern="x", enable=False
        )
    # The corrupt content is preserved, not overwritten.
    assert user.read_text(encoding="utf-8") == "{ this is not json"


def test_remote_source_screen_is_case_and_scheme_robust(tmp_path: Path) -> None:
    # Uppercase / mixed-case, extra schemes, and leading whitespace must all be
    # classified as remote (non-local), matching Pi's package-source contract.
    for source in (
        "GIT:foo",
        "Git+https://x/y",
        "HTTPS://host/pkg",
        "ssh://git@host/x.git",
        "git://host/x.git",
        "file:///etc/passwd",
        "  https://host/pkg",
        "NPM:left-pad",
    ):
        assert is_local_path_source(source) is False, source
        assert canonical_local_source(source, tmp_path) is None, source


def test_object_form_package_entries_are_preserved(tmp_path: Path) -> None:
    # A complete object-form PackageSource stays intact when other sources are
    # installed/removed, including every supported per-resource filter.
    user = _settings(tmp_path, "user")
    user.parent.mkdir(parents=True)
    object_entry = {
        "source": "../obj-pkg",
        "extensions": ["+extension"],
        "skills": ["+skill"],
        "prompts": ["-prompt"],
        "themes": ["+theme"],
    }
    user.write_text(
        json.dumps({"packages": [object_entry]}),
        encoding="utf-8",
    )

    install_package("../str-pkg", user)
    packages = _read(user)["packages"]
    assert packages == [object_entry, "../str-pkg"]

    # list/format surface the object's source string.
    listing = list_packages(user_path=user, project_path=None)
    assert "../obj-pkg" in listing.user
    assert "../str-pkg" in listing.user

    # Removing the string-form source leaves the complete object-form entry
    # structurally equivalent after the read/modify/write cycle.
    assert remove_package("../str-pkg", user) == "Removed ../str-pkg"
    assert _read(user)["packages"] == [object_entry]

    # Removing the object-form source by its source string then drops only it.
    assert remove_package("../obj-pkg", user) == "Removed ../obj-pkg"
    remaining = _read(user)["packages"]
    assert remaining == []


# -- product path: the `pipy install/remove/list` CLI ---------------------


def test_cli_install_list_remove(tmp_path, monkeypatch, capsys) -> None:
    from pipy_harness.cli import main

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    workspace = tmp_path / "ws"
    (workspace / ".pipy").mkdir(parents=True)
    pkg = tmp_path / "mypkg"
    pkg.mkdir()

    assert main(["install", str(pkg), "-l", "--cwd", str(workspace)]) == 0
    out = capsys.readouterr().out
    assert f"Installed {pkg}" in out

    assert main(["list", "--approve", "--cwd", str(workspace)]) == 0
    assert str(pkg) in capsys.readouterr().out

    assert main(["remove", str(pkg), "-l", "--approve", "--cwd", str(workspace)]) == 0
    assert f"Removed {pkg}" in capsys.readouterr().out

    # Removing again is non-zero (not configured).
    assert main(["remove", str(pkg), "-l", "--approve", "--cwd", str(workspace)]) == 1


def test_cli_local_package_write_requires_trust_and_last_override_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pipy_harness.cli import main

    config = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config))
    workspace = tmp_path / "ws"
    project_settings = workspace / ".pipy" / "settings.json"
    project_settings.parent.mkdir(parents=True)
    project_settings.write_text('{"packages": []}\n', encoding="utf-8")
    package = tmp_path / "package"
    package.mkdir()
    before = project_settings.read_bytes()

    assert main(["install", str(package), "-l", "--cwd", str(workspace)]) == 1
    assert "use --approve" in capsys.readouterr().err
    assert project_settings.read_bytes() == before

    assert (
        main(
            [
                "install",
                str(package),
                "-l",
                "--approve",
                "--no-approve",
                "--cwd",
                str(workspace),
            ]
        )
        == 1
    )
    capsys.readouterr()
    assert project_settings.read_bytes() == before

    assert (
        main(
            [
                "install",
                str(package),
                "-l",
                "--no-approve",
                "--approve",
                "--cwd",
                str(workspace),
            ]
        )
        == 0
    )
    assert str(package) in capsys.readouterr().out
    assert not (config / "trust.json").exists()


def test_cli_untrusted_list_omits_project_packages_but_keeps_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pipy_harness.cli import main

    config = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    global_package = tmp_path / "global-package"
    project_package = tmp_path / "project-package"
    global_package.mkdir()
    project_package.mkdir()
    install_package(str(global_package), config / "settings.json")
    install_package(str(project_package), workspace / ".pipy" / "settings.json")

    assert main(["list", "--no-approve", "--cwd", str(workspace)]) == 0
    output = capsys.readouterr().out
    assert str(global_package) in output
    assert str(project_package) not in output
    assert main(["list", "--approve", "--cwd", str(workspace)]) == 0
    assert str(project_package) in capsys.readouterr().out


def test_management_commands_do_not_activate_project_trust_extensions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from pipy_harness.cli import main

    config = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config))
    workspace = tmp_path / "ws"
    project_settings = workspace / ".pipy" / "settings.json"
    project_settings.parent.mkdir(parents=True)
    project_settings.write_text('{"packages": []}\n', encoding="utf-8")

    def unexpected_activation(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("management command activated extensions")

    monkeypatch.setattr(
        "pipy_harness.cli._build_extension_activation_batch",
        unexpected_activation,
    )

    assert main(["list", "--cwd", str(workspace)]) == 0
    capsys.readouterr()


def test_cli_config_local_refuses_untrusted_but_global_write_remains_usable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pipy_harness.cli import main

    config = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config))
    workspace = tmp_path / "ws"
    project_settings = workspace / ".pipy" / "settings.json"
    project_settings.parent.mkdir(parents=True)
    project_settings.write_text("{}\n", encoding="utf-8")
    global_skills = config / "skills"
    global_skills.mkdir(parents=True)
    (global_skills / "global-review").mkdir()
    (global_skills / "global-review" / "SKILL.md").write_text(
        "---\ndescription: global\n---\n# global-review\n\nglobal\n", encoding="utf-8"
    )
    project_skills = workspace / ".pipy" / "skills"
    project_skills.mkdir()
    (project_skills / "project-review").mkdir()
    (project_skills / "project-review" / "SKILL.md").write_text(
        "---\ndescription: project\n---\n# project-review\n\nproject\n",
        encoding="utf-8",
    )

    assert (
        main(
            [
                "config",
                "list",
                "-l",
                "--json",
                "--no-approve",
                "--cwd",
                str(workspace),
            ]
        )
        == 0
    )
    listed_skills = {
        entry["name"] for entry in json.loads(capsys.readouterr().out)["skills"]
    }
    assert "global-review" in listed_skills
    assert "project-review" not in listed_skills

    assert (
        main(
            [
                "config",
                "disable",
                "skill",
                "review",
                "-l",
                "--no-approve",
                "--cwd",
                str(workspace),
            ]
        )
        == 1
    )
    assert "use --approve" in capsys.readouterr().err
    assert json.loads(project_settings.read_text()) == {}

    assert (
        main(
            [
                "config",
                "disable",
                "skill",
                "review",
                "--no-approve",
                "--cwd",
                str(workspace),
            ]
        )
        == 0
    )
    assert json.loads((config / "settings.json").read_text())["skills"] == ["-review"]


@pytest.mark.parametrize("kind", ["skill", "prompt", "theme", "extension"])
def test_cli_config_changes_only_the_named_scopes_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A user-level change keeps the user's entries and takes none from the
    project; a project's first own array keeps what the user turned off."""
    from pipy_harness.cli import main

    config = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config))
    key = f"{kind}s"
    user_file = config / "settings.json"
    user_file.parent.mkdir(parents=True)
    user_file.write_text(json.dumps({key: ["-deploy", "-legacy-*"]}))
    own, bare = tmp_path / "own", tmp_path / "bare"
    for workspace, body in ((own, {key: ["-projonly"]}), (bare, {})):
        (workspace / ".pipy").mkdir(parents=True)
        (workspace / ".pipy" / "settings.json").write_text(json.dumps(body))

    def config_cli(action: str, workspace: Path, *flags: str) -> None:
        argv = ["config", action, kind, "review", *flags, "--approve"]
        assert main([*argv, "--cwd", str(workspace)]) == 0

    def entries(path: Path) -> list[str]:
        value = json.loads(path.read_text())[key]
        assert isinstance(value, list)
        return value

    config_cli("disable", own)
    assert entries(user_file) == ["-deploy", "-legacy-*", "-review"]
    config_cli("enable", own)
    assert entries(user_file) == ["-deploy", "-legacy-*", "+review"]
    assert entries(own / ".pipy" / "settings.json") == ["-projonly"]

    config_cli("disable", own, "-l")
    assert entries(own / ".pipy" / "settings.json") == ["-projonly", "-review"]
    config_cli("disable", bare, "-l")
    assert entries(bare / ".pipy" / "settings.json") == [
        "-deploy",
        "-legacy-*",
        "-review",
    ]
    assert entries(user_file) == ["-deploy", "-legacy-*", "+review"]


def test_cli_install_rejects_git_source(tmp_path, monkeypatch) -> None:
    from pipy_harness.cli import main

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    assert main(["install", "npm:foo"]) == 2


def test_cli_git_install_composes_runtime_resources(
    tmp_path, monkeypatch, capsys
) -> None:
    from pipy_harness.cli import main

    config_home = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config_home))
    workspace = tmp_path / "ws"
    (workspace / ".pipy").mkdir(parents=True)
    repo = _make_git_package(tmp_path)
    source = repo.as_uri()

    assert main(["install", source, "-l", "--cwd", str(workspace)]) == 0
    assert f"Installed {source}" in capsys.readouterr().out

    cached = cached_git_source_path(
        source,
        workspace_root=workspace,
        config_home=config_home,
        local=True,
    )
    assert cached is not None
    assert (cached / "skills" / "one.md").exists()

    roots = resolve_package_roots([source], workspace)
    assert tuple(root.path for root in roots.skills) == (cached / "skills",)
    assert roots.packages[0].status == "loaded"


def test_cli_git_update_refreshes_managed_cache(tmp_path, monkeypatch, capsys) -> None:
    from pipy_harness.cli import main

    config_home = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config_home))
    workspace = tmp_path / "ws"
    (workspace / ".pipy").mkdir(parents=True)
    repo = _make_git_package(tmp_path)
    source = repo.as_uri()

    assert main(["install", source, "-l", "--cwd", str(workspace)]) == 0
    capsys.readouterr()
    (repo / "skills" / "two.md").write_text(
        "---\nname: two\ndescription: d\n---\ntwo\n", encoding="utf-8"
    )
    _commit_all(repo, "second")

    assert main(["update", "--extensions", "--cwd", str(workspace)]) == 0
    assert f"Updated {source}" in capsys.readouterr().out
    roots = resolve_package_roots([source], workspace)
    assert roots.skills
    skill_names = {path.name for path in roots.skills[0].path.iterdir()}
    assert "two.md" in skill_names

    assert (
        main(
            ["update", "--dry-run", "git:example.com/no/match", "--cwd", str(workspace)]
        )
        == 1
    )


def test_install_package_source_rejects_unsupported_remote_before_settings(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, "user")
    # Even if POSIX can represent this as a directory name, `pypi:` is a
    # deferred package-source scheme and must not fall through as a local path.
    (tmp_path / "pypi:demo").mkdir()
    with pytest.raises(PackageSourceError, match="unsupported package source"):
        install_package_source(
            "pypi:demo",
            settings,
            workspace_root=tmp_path,
            config_home=tmp_path / "cfg",
            local=False,
        )
    assert not settings.exists()


def test_uninstalled_git_source_resolves_disabled_without_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pipy_harness.native.package_manager as package_manager

    def fail_git(*_args, **_kwargs):
        raise AssertionError("runtime package resolution must not run git")

    monkeypatch.setattr(package_manager, "_run_git", fail_git)

    roots = resolve_package_roots(["git:example.com/org/repo"], tmp_path)

    assert roots.skills == ()
    assert roots.packages[0].status == "disabled"
    assert roots.packages[0].reason == REASON_MISSING_SOURCE


def test_cli_update_rejects_conflicting_targets(tmp_path, monkeypatch, capsys) -> None:
    from pipy_harness.cli import main

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    workspace = tmp_path / "ws"
    workspace.mkdir()

    assert main(["update", "self", "--extensions", "--cwd", str(workspace)]) == 2
    assert "accepts only one" in capsys.readouterr().err


def test_cli_list_empty(tmp_path, monkeypatch, capsys) -> None:
    from pipy_harness.cli import main

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    assert main(["list", "--cwd", str(workspace)]) == 0
    assert "No packages installed." in capsys.readouterr().out


def test_cli_remove_keeps_the_checkout_another_entry_uses(
    tmp_path, monkeypatch, capsys
) -> None:
    from pipy_harness.cli import main

    config_home = tmp_path / "cfg"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config_home))
    monkeypatch.chdir(tmp_path)
    repo = _make_git_package(tmp_path)
    _git("tag", "v1", cwd=repo)
    (repo / "skills" / "two.md").write_text(
        "---\nname: two\ndescription: d\n---\ntwo\n", encoding="utf-8"
    )
    _commit_all(repo, "second")
    _git("tag", "v2", cwd=repo)
    first, second = f"{repo.as_uri()}@v1", f"{repo.as_uri()}@v2"

    def skills(source: str) -> list[str]:
        roots = resolve_package_roots([source], tmp_path)
        return [
            path.name for root in roots.skills for path in sorted(root.path.iterdir())
        ]

    assert main(["install", first]) == 0
    assert main(["install", second]) == 0
    assert main(["remove", first]) == 0
    assert skills(second) == ["one.md", "two.md"]

    # Removing the newer one leaves the checkout at the entry still listed;
    # when that entry's version cannot be fetched, nothing is removed.
    assert main(["install", first]) == 0
    assert main(["install", second]) == 0
    away = repo.with_name("away")
    repo.rename(away)
    assert main(["remove", second]) == 1
    assert "stays installed" in capsys.readouterr().err
    assert _read(config_home / "settings.json")["packages"] == [second, first]
    away.rename(repo)
    assert main(["remove", second]) == 0
    assert skills(first) == ["one.md"]

    assert main(["remove", first]) == 0
    assert skills(first) == []


def test_cli_an_entry_without_a_ref_uses_the_default_branch(
    tmp_path, monkeypatch
) -> None:
    """Also over a checkout that an entry with a branch cloned first."""
    from pipy_harness.cli import main

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.chdir(tmp_path)
    repo = _make_git_package(tmp_path)
    _git("checkout", "-b", "dev", cwd=repo)
    (repo / "skills" / "two.md").write_text(
        "---\nname: two\ndescription: d\n---\ntwo\n", encoding="utf-8"
    )
    _commit_all(repo, "dev only")
    _git("checkout", "main", cwd=repo)
    plain, dev = repo.as_uri(), f"{repo.as_uri()}@dev"

    def skills() -> list[str]:
        (root,) = resolve_package_roots([plain], tmp_path).skills
        return sorted(path.name for path in root.path.iterdir())

    assert main(["install", dev]) == 0
    assert skills() == ["one.md", "two.md"]
    assert main(["install", plain]) == 0
    assert skills() == ["one.md"]
    assert main(["install", dev]) == 0
    assert skills() == ["one.md", "two.md"]
    assert main(["remove", dev]) == 0
    assert skills() == ["one.md"]
    # The remote may change its default branch later.
    _git("checkout", "dev", cwd=repo)
    _git("branch", "-D", "main", cwd=repo)
    assert main(["update", "--extensions"]) == 0
    assert skills() == ["one.md", "two.md"]


def test_cli_user_install_of_a_relative_path_loads_in_every_directory(
    tmp_path, monkeypatch, capsys
) -> None:
    from pipy_harness.cli import main

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    here = tmp_path / "here"
    (here / "mypkg" / "skills").mkdir(parents=True)
    monkeypatch.chdir(here)

    assert main(["install", "./mypkg"]) == 0
    assert capsys.readouterr().out == "Installed ./mypkg\n"
    settings = tmp_path / "cfg" / "settings.json"
    (stored,) = _read(settings)["packages"]
    assert Path(stored).is_absolute()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert resolve_package_roots([stored], elsewhere).packages[0].status == "loaded"

    # The path as typed removes it, also an entry stored relative before.
    install_package("./mypkg", settings)
    assert main(["remove", "./mypkg"]) == 0
    assert _read(settings)["packages"] == []

    # What is stored is what was checked: the parent of a linked directory's
    # target, not of the link.
    (tmp_path / "far" / "target").mkdir(parents=True)
    (tmp_path / "far" / "mypkg").mkdir()
    (here / "link").symlink_to(tmp_path / "far" / "target")
    assert main(["install", "./link/../mypkg"]) == 0
    assert _read(settings)["packages"] == [str((tmp_path / "far" / "mypkg").resolve())]
    assert main(["remove", "./link/../mypkg"]) == 0

    # A project install stays relative to the project.
    assert main(["install", "./mypkg", "-l", "--approve"]) == 0
    assert _read(here / ".pipy" / "settings.json")["packages"] == ["./mypkg"]


def test_cli_installs_a_single_python_extension(tmp_path, monkeypatch, capsys) -> None:
    from pipy_harness.cli import main
    from pipy_harness.native.extensions.packages import discover_extensions

    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "cfg"))
    extension = tmp_path / "myext.py"
    extension.write_text("def activate(api):\n    pass\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("", encoding="utf-8")

    assert main(["install", str(extension)]) == 0
    roots = resolve_package_roots([str(extension)], tmp_path)
    assert [info.status for info in roots.packages] == ["loaded"]
    (found,) = discover_extensions(
        tmp_path, package_roots=roots.extensions, include_global_defaults=False
    )
    assert (found.name, found.status, found.kind) == (
        "myext",
        "loadable",
        "single_file",
    )
    assert str(tmp_path) not in found.path_label

    # A file nothing would load is refused instead of reported installed.
    assert main(["install", str(tmp_path / "notes.txt")]) == 2
    assert "no directory or Python file" in capsys.readouterr().err
    for name in ("MyExtension.py", ".hidden.py"):
        extension.rename(tmp_path / name)
        assert main(["install", str(tmp_path / name)]) == 2
        assert "no loadable extension" in capsys.readouterr().err
        (tmp_path / name).rename(extension)
    assert _read(tmp_path / "cfg" / "settings.json")["packages"] == [str(extension)]


def test_a_relative_user_entry_never_names_a_file_of_the_project(
    tmp_path, monkeypatch
) -> None:
    """An earlier ``pipy install ./ext.py`` stored the path as typed; the
    project opened later has its own, untrusted file of that name."""
    config_home, project = tmp_path / "cfg", tmp_path / "project"
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(config_home))
    project.mkdir()
    (project / "ext.py").write_text("def activate(api): pass\n", encoding="utf-8")
    (project / "pkg" / "extensions").mkdir(parents=True)
    for source in ("./ext.py", "./pkg"):
        install_package(source, config_home / "settings.json")

    manager = SettingsManager.for_workspace(project)

    def loaded() -> list[Path]:
        entries = manager.get_package_entries()
        return [r.path for r in resolve_package_roots(entries, project).extensions]

    assert loaded() == []
    # The settings' own directory counts, not the environment's.
    (config_home / "ext.py").write_text("def activate(api): pass\n", encoding="utf-8")
    monkeypatch.setenv("PIPY_CONFIG_HOME", str(tmp_path / "other"))
    assert loaded() == [(config_home / "ext.py").resolve()]
