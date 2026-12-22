"""DE44h: with ``PIPY_DURABLE_DEFAULT`` absent, new ordinary sessions are durable.

The released default is the durable policy. Every ordinary entry point
(print, JSON, RPC, the terminal, the ordinary SDK) creates a born-durable
SQLite store, or Memory without a session, when the variable is absent;
``0`` keeps the legacy executor for new sessions (the operator rollback) and
reopens an existing store durably; a store created under ``1`` reopens
exactly with the variable absent. The selector matrix under the absent
variable is ``test_session_selection.py`` (``POLICIES``); the cross-mode
smoke and kill paths with it absent are ``test_adoption_rehearsal.py``.
"""

from __future__ import annotations

import os

import pytest
from generation_support import Wire
from test_ordinary_headless import BASE, committed_texts, profile, run, stores
from test_ordinary_rpc import parse
from test_ordinary_tui import run as tui_run
from test_ordinary_tui import terminal as driven  # noqa: F401 - fixture

from pipy_harness import ordinary_selection, ordinary_startup, sdk
from pipy_harness.native.session_policy import read_durable_default

ENV = "PIPY_DURABLE_DEFAULT"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    # The released default: the variable is absent.
    monkeypatch.delenv(ENV, raising=False)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def wire(tmp_path, monkeypatch):
    """Offline test injection: the profile every ordinary route builds."""
    value = Wire()
    monkeypatch.setattr(
        ordinary_startup,
        "startup_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    return value


def legacy_trees(root):
    return sorted(root.rglob("*.jsonl"))


def sid_of(path):
    return path.stem.split("_", 1)[1]


def test_the_variable_absent_selects_the_durable_policy():
    assert ENV not in os.environ
    assert read_durable_default() is True


def test_print_and_json_create_and_reopen_a_store_without_the_variable(
    tmp_path, workspace, monkeypatch, wire
):
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "first")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    (store,) = stores(tmp_path)
    assert store.is_relative_to(tmp_path / "sessions")
    assert legacy_trees(tmp_path) == []
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "second")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    code, streams = run(
        monkeypatch, workspace, "--mode", "json", *BASE, "--session", sid_of(store), "x"
    )
    assert code == 0, streams.stderr
    assert streams.lines()[0]["id"] == sid_of(store)
    assert stores(tmp_path) == [store] and len(wire.calls) == 3
    assert committed_texts(store, workspace, wire) == [
        "first",
        "done",
        "second",
        "done",
        "x",
        "done",
    ]


def test_no_session_runs_on_memory_without_the_variable(
    tmp_path, workspace, monkeypatch, wire
):
    code, streams = run(monkeypatch, workspace, "-p", "--no-session", *BASE, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert stores(tmp_path) == [] and legacy_trees(tmp_path) == []
    assert len(wire.calls) == 1


def test_switch_zero_creates_legacy_and_both_reopen_exactly(
    tmp_path, workspace, monkeypatch, wire
):
    # A session created under 1 ...
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "one")[0] == 0
    (store,) = stores(tmp_path)
    sid = sid_of(store)
    # ... reopens exactly with the variable absent ...
    monkeypatch.delenv(ENV)
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "--session", sid, "two")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    # ... and durably under the rollback value 0 (an existing binding wins).
    monkeypatch.setenv(ENV, "0")
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "--session", sid, "three")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert stores(tmp_path) == [store] and len(wire.calls) == 3
    assert committed_texts(store, workspace, wire)[::2] == ["one", "two", "three"]
    # A new session under 0 is a legacy tree; nothing durable is built.
    code, streams = run(
        monkeypatch, workspace, "-p", "--native-provider", "fake", "legacy"
    )
    assert code == 0, streams.stderr
    (tree,) = legacy_trees(tmp_path)
    assert stores(tmp_path) == [store] and len(wire.calls) == 3
    # The variable absent again: the legacy latest asks for a choice before
    # anything is written ...
    monkeypatch.delenv(ENV)
    before = tree.read_bytes()
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "latest")
    assert code == 2 and "legacy session" in streams.stderr
    assert tree.read_bytes() == before and len(wire.calls) == 3
    # ... and a deliberate selection of the tree keeps the ordinary executor.
    code, streams = run(
        monkeypatch,
        workspace,
        "-p",
        "--native-provider",
        "fake",
        "--session",
        sid_of(tree),
        "again",
    )
    assert code == 0, streams.stderr
    assert tree.read_bytes() != before and legacy_trees(tmp_path) == [tree]
    assert stores(tmp_path) == [store] and len(wire.calls) == 3


def test_rpc_selects_a_durable_server_without_the_variable(tmp_path):
    def kind(*flags):
        selection = ordinary_selection.select_durable_rpc(
            parse(tmp_path, *BASE, *flags), None
        )
        assert selection is not None
        return selection.action, selection.kind

    # -c with nothing to continue creates, as the ordinary server does.
    assert kind() == kind("-c") == ("new", "sqlite")
    assert kind("--no-session") == ("ephemeral", "memory")
    assert stores(tmp_path) == [] and legacy_trees(tmp_path) == []


def test_the_terminal_creates_a_store_without_the_variable(
    tmp_path,
    workspace,
    monkeypatch,
    driven,  # noqa: F811 - the imported fixture
    wire,
):
    code, err = tui_run(monkeypatch, workspace, *BASE)
    assert code == 0, err
    ((binding, initial),) = driven
    (store,) = stores(tmp_path)
    assert binding.created and binding.store == store and initial is None
    assert legacy_trees(tmp_path) == []


def test_the_sdk_is_durable_without_the_variable(tmp_path, workspace):
    wire = Wire()
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, wire), tools={}
    ) as session:
        assert type(session) is not sdk.ProductSession
        assert isinstance(session, sdk.ProductSession)
        session.submit("hello")
    assert len(wire.calls) == 1
    assert stores(tmp_path) == [] and legacy_trees(tmp_path) == []


def test_a_live_provider_port_refuses_by_name_without_the_variable(tmp_path, workspace):
    from test_ordinary_sdk import Recording

    provider = Recording()
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.create_product_session(workspace=workspace, provider=provider)
    assert refused.value.capability == "provider"
    assert f"{ENV}=0" in str(refused.value)
    assert provider.requests == []
    assert stores(tmp_path) == [] and legacy_trees(tmp_path) == []


# -- review round 1: options the durable terminal does not honour -------------------


@pytest.mark.parametrize(
    "flags",
    [["--goal", "ship it"], ["--slug", "task"], ["--root", "archive"]],
    ids=["goal", "slug", "root"],
)
def test_workflow_record_options_refuse_by_name_on_the_terminal(
    tmp_path,
    workspace,
    monkeypatch,
    driven,  # noqa: F811 - the imported fixture
    wire,
    flags,
):
    """The ordinary start writes a ``pipy-session`` workflow record these
    options name; a durable session writes none, so they refuse."""
    code, err = tui_run(monkeypatch, workspace, *BASE, *flags)
    assert code == 2 and "workflow_record" in err and f"{ENV}=0" in err
    assert driven == [] and stores(tmp_path) == [] and legacy_trees(tmp_path) == []
    assert not (workspace / "archive").exists()


def test_verbose_says_the_terminal_draws_no_startup_chrome(
    tmp_path,
    workspace,
    monkeypatch,
    driven,  # noqa: F811 - the imported fixture
    wire,
):
    code, err = tui_run(monkeypatch, workspace, *BASE, "--verbose")
    assert code == 0, err
    assert "--verbose" in err and f"{ENV}=0" in err
    assert len(driven) == 1


def test_an_explicit_default_slug_refuses_too(
    tmp_path,
    workspace,
    monkeypatch,
    driven,  # noqa: F811 - the imported fixture
    wire,
):
    """Review round 2: ``--slug native-repl`` names the record as well."""
    code, err = tui_run(monkeypatch, workspace, *BASE, "--slug", "native-repl")
    assert code == 2 and "workflow_record" in err and "--slug" in err
    assert driven == [] and stores(tmp_path) == []


def test_an_empty_slug_still_fails_the_legacy_record(tmp_path, workspace, monkeypatch):
    """Review round 3: only an omitted ``--slug`` takes the default label."""
    monkeypatch.setenv(ENV, "0")
    code, streams = run(
        monkeypatch, workspace, "--slug", "", "--native-provider", "fake", "--no-tools"
    )
    assert code == 2 and "slug" in streams.stderr
