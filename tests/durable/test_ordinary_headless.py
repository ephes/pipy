"""DE44d: ordinary print, stdin and ``--mode json`` on the durable product.

``pipy -p``/``--print``, a prompt on stdin and ``--mode json`` read
``PIPY_DURABLE_DEFAULT`` once and select their session through the DE44a
selector before any executor exists. Under ``1`` a new session is a
born-durable SQLite store in the workspace bucket (Memory with
``--no-session``); an existing durable store opens durably under either
value; a legacy JSONL selection keeps the ordinary executor. The run uses
the DE44c product binding (``DurableBackedProductSession``). Every flag or
input the binding cannot keep refuses by name before any store write or
provider call. SQLite evidence comes from fresh processes: the print writer
is SIGKILLed at each cut and a different process recovers in JSON mode.
"""

from __future__ import annotations

import io
import json
import signal
import sqlite3
from contextlib import closing

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_product_process import PROGRAM, SUPPORT
from tool_support import CountedWire, counts

from pipy_harness import cli, headless_durable, sdk, tui_durable
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.durable import sqlite as durable_sqlite
from pipy_harness.native.session_activity import read_activity
from pipy_harness.native.session_tree import NativeSessionTree

ENV = "PIPY_DURABLE_DEFAULT"
BASE = ["--no-tools", "-ne"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


def profile(root, wire, spec=SPEC, thinking=None):
    return sdk.DurableProviderProfile(
        spec,
        auth_path=root / "auth" / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        thinking=thinking,
    )


@pytest.fixture
def wire(tmp_path, monkeypatch):
    """Offline test injection: the profile the headless path builds."""
    value = Wire()
    monkeypatch.setattr(
        headless_durable,
        "headless_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    return value


class Stdin(io.StringIO):
    def isatty(self):
        return False


class Streams:
    """The process streams one ``cli.main`` call writes."""

    def __init__(self, monkeypatch, stdin=""):
        self.out = io.BytesIO()
        self.err = io.StringIO()
        stdout = io.TextIOWrapper(self.out, encoding="utf-8", write_through=True)
        monkeypatch.setattr("sys.stdout", stdout)
        monkeypatch.setattr("sys.stderr", self.err)
        monkeypatch.setattr("sys.stdin", Stdin(stdin))

    @property
    def stdout(self):
        return self.out.getvalue().decode("utf-8")

    @property
    def stderr(self):
        return self.err.getvalue()

    def lines(self):
        return [json.loads(line) for line in self.stdout.splitlines()]


def run(monkeypatch, workspace, *argv, stdin=""):
    streams = Streams(monkeypatch, stdin)
    code = cli.main([*argv, "--cwd", str(workspace)])
    return code, streams


def session_files(root):
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.suffix in (".sqlite", ".jsonl") and p.name != "effects.sqlite"
    )


def stores(root):
    return [p for p in root.rglob("*.sqlite") if p.name != "effects.sqlite"]


def committed_texts(path, workspace, wire):
    with sdk.open_durable_sync_session(
        path, workspace=workspace, profile=profile(path.parent, wire), tools={}
    ) as session:
        return [m.decode().content.value for m in session.completed().messages]


# -- the switch and the selection ------------------------------------------------


def test_invalid_switch_refuses_before_any_file(tmp_path, workspace, monkeypatch):
    monkeypatch.setenv(ENV, "yes")
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "hello")
    assert code == 2
    assert ENV in streams.stderr and streams.stdout == ""
    assert session_files(tmp_path) == []


def test_print_creates_one_store_and_continue_reopens_it(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "first")
    assert (code, streams.stdout) == (0, "done\n")
    (store,) = stores(tmp_path)
    assert not list(tmp_path.rglob("*.jsonl"))
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "second")
    assert (code, streams.stdout) == (0, "done\n")
    assert stores(tmp_path) == [store] and len(wire.calls) == 2
    assert committed_texts(store, workspace, wire) == [
        "first",
        "done",
        "second",
        "done",
    ]


def test_json_mode_writes_the_header_the_events_and_one_settle(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch, workspace, "--mode", "json", *BASE, "--session-id", "abc", "hi"
    )
    assert code == 0, streams.stderr
    lines = streams.lines()
    header = lines[0]
    assert header["type"] == "session" and header["id"] == "abc"
    assert header["cwd"] == str(workspace.resolve())
    types = [line["type"] for line in lines]
    assert types[1] == "agent_start" and types[-1] == "agent_settled"
    assert types.count("agent_settled") == 1 and "agent_end" in types
    ends = [line["message"] for line in lines if line["type"] == "message_end"]
    assert [m["role"] for m in ends] == ["user", "assistant"]
    assert streams.stderr == ""
    (store,) = stores(tmp_path)
    assert "_abc.sqlite" in store.name


def test_no_session_runs_on_memory_without_session_files(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", "--no-session", *BASE, "hi")
    assert (code, streams.stdout) == (0, "done\n")
    assert session_files(tmp_path) == [] and len(wire.calls) == 1


def test_stdin_utf8_multiline_prompt_is_one_input(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    text = "Zeile eins\nÄpfel ✓ 🍎\n\nletzte Zeile\n"
    code, streams = run(monkeypatch, workspace, "-p", *BASE, stdin=text)
    assert (code, streams.stdout) == (0, "done\n")
    (store,) = stores(tmp_path)
    assert committed_texts(store, workspace, wire) == [text, "done"]


@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]])
def test_empty_input_refuses_before_any_file(
    tmp_path, workspace, monkeypatch, wire, mode
):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, *mode, *BASE, stdin=" \n\t")
    assert code == 2 and "requires a prompt" in streams.stderr
    assert streams.stdout == "" and session_files(tmp_path) == []
    assert wire.calls == []


@pytest.mark.parametrize(
    ("argv", "capability"),
    [
        # DE44i: the built-in tools are bound; extensions still need -ne.
        (["-p", "hello"], "extensions"),
        (["-p", "--no-tools", "hello"], "extensions"),
        (["-p", "-ne", "--tools", "read", "hello"], "tools"),
        (["-p", "-ne", "--exclude-tools", "bash", "hello"], "tools"),
        # Review round 1: the flags refuse even where their options normalize
        # to a plain selection.
        (["-p", "-ne", "--tools", "", "hello"], "tools"),
        (["-p", "-ne", "--tools", "read,+write", "hello"], "tools"),
        (["-p", "-ne", "--exclude-tools", "", "hello"], "tools"),
        (["-p", "-ne", "--no-tools", "--no-builtin-tools", "hello"], "tools"),
        (["-p", "-ne", "--tool-budget", "10", "hello"], "tool_budget"),
        (["-p", *BASE, "-e", "ext.py", "hello"], "extensions"),
        (["-p", *BASE, "--api-key", "k", "hello"], "api_key"),
        (["-p", *BASE, "/compact"], "commands"),
        (["-p", *BASE, "read @notes.txt"], "file_references"),
        (["--mode", "json", *BASE, "see @image:shot.png"], "file_references"),
    ],
)
def test_unbound_options_refuse_by_name_before_any_file(
    tmp_path, workspace, monkeypatch, wire, argv, capability
):
    monkeypatch.setenv(ENV, "1")
    (workspace / "notes.txt").write_text("private")
    code, streams = run(monkeypatch, workspace, *argv)
    assert code == 2, streams.stderr
    assert f"{capability} is not supported" in streams.stderr
    assert streams.stdout == "" and session_files(tmp_path) == []
    assert wire.calls == []


def test_an_invalid_tool_budget_fails_as_in_the_ordinary_run(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "--tool-budget", "0", "x")
    assert code == 2 and "--tool-budget must be in" in streams.stderr
    assert session_files(tmp_path) == [] and wire.calls == []


def test_empty_resume_picker_on_a_terminal_starts_new(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    streams = Streams(monkeypatch)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(tui_durable, "_stderr_is_tty", lambda: True)
    code = cli.main(["-p", "-r", *BASE, "hi", "--cwd", str(workspace)])
    assert code == 0, streams.stderr
    assert len(stores(tmp_path)) == 1


def test_resume_with_stderr_redirected_continues_the_latest_store(
    tmp_path, workspace, monkeypatch, wire
):
    """The picker draws on stderr, so ``-r`` opens it only when stderr is
    a terminal too; otherwise it continues the latest store and stdout keeps
    only the result (DE44a2 rebase review 2)."""
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(tui_durable, "_stderr_is_tty", lambda: False)

    def no_picker(*_args):
        raise AssertionError("the picker ran")

    monkeypatch.setattr(tui_durable, "pick_session", no_picker)
    code, streams = run(monkeypatch, workspace, "-p", "-r", *BASE, "second")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert len(stores(tmp_path)) == 1 and len(wire.calls) == 2


def test_session_with_resume_flag_on_a_terminal_opens_the_store(
    tmp_path, workspace, monkeypatch, wire
):
    """``--session`` takes precedence over ``-r``, as in the ordinary CLI,
    so no picker is involved."""
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(tui_durable, "_stderr_is_tty", lambda: True)
    code, streams = run(
        monkeypatch, workspace, "-p", "-r", "--session", str(store), *BASE, "second"
    )
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert len(wire.calls) == 2


@pytest.mark.parametrize(
    ("flags", "capability"),
    [
        (["--no-context-files"], "no_context_files"),
        (["--system-prompt", "Other."], "system_prompt"),
        (["--append-system-prompt", "More."], "append_system_prompt"),
    ],
)
def test_prompt_flags_refuse_when_continuing_a_store(
    tmp_path, workspace, monkeypatch, wire, flags, capability
):
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, *flags, "again")
    assert code == 2 and f"{capability} is not supported" in streams.stderr
    assert len(wire.calls) == 1
    assert committed_texts(store, workspace, wire) == ["first", "done"]


def test_a_missing_workspace_refuses_before_any_file(tmp_path, monkeypatch, wire):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, tmp_path / "missing", "-p", *BASE, "hi")
    assert code == 2 and "cwd is not a directory" in streams.stderr
    assert session_files(tmp_path) == [] and wire.calls == []


def test_json_refuses_a_store_whose_history_it_cannot_project(
    tmp_path, workspace, monkeypatch, wire
):
    """A born-durable store in the bucket forked in place: JSON refuses
    before the writer's activity marker, so the refusal does not change
    what ``-c`` selects; print still continues it."""
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    with sdk.open_durable_sync_session(
        store, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
    ) as session:
        session.fork(session.completed().messages[-1].entry_id)
    marker = read_activity(store)
    assert marker is not None
    code, streams = run(monkeypatch, workspace, "--mode", "json", "-c", *BASE, "x")
    assert code == 2 and "json_events is not supported" in streams.stderr
    assert streams.stdout == "" and len(wire.calls) == 1
    assert read_activity(store) == marker
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "in the fork")
    assert (code, streams.stdout) == (0, "done\n")


def test_the_projection_check_reads_the_repaired_view_before_the_marker(
    tmp_path, workspace, monkeypatch
):
    """The JSON open checks the projection after the open-time repairs
    (validation, then the pre-DE19c retry relink) and before the writer's
    activity marker, all under the writer lease."""
    from pipy_harness import durable_product_api as api

    path = workspace / "product.sqlite"
    sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
    ).close()
    order = []
    for name in ("link_legacy_retries", "mark_writer", "_projectable"):
        real = getattr(api, name)

        def record(*args, _real=real, _name=name, **kwargs):
            order.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(api, name, record)
    sdk.open_durable_sync_session(
        path,
        workspace=workspace,
        profile=profile(tmp_path, Wire()),
        tools={},
        _require_projection=True,
    ).close()
    assert order[:3] == ["link_legacy_retries", "_projectable", "mark_writer"]


def test_json_continues_a_store_whose_retry_link_the_open_repairs(
    tmp_path, workspace, monkeypatch, wire
):
    """A failed run answered by an authorized retry whose run link is
    missing (a store from before DE19c): the committed view is projectable
    only once the writer's open relinks the retry, so JSON continues it."""
    import asyncio

    from test_run_ownership import NONCE
    from test_submission_settlement import Failing

    from pipy_harness import durable_product_api as api
    from pipy_harness.native.durable.submissions import RETRY_RUN

    path = workspace / "product.sqlite"

    async def legacy():
        failing = Failing(fail_at=(0,))
        async with await api.create_durable_product_session(
            path, workspace=workspace, profile=profile(tmp_path, failing), tools={}
        ) as product:
            first = await product.submit("first")
            assert (await product.resume()).inspection.outcome == "failed"
            retry = await product.authorize_retry(first.generation_task_id, nonce=NONCE)
            selected = api.DurableRunSelection(retry.new_task_id, NONCE)
            assert (await product.resume(selected)).inspection.outcome == "completed"
            cid, key = product._conversation_id, str(retry.new_task_id)

            def unlink(tx):
                tx.retire_doc(RETRY_RUN, conversation_id=cid, key=key)

            await asyncio.to_thread(product._session.commit, unlink)

    asyncio.run(asyncio.wait_for(legacy(), 30))
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch, workspace, "--mode", "json", *BASE, "--session", str(path), "x"
    )
    assert code == 0, streams.stderr
    lines = streams.lines()
    assert lines[-1]["type"] == "agent_settled" and len(wire.calls) == 1


def test_an_unreadable_committed_view_stays_a_store_error_in_json(
    tmp_path, workspace, monkeypatch, wire
):
    """Only a readable view the projection rejects is ``json_events``; a
    view the store cannot read is the store error (status 1)."""
    from pipy_harness.native.durable import completed_values

    path = workspace / "product.sqlite"
    sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
    ).close()

    def unreadable(*_args, **_kwargs):
        completed_values.refuse()

    monkeypatch.setattr(completed_values, "capture", unreadable)
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch, workspace, "--mode", "json", *BASE, "--session", str(path), "x"
    )
    assert code == 1, streams.stderr
    assert "durable session unavailable" in streams.stderr
    assert "json_events" not in streams.stderr and wire.calls == []


@pytest.mark.parametrize(
    ("retry", "expected"),
    [
        ({"enabled": False, "maxRetries": 5}, (False, 0, 500, 10000)),
        ({"maxRetries": 4, "provider": {"maxRetries": 0}}, (False, 0, 2000, 60000)),
        ({"maxRetries": 100, "baseDelayMs": 0}, (True, 9, 500, 60000)),
        ({}, (True, 3, 2000, 60000)),
    ],
)
def test_the_ordinary_retry_policy_bounds_the_generation(workspace, retry, expected):
    from pipy_harness.native.durable.generation_backoff import GenerationRetry
    from pipy_harness.native.settings import SettingsManager

    (workspace / ".pipy").mkdir()
    (workspace / ".pipy" / "settings.json").write_text(json.dumps({"retry": retry}))
    settings = SettingsManager.for_workspace(workspace, project_trusted=True)
    assert headless_durable._generation_retry(settings) == GenerationRetry(*expected)


def test_fork_of_a_durable_store_runs_in_a_named_child(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    from pipy_harness.native.session_discovery import discover_sessions

    code, streams = run(
        monkeypatch,
        workspace,
        "-p",
        *BASE,
        "--fork",
        str(store),
        "--name",
        "child",
        "x",
    )
    assert code == 0, streams.stderr
    rows = discover_sessions(store.parent)
    assert len(rows) == 2 and len(wire.calls) == 2
    assert rows[0].name == "child" and rows[0].path != store
    messages = wire.calls[1][1]["body"]["messages"]
    assert [m["role"] for m in messages[-3:]] == ["user", "assistant", "user"]
    assert messages[-3]["content"] == "first" and messages[-1]["content"] == "x"


def test_fork_with_the_builtin_tools_binds_them_and_the_stops(
    tmp_path, workspace, monkeypatch, wire
):
    from pipy_harness.durable_viewer import open_durable_viewer
    from pipy_harness.native.durable.tool_stops import stored

    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", "-ne", "first")[0] == 0
    (store,) = stores(tmp_path)
    code, streams = run(monkeypatch, workspace, "-p", "-ne", "--fork", str(store), "x")
    assert code == 0, streams.stderr
    (child,) = [path for path in stores(tmp_path) if path != store]
    tools = [t["function"]["name"] for t in wire.calls[1][1]["body"]["tools"]]
    assert sorted(tools) == ["bash", "edit", "find", "grep", "ls", "read", "write"]
    for path in (store, child):
        with open_durable_viewer(path, workspace=workspace) as viewer:
            assert viewer._stable(lambda v=viewer: stored(v._storage)) == {
                "budget": 50,
                "malformed": 3,
            }


def test_latest_legacy_session_requires_a_choice(
    tmp_path, workspace, monkeypatch, wire
):
    tree = NativeSessionTree.create(workspace.resolve())
    tree.append_session_info("name old")
    tree.close_writer()
    legacy = session_files(tmp_path)
    assert legacy
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "x")
    assert code == 2 and "legacy session" in streams.stderr
    assert session_files(tmp_path) == legacy and wire.calls == []


def test_legacy_policy_keeps_the_ordinary_print_run(tmp_path, workspace, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("the legacy policy must not build a durable profile")

    monkeypatch.setattr(headless_durable, "headless_profile", refuse)
    for value in (None, "0"):
        if value is not None:
            monkeypatch.setenv(ENV, value)
        code, streams = run(
            monkeypatch, workspace, "-p", "--native-provider", "fake", "hello"
        )
        assert code == 0, streams.stderr
    assert stores(tmp_path) == []
    assert len(list(tmp_path.rglob("*.jsonl"))) == 2


@pytest.mark.parametrize("value", [None, "0", "1"])
def test_an_existing_store_opens_durably_under_every_policy(
    tmp_path, workspace, monkeypatch, wire, value
):
    path = workspace / "product.sqlite"
    sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
    ).close()
    if value is not None:
        monkeypatch.setenv(ENV, value)
    code, streams = run(
        monkeypatch, workspace, "--mode", "json", *BASE, "--session", str(path), "x"
    )
    assert code == 0, streams.stderr
    assert streams.lines()[0]["id"] is None and len(wire.calls) == 1
    assert committed_texts(path, workspace, wire) == ["x", "done"]


def test_another_profile_refuses_before_admission(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    assert run(monkeypatch, workspace, "-p", *BASE, "first")[0] == 0
    (store,) = stores(tmp_path)
    other = NativeModelSpec("openai", "gpt-other", "Other", "openai-completions")
    monkeypatch.setattr(
        headless_durable,
        "headless_profile",
        lambda *_a, **_k: profile(tmp_path, wire, other),
    )
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "second")
    assert code != 0 and streams.stdout == ""
    assert "pipy:" in streams.stderr and len(wire.calls) == 1
    assert committed_texts(store, workspace, wire) == ["first", "done"]


def test_continuing_applies_this_invocations_thinking_level(
    tmp_path, workspace, monkeypatch
):
    """As an ordinary ``-c --thinking``: the store binds provider, model and
    API; the thinking level is the invocation's. The real profile builder
    resolves ``--thinking`` for the selected catalog model; the test copies
    that level into the offline fixture profile (another model and
    transport) and checks the continued session sends it."""
    reasoning = NativeModelSpec(
        "openai", "gpt-test", "Test", "openai-completions", reasoning=True
    )
    built = headless_durable.headless_profile
    wire = Wire()

    def offline(args, root, settings):
        level = built(args, root, settings)._driver.thinking
        return profile(tmp_path, wire, reasoning, level)

    monkeypatch.setattr(headless_durable, "headless_profile", offline)
    monkeypatch.setenv(ENV, "1")
    model = ["--native-provider", "openai", "--native-model", "gpt-6.1-sol"]
    for extra, level, text in (([], "low", "first"), (["-c"], "high", "second")):
        code, streams = run(
            monkeypatch,
            workspace,
            "-p",
            *extra,
            *model,
            "--thinking",
            level,
            *BASE,
            text,
        )
        assert code == 0, streams.stderr
    efforts = [json.dumps(kwargs, default=str) for _url, kwargs in wire.calls]
    assert '"reasoning_effort": "low"' in efforts[0]
    assert '"reasoning_effort": "high"' in efforts[1]
    (store,) = stores(tmp_path)
    texts = committed_texts(store, workspace, wire)
    assert texts == ["first", "done", "second", "done"]


def test_an_explicit_input_runtime_is_validated_as_ordinary_startup(
    tmp_path, workspace, monkeypatch, wire
):
    monkeypatch.setenv(ENV, "1")
    code, streams = run(
        monkeypatch, workspace, "-p", "--input-runtime", "readline", *BASE, "hi"
    )
    assert code == 2 and streams.stdout == ""
    assert "readline" in streams.stderr
    assert wire.calls == [] and stores(tmp_path) == []


def test_a_failed_run_reports_on_stderr_with_status_one(
    tmp_path, workspace, monkeypatch
):
    failing = Wire(failure=True)
    monkeypatch.setattr(
        headless_durable,
        "headless_profile",
        lambda *_a, **_k: profile(tmp_path, failing),
    )
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, workspace, "-p", "--no-session", *BASE, "hi")
    assert code == 1 and streams.stdout == ""
    assert "run failed with DurableRunFailed" in streams.stderr
    assert "private" not in streams.stderr


def test_the_request_carries_the_ordinary_system_prompt(
    tmp_path, workspace, monkeypatch, wire
):
    (workspace / "AGENTS.md").write_text("Always answer in German.")
    monkeypatch.setenv(ENV, "1")
    code, _ = run(
        monkeypatch,
        workspace,
        "-p",
        "--no-session",
        *BASE,
        "--append-system-prompt",
        "Be brief.",
        "hi",
    )
    assert code == 0
    body = wire.calls[0][1]["body"]
    system = body["messages"][0]
    assert system["role"] == "system"
    assert "Always answer in German." in system["content"]
    assert "Be brief." in system["content"]
    code, _ = run(
        monkeypatch, workspace, "-p", "--no-session", *BASE, "--no-context-files", "hi"
    )
    assert code == 0
    system = wire.calls[1][1]["body"]["messages"][0]
    assert "Always answer in German." not in system["content"]


# -- SIGKILL cuts of the print writer, recovered by JSON mode ----------------------


PRINT_MAIN = r"""
import os
os.environ['PIPY_DURABLE_DEFAULT']='1'
# The recovering test process's lock namespace.
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
from contextlib import redirect_stdout
from pipy_harness import cli, headless_durable, product_durable
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
headless_durable.headless_profile=lambda *a,**k:profile
original_submit=product_durable.DurableBackedProductSession.submit
def submit(self,content):
    if cut=='before-admission': barrier(cut)
    return original_submit(self,content)
product_durable.DurableBackedProductSession.submit=submit
wire.names=()
armed=True
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-tools','-ne','--cwd',str(root),'--session-dir',str(root/'sessions'),'input'])
raise AssertionError('required kill barrier absent')
"""
PRINT_PROGRAM = PROGRAM.split("async def main():", 1)[0] + PRINT_MAIN


def _generation_records(store):
    with closing(sqlite3.connect(store)) as db:
        rows = [
            durable_sqlite._decode(r[0]) for r in db.execute("SELECT record FROM tasks")
        ]
    return [row for row in rows if row["kind"] == "pi.generation"]


def _runs(lines):
    """The message texts of each run, checking that every ``agent_end``
    closes an ``agent_start`` of the same stream."""
    runs: list[list[str]] = []
    current: list[str] | None = None
    for line in lines:
        if line["type"] == "agent_start":
            assert current is None, lines
            current = []
        elif line["type"] == "agent_end":
            assert current is not None, lines
            runs.append(current)
            current = None
        elif line["type"] == "message_end":
            assert current is not None, lines
            content = line["message"]["content"]
            if not isinstance(content, str):
                content = "".join(part.get("text", "") for part in content)
            current.append(content)
    assert current is None, lines
    return runs


def _requests(root):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [body for (body,) in db.execute("SELECT body FROM providers")]


@pytest.mark.parametrize(
    "cut",
    ["before-admission", "admission", "provider-inflight", "provider-receipt", "final"],
)
def test_print_writer_killed_then_json_mode_recovers(tmp_path, monkeypatch, cut):
    """SIGKILL the ordinary print writer at each cut; a fresh process in JSON
    mode continues the same session. Before admission nothing was accepted;
    after it the original run settles once before the next input; a stored
    receipt prevents another request for it; a request cut in flight is
    charged and sent again (DE17)."""
    with Child(PRINT_PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert (tmp_path / "killed-print-output.txt").read_text() == ""
    (store,) = stores(tmp_path / "sessions")
    sent = {"before-admission": 0, "admission": 0, "provider-inflight": 1}
    assert before["counts"]["providers"] == sent.get(cut, 1)
    # The killed writer's profile: its request material lives beside its
    # auth store, which a recovering profile must name too.
    recovery = sdk.DurableProviderProfile(
        SPEC,
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=CountedWire(tmp_path, ()),
    )
    monkeypatch.setattr(headless_durable, "headless_profile", lambda *a, **k: recovery)
    monkeypatch.setenv(ENV, "1")
    streams = Streams(monkeypatch)
    code = cli.main(
        [
            "--mode",
            "json",
            "-c",
            *BASE,
            "--cwd",
            str(tmp_path),
            "--session-dir",
            str(tmp_path / "sessions"),
            "next",
        ]
    )
    assert code == 0, streams.stderr
    lines = streams.lines()
    assert lines[0]["type"] == "session" and lines[-1]["type"] == "agent_settled"
    # Every run the stream shows is whole: a run the kill left open is
    # projected from its start, then the next input's run.
    recovered = [] if cut in ("before-admission", "final") else [["input", "done"]]
    assert _runs(lines[1:-1]) == [*recovered, ["next", "done"]]
    assert stores(tmp_path / "sessions") == [store]
    texts = committed_texts(store, tmp_path, Wire())
    if cut == "before-admission":
        assert texts == ["next", "done"]
        assert counts(tmp_path)["providers"] == 1
    else:
        assert texts == ["input", "done", "next", "done"]
        # One request per input; the in-flight one was charged and resent.
        resent = 1 if cut == "provider-inflight" else 0
        assert counts(tmp_path)["providers"] == 2 + resent
    if cut == "provider-inflight":
        # DE17: the request cut off in flight was charged and sent again
        # after its stored backoff (2000 ms base delay), once.
        first = _generation_records(store)[0]
        assert first["endedAt"] - first["startedAt"] >= 2000
        bodies = _requests(tmp_path)
        assert bodies[0] == "inflight"
        resent = json.loads(bodies[1])["messages"]
        assert resent[-1] == {"role": "user", "content": "input"}


def test_output_lost_after_the_final_commit_is_reconstructed_without_credentials(
    tmp_path,
):
    """The answer committed before the kill prints from committed state:
    ``pipy durable resume`` reopens the terminal run without a profile and
    makes no provider call."""
    with Child(PRINT_PROGRAM, str(tmp_path), SUPPORT, "final", home=tmp_path) as child:
        child.expect("final")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    (store,) = stores(tmp_path / "sessions")
    sent = counts(tmp_path)
    import subprocess
    import sys

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pipy_harness.cli",
            "durable",
            "resume",
            "--store",
            str(store),
            "--workspace",
            str(tmp_path),
            "--format",
            "text",
        ],
        capture_output=True,
        timeout=60,
        env={
            "HOME": str(tmp_path),
            "PATH": "/usr/bin:/bin",
            "PIPY_NATIVE_WRITER_LOCK_DIR": str(tmp_path / "locks"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == b"done\n" and counts(tmp_path) == sent


# -- DE44i: the built-in tools under the stored ordinary tool stops -----------------


def _script_profile(tmp_path, monkeypatch, *rounds):
    from test_ordinary_tool_stops import Script

    value = Script(*rounds)
    monkeypatch.setattr(
        headless_durable, "headless_profile", lambda *_a, **_k: profile(tmp_path, value)
    )
    return value


def test_print_and_json_run_the_builtin_tools(tmp_path, workspace, monkeypatch):
    from pipy_harness.native.durable import tool_stops
    from pipy_harness.native.durable.inspection_read import peek_document
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    monkeypatch.setenv(ENV, "1")
    (workspace / "notes.txt").write_text("hello\n")
    wire = _script_profile(tmp_path, monkeypatch, (("ls", '{"path": "."}'),), ())
    code, streams = run(monkeypatch, workspace, "-p", "-ne", "list the files")
    assert code == 0, streams.stderr
    assert streams.stdout == "done\n"
    offered = sorted(t["function"]["name"] for t in wire.calls[0][1]["body"]["tools"])
    assert offered == sorted(["bash", "edit", "find", "grep", "ls", "read", "write"])
    assert "notes.txt" in wire.calls[1][1]["body"]["messages"][-1]["content"]
    (store,) = stores(tmp_path)
    storage = open_sqlite_storage(str(store), mode="open")
    try:
        stops = peek_document(storage, tool_stops.TOOL_STOPS, None)
    finally:
        storage.close()
    assert stops is not None and stops["value"] == {"budget": 50, "malformed": 3}
    # JSON continues the same store and shows the tool's execution.
    wire.rounds = [(("read", '{"path": "notes.txt"}'),), ()]
    code, streams = run(monkeypatch, workspace, "--mode", "json", "-c", "-ne", "read")
    assert code == 0, streams.stderr
    types = [line["type"] for line in streams.lines()]
    assert "tool_execution_start" in types and "tool_execution_end" in types
    assert stores(tmp_path) == [store]
    # The store keeps its tools: continuing it without them refuses.
    code, streams = run(monkeypatch, workspace, "-p", "-c", *BASE, "more")
    assert code == 2 and "tools is not supported" in streams.stderr
    assert len(wire.calls) == 4


@pytest.mark.parametrize("no_skills", [False, True])
def test_no_skills_keeps_global_skills_out_of_the_stored_prompt(
    tmp_path, workspace, monkeypatch, no_skills
):
    """Review round 1: with tools the prompt lists the skills the read
    tool can load; ``--no-skills`` keeps the default ones out, as in the
    ordinary run, and refuses when continuing a store (its template is
    fixed)."""
    monkeypatch.setenv(ENV, "1")
    skills = tmp_path / "PIPY_CONFIG_HOME" / "skills"
    skills.mkdir(parents=True)
    (skills / "lint.md").write_text(
        "---\nname: lint\ndescription: Lint the code\n---\nbody\n"
    )
    wire = _script_profile(tmp_path, monkeypatch)
    flags = ["--no-skills"] if no_skills else []
    code, streams = run(monkeypatch, workspace, "-p", "-ne", *flags, "hello")
    assert code == 0, streams.stderr
    body = wire.calls[0][1]["body"]
    system = "".join(
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] in ("system", "developer")
    )
    assert ("Lint the code" in system) is not no_skills
    if no_skills:
        code, streams = run(monkeypatch, workspace, "-p", "-c", "-ne", *flags, "more")
        assert code == 2 and "no_skills is not supported" in streams.stderr
        assert len(wire.calls) == 1


def test_a_default_tools_setting_other_than_the_builtins_refuses(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    config = tmp_path / "PIPY_CONFIG_HOME"
    config.mkdir()
    (config / "settings.json").write_text(json.dumps({"defaultTools": ["read"]}))
    wire = _script_profile(tmp_path, monkeypatch)
    code, streams = run(monkeypatch, workspace, "-p", "-ne", "hello")
    assert code == 2 and "tools is not supported" in streams.stderr
    assert "defaultTools" in streams.stderr
    assert session_files(tmp_path) == [] and wire.calls == []
    # --no-tools binds none whatever the setting says.
    code, streams = run(monkeypatch, workspace, "-p", *BASE, "hello")
    assert code == 0, streams.stderr


TOOL_PRINT_PROGRAM = r"""
import sqlite3
from pathlib import Path
from contextlib import redirect_stdout
sys.path.insert(0,sys.argv[2])
from generation_support import SPEC,Wire
from tool_support import counts,database
root=Path(sys.argv[1]);cut=sys.argv[3];database(root)
os.environ['PIPY_DURABLE_DEFAULT']='1'
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
class Scripted(Wire):
    def post_json(self,url,**kw):
        with sqlite3.connect(root/'effects.sqlite') as db: db.execute('INSERT INTO providers VALUES (?)',('x',))
        first=not self.calls
        self.tool_calls=('bash',) if first else ()
        response=super().post_json(url,**kw)
        if first:
            call=response.body['choices'][0]['message']['tool_calls'][0]
            call['function']['arguments']=json.dumps({'command':'echo effect >> effect.txt'})
        return response
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.tools import bash
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=Scripted())
headless_durable.headless_profile=lambda *a,**k:profile
original=bash.BashTool.invoke
def invoke(self,request,context):
    result=original(self,request,context)
    barrier(cut)
    return result
bash.BashTool.invoke=invoke
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','-ne','--cwd',str(root),'--session-dir',str(root/'sessions'),'input'])
raise AssertionError('required kill barrier absent')
"""


def test_print_killed_in_a_tool_then_json_mode_recovers(tmp_path, monkeypatch):
    """SIGKILL the print writer after the bash tool's effect, before its
    receipt (DE44c acceptance item 9, now reachable through the ordinary
    entry points). JSON mode continues the session: the call is settled
    without running again (bash is unsafe to replay), the run answers once,
    then the next input."""
    with Child(
        TOOL_PRINT_PROGRAM, str(tmp_path), SUPPORT, "tool-effect", home=tmp_path
    ) as child:
        child.expect("tool-effect")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert (tmp_path / "effect.txt").read_text() == "effect\n"
    (store,) = stores(tmp_path / "sessions")
    recovery = sdk.DurableProviderProfile(
        SPEC,
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=CountedWire(tmp_path, ()),
    )
    monkeypatch.setattr(headless_durable, "headless_profile", lambda *a, **k: recovery)
    monkeypatch.setenv(ENV, "1")
    streams = Streams(monkeypatch)
    code = cli.main(
        [
            "--mode",
            "json",
            "-c",
            "-ne",
            "--cwd",
            str(tmp_path),
            "--session-dir",
            str(tmp_path / "sessions"),
            "next",
        ]
    )
    assert code == 0, streams.stderr
    lines = streams.lines()
    types = [line["type"] for line in lines]
    assert types.count("agent_start") == types.count("agent_end") == 2
    assert stores(tmp_path / "sessions") == [store]
    # Not run again; the model read the uncertain result.
    assert (tmp_path / "effect.txt").read_text() == "effect\n"
    with sdk.open_durable_sync_session(store, workspace=tmp_path) as session:
        texts = [m.decode().content.value for m in session.completed().messages]
    assert texts[0] == "input" and texts[-2:] == ["next", "done"]
    assert "Tool execution interrupted; result is uncertain." in texts[2]
    # One request before the kill, then the recovered run's and the next one.
    assert counts(tmp_path)["providers"] == 3
