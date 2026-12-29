"""Shared pytest fixtures for the pipy test suite.

The native REPL chrome discovers global pipy resources under the user's
home/config directory (for example ``~/.pipy/AGENTS.md`` and
``~/.pipy/skills``) when rendering ``[Context]`` and ``[Skills]`` sections
in the startup chrome. To keep unit/integration tests deterministic, this
conftest reroutes the home directory to a per-test temporary path so test
runs don't pick up the developer's real pipy resources.

Tests that want to assert global-discovery behaviour create their own
home directory layout inside the fixture-provided tmp path.
"""

from __future__ import annotations

import os

import pytest

from pipy_harness.native.auth_store import clear_stored_command_results

# Fails a module whose tests leave a fake MCP server process running.
pytest_plugins = ["mcp_fake_server_guard"]


@pytest.fixture
def _isolated_home_dir(tmp_path_factory):  # type: ignore[no-untyped-def]
    return tmp_path_factory.mktemp("isolated-home")


@pytest.fixture(autouse=True)
def _isolated_user_home(_isolated_home_dir, monkeypatch):  # type: ignore[no-untyped-def]
    # Only set HOME via the env so individual tests can still override it via
    # ``monkeypatch.setenv("HOME", ...)``. ``Path.home()`` reads ``HOME`` on
    # POSIX, so this keeps both the chrome's global resource discovery and
    # ``resolve_session_root()`` aligned with the per-test isolation.
    monkeypatch.setenv("HOME", str(_isolated_home_dir))
    # Isolate the settings/config home too. The global config root resolves via
    # PIPY_CONFIG_HOME -> ${XDG_CONFIG_HOME}/pipy -> ~/.pipy (when present) ->
    # ~/.config/pipy, so a test that builds a session without injecting a
    # SettingsManager (and the first-run /changelog version write) must not touch
    # the developer's real config via an exported PIPY_CONFIG_HOME/XDG_CONFIG_HOME.
    # Clear those env overrides so resolution falls back to the isolated HOME;
    # tests that need a specific config home still set PIPY_CONFIG_HOME themselves.
    monkeypatch.delenv("PIPY_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)


@pytest.fixture(autouse=True)
def _fresh_stored_command_results():  # type: ignore[no-untyped-def]
    """A stored ``auth.json`` ``!command`` key runs once per process (Pi
    ``commandResultCache``); each test starts without results, as Pi's tests
    call ``clearConfigValueCache``."""

    clear_stored_command_results()
    yield
    clear_stored_command_results()


@pytest.fixture(autouse=True)
def _isolated_chrome_theme(_isolated_home_dir):  # type: ignore[no-untyped-def]
    """Pin chrome theme resolution to a deterministic, empty baseline per test.

    The theme picker (the ``/settings`` Theme row, via ``select_theme``)
    intentionally mutates ``os.environ["PIPY_THEME"]`` so the next chrome render
    (which re-reads the ambient env) picks up the new palette. ``monkeypatch``
    cannot undo a value *set* during a test when the key was originally absent,
    so a test that switches the theme would otherwise leak the selected palette
    into every later test's rendered ANSI. Snapshot and restore the relevant env
    vars around each test to contain that.

    Snapshotting alone is not enough for default-theme assertions, though:
    ``resolve_active_theme_name`` consults ``PIPY_THEME``, then the persisted
    ``NativeThemeStore``, then the built-in default, and extension ``ctx.ui``
    theme reads go through that same path. An exported ``PIPY_THEME`` or
    ``PIPY_NATIVE_THEME_PATH`` (or a developer/CI store under ``$HOME``) would
    therefore make "resolves to the default theme" flaky and let a test mutate
    real chrome state. So clear ``PIPY_THEME`` and redirect the store at a fresh,
    nonexistent tmp file: resolution deterministically falls through to the
    default and nothing persists. A test that needs a specific theme/store sets
    these itself — its ``monkeypatch`` runs after this autouse fixture and wins.
    """

    saved = {
        key: os.environ.get(key) for key in ("PIPY_THEME", "PIPY_NATIVE_THEME_PATH")
    }
    os.environ.pop("PIPY_THEME", None)
    fresh_store = _isolated_home_dir / "native-theme.json"
    os.environ["PIPY_NATIVE_THEME_PATH"] = str(fresh_store)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(autouse=True)
def _isolated_native_writer_locks(tmp_path_factory):  # type: ignore[no-untyped-def]
    """Keep DE41 writer lock files out of the developer's real state dir.

    Subprocess probes inherit the variable, so they still meet the same fence.
    A private ``MonkeyPatch`` keeps it set when a test undoes its own patches.
    """

    root = tmp_path_factory.getbasetemp() / "native-writer-locks"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(root))
        yield


@pytest.fixture(autouse=True, scope="session")
def _shared_codemode_cache(tmp_path_factory):  # type: ignore[no-untyped-def]
    """One compiled codemode runtime for a whole test run.

    ``codemode_driver.link_runtime`` links it into the private runtime roots.
    The workers of a parallel run share it too: the codemode worker writes its
    cache files atomically and checks their hashes before it uses them.
    """

    base = tmp_path_factory.getbasetemp()
    if "PYTEST_XDIST_WORKER" in os.environ:
        base = base.parent
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PIPY_TEST_CODEMODE_CACHE", str(base / "codemode-cache"))
        yield


@pytest.fixture(autouse=True)
def _legacy_session_policy(monkeypatch):  # type: ignore[no-untyped-def]
    """Run every test under ``PIPY_DURABLE_DEFAULT=0`` unless it sets the switch.

    Since DE44h new ordinary sessions are durable when the variable is absent.
    The suite's ordinary-route tests (live ``ProviderPort`` injection, JSONL
    trees, the fake provider) exercise the legacy executor, which stays the
    operator rollback, so they keep it explicitly; tests of the durable policy
    set ``1`` or delete the variable themselves (``tests/durable``). This also
    keeps a developer's exported value out of the suite. Subprocesses that
    inherit the environment inherit the pin; a child given a fresh environment
    runs under the released default.
    """

    monkeypatch.setenv("PIPY_DURABLE_DEFAULT", "0")
