"""Automatic compaction of ordinary durable sessions.

The ordinary routes (print, JSON, RPC, terminal, SDK and every session
change) give their session the ``compaction.*`` settings, so a long session
is summarized before its request outgrows the model's window. The entries a
summary replaces stay stored. A failed summary leaves the session usable on
its full history, and after ``AUTOMATIC_FAILURES`` failures in a row none is
tried again until one succeeds: each attempt is a paid request.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from compaction_task_support import MANUAL, Both, Summarizer, error, text
from generation_support import Wire
from test_compaction_blocking import BLOCKING
from test_compaction_overflow import Scripted, overflow
from test_compaction_product import create, reopen
from test_initial_submission_identity import stores  # noqa: F401
from test_ordinary_headless import (
    BASE,
    ENV,
    isolated,  # noqa: F401
    profile,
    run,
    workspace,  # noqa: F401
)
from test_ordinary_headless import stores as session_stores
from test_ordinary_rpc import Ordinary, ends
from test_ordinary_rpc import ask as command
from test_ordinary_tool_stops import GOOD, Script, registry
from tool_support import database

from pipy_harness import cli, durable_tui, ordinary_startup, sdk, tui_durable
from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import compaction_task
from pipy_harness.native.durable.agent_settings import (
    HarnessSettings,
    resolve_settings,
)
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, compaction_policy
from pipy_harness.native.durable.compaction_task import (
    AUTOMATIC_FAILURES,
    create_compaction,
)
from pipy_harness.native.durable.report_lines import report_line
from pipy_harness.native.durable.scheduler_reports import compaction_notice
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.submissions import LIVE
from pipy_harness.native.settings import SettingsManager

ENABLED = HarnessSettings(compaction=dict(BLOCKING), retry={"enabled": False})
LARGE = 600


async def live(p: Any) -> dict[str, Any]:
    from pipy_harness.native.durable.inspection_read import peek_document

    storage, cid = p._session._owner.storage, p._conversation_id
    saved = await p._read(lambda: peek_document(storage, LIVE, cid))
    return {} if saved is None else dict(saved["value"])


async def ask(p: Any, label: str, tokens: int = LARGE) -> str | None:
    await p.submit(text(label, tokens))
    outcome: str | None = (await p.resume()).inspection.outcome
    return outcome


# -- repeated failures ---------------------------------------------------------


def test_failed_attempts_stop_at_the_limit_until_a_summary_succeeds(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        summarizer = Summarizer(error(400, "bad request"))
        wire = Both(Wire(), summarizer)
        async with await create(path, wire, ENABLED) as p:
            # Every request is answered on the full history meanwhile.
            for turn in range(AUTOMATIC_FAILURES + 3):
                assert await ask(p, f"u{turn}") == "completed"
            assert len(summarizer.calls) == AUTOMATIC_FAILURES
            failure = (await live(p))["compactionFailure"]
            assert failure["failures"] == AUTOMATIC_FAILURES
        async with await reopen(path, wire, ENABLED) as p:
            # The limit is the session's, not the process's.
            assert await ask(p, "again") == "completed"
            assert len(summarizer.calls) == AUTOMATIC_FAILURES
            # A failed manual one does not start the count again.
            assert (await p.compact()).status == "failed"
            assert (await live(p))["compactionFailure"] == {
                "taskId": (await live(p))["compactionFailure"]["taskId"],
                "trigger": "manual",
                "error": failure["error"],
                "failures": AUTOMATIC_FAILURES,
            }
            assert await ask(p, "still") == "completed"
            assert len(summarizer.calls) == AUTOMATIC_FAILURES + 1
            summarizer.answers = [{"content": "SUMMARY"}]
            assert (await p.compact()).status == "completed"
            assert await live(p) == {}
            calls = len(summarizer.calls)
            assert await ask(p, "after") == "completed"
            assert await ask(p, "more") == "completed"
            assert len(summarizer.calls) > calls

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_overflows_share_the_limit(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    settings = HarnessSettings(
        # Only an overflow starts a compaction.
        compaction={**BLOCKING, "reserveTokens": 1000},
        retry={"enabled": False},
    )

    async def exercise() -> None:
        scripted = Scripted()
        summarizer = Summarizer(error(400, "bad request"))
        wire = Both(scripted, summarizer)
        async with await create(tmp_path / "s.sqlite", wire, settings) as p:
            for label in ("1", "2", "3"):
                assert await ask(p, label) == "completed"
            for turn in range(AUTOMATIC_FAILURES + 2):
                scripted.arm(overflow())
                assert await ask(p, f"o{turn}") == "failed"
            assert len(summarizer.calls) == AUTOMATIC_FAILURES
            # The session is not stuck: a request that fits is answered.
            assert await ask(p, "fits") == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_the_report_line_says_what_happened() -> None:
    from pipy_harness.native.durable.reports import Report, ReportTask
    from pipy_harness.native.durable.scheduler_reports import (
        AutomaticCompactionFailed,
    )

    task = ReportTask(1, "pi.compaction", 1)
    for failures, words in ((1, "(1 of 3 attempts"), (3, "paused"), (4, "/compact")):
        failed = AutomaticCompactionFailed(compaction_notice(failures))
        line = report_line(Report("task_error", failed, task=task))
        assert line == compaction_notice(failures) and words in line


@pytest.mark.parametrize("ending", ["restart limit", "fault"])
def test_a_compaction_that_did_not_end_itself_is_reported_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    path = tmp_path / "session.sqlite"
    settings = HarnessSettings(compaction=MANUAL, retry={"enabled": False})
    reports: list[Any] = []

    async def exercise() -> None:
        wire = Both(Wire())
        async with await create(path, wire, settings) as p:
            for label in ("1", "2", "3"):
                assert await ask(p, label, 100) == "completed"
            task = p._config.profile._compaction_definition(settings)
            cid = p._conversation_id
            task_id = await asyncio.to_thread(
                p._session.commit,
                lambda tx: create_compaction(tx, task, cid, "threshold", None),
            )
        if ending == "fault":

            def broken(*_args: Any) -> str:
                raise RuntimeError("private text")

            monkeypatch.setattr(compaction_task, "summary_prompt", broken)
        else:
            store = open_sqlite_storage(str(path), mode="open")
            session = Session(store)

            def cut_off(tx: Any) -> None:
                tx.set_task({**tx.task(task_id).to_tree(), "restarts": 5})

            await asyncio.to_thread(session.commit, cut_off)
            await asyncio.to_thread(session.close, timeout=5)
        async with await api.open_reporting_product_session(
            reports.append,
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
            settings=settings,
        ) as p:
            assert await ask(p, "next", 100) == "completed"
            assert (await live(p))["compactionFailure"]["trigger"] == "threshold"
        assert wire.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))
    lines = [report_line(value) for value in reports]
    assert lines.count(compaction_notice(1)) == 1


def test_a_failure_in_a_fork_within_the_store_is_reported(tmp_path: Path) -> None:
    reports: list[Any] = []

    async def exercise() -> None:
        wire = Both(Wire(), Summarizer(error(400, "bad request")))
        async with await api.create_reporting_product_session(
            reports.append,
            tmp_path / "session.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
            settings=ENABLED,
        ) as p:
            assert await ask(p, "u0") == "completed"
            await p.clone()
            assert await ask(p, "u1") == "completed"
            assert (await live(p))["compactionFailure"]["trigger"] == "threshold"

    asyncio.run(asyncio.wait_for(exercise(), 60))
    lines = [report_line(value) for value in reports]
    assert lines.count(compaction_notice(1)) == 1


def test_a_migrated_session_keeps_its_imported_summary(tmp_path: Path) -> None:
    """The imported summary rides the system prompt until a new summary cuts
    past it, so the new one has to be told of it."""
    from test_legacy_activation import staged_and_validated

    from pipy_harness.native.session_migration import activate_staged_session

    source, root, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=root)
    settings = HarnessSettings(compaction={**MANUAL, "keepRecentTokens": 1})

    async def exercise() -> None:
        wire = Both(Wire())
        async with await api.open_durable_product_session(
            staged.path,
            workspace=root,
            profile=profile(tmp_path, wire),
            tools={},
            settings=settings,
        ) as p:
            assert await ask(p, "next", 10) == "completed"
            assert await ask(p, "more", 10) == "completed"
            for _ in range(2):
                assert (await p.compact()).status == "completed"
                assert await ask(p, "after", 10) == "completed"
        first, second = (
            call["body"]["messages"][-1]["content"] for call in wire.summarizer.calls
        )
        # Told once: the first summary holds it from then on.
        assert first.count("checkpoint cut") == 1
        assert "checkpoint cut" not in second and "SUMMARY" in second

    asyncio.run(asyncio.wait_for(exercise(), 60))


# -- the settings --------------------------------------------------------------


def manager(tmp_path: Path, **compaction: Any) -> SettingsManager:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"compaction": compaction}))
    return SettingsManager(global_path=path)


def policy(settings: SettingsManager | None) -> Any:
    source: Any = ordinary_startup.harness_settings(settings)
    return compaction_policy(resolve_settings(source()), "openai", "gpt-test", None)


def test_the_settings_are_the_session_s_policy(tmp_path: Path) -> None:
    for default in (None, manager(tmp_path)):
        found = policy(default)
        assert (found.enabled, found.reserve_tokens) == (True, 16384)
        assert (found.keep_recent_tokens, found.background_tokens) == (20000, 0)
        assert found.window(128_000) == 128_000
    settings = manager(
        tmp_path,
        enabled=False,
        reserveTokens=5,
        keepRecentTokens=7,
        contextWindow=9000,
    )
    found = policy(settings)
    assert (found.enabled, found.reserve_tokens) == (False, 5)
    assert found.keep_recent_tokens == 7
    # The ceiling only lowers the model's window.
    assert (found.window(128_000), found.window(8000)) == (9000, 8000)


def test_an_invalid_budget_value_takes_its_default(tmp_path: Path) -> None:
    found = policy(
        manager(tmp_path, enabled=False, reserveTokens=-1, contextWindow=9000)
    )
    assert (found.enabled, found.reserve_tokens) == (False, 16384)
    assert found.window(128_000) == 9000
    found = policy(manager(tmp_path, reserveTokens=5, contextWindow=0))
    assert (found.reserve_tokens, found.window(128_000)) == (5, 128_000)


def test_a_model_has_its_own_context_window_ceiling() -> None:
    models = {"openai/gpt-test": {"contextWindow": 500}}
    settings = HarnessSettings(
        compaction={"contextWindow": 9000, "modelOverrides": models}
    )
    for model, ceiling in (("gpt-test", 500), ("gpt-other", 9000)):
        found = compaction_policy(resolve_settings(settings), "openai", model, None)
        assert found.window(128_000) == ceiling


def test_the_context_window_ceiling_moves_the_threshold(
    tmp_path: Path,
    stores: Any,  # noqa: F811
) -> None:
    compaction = {**BLOCKING, "reserveTokens": 0, "contextWindow": 500}

    async def exercise() -> None:
        wire = Both(Wire())
        settings = HarnessSettings(compaction=compaction)
        async with await create(tmp_path / "s.sqlite", wire, settings) as p:
            assert await ask(p, "u1") == "completed"
            assert await ask(p, "u2") == "completed"
            assert len(wire.summarizer.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 60))


# -- the ordinary routes -------------------------------------------------------


@pytest.fixture
def wire(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Both:
    value = Both(Wire())
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setattr(
        ordinary_startup,
        "startup_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    return value


def configure(tmp_path: Path, **compaction: Any) -> None:
    path = tmp_path / "PIPY_CONFIG_HOME" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    values = {**BLOCKING, "enabled": True, **compaction}
    path.write_text(json.dumps({"compaction": values, "retry": {"enabled": False}}))


@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]])
def test_a_long_session_is_summarized_and_keeps_its_history(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    wire: Both,
    mode: list[str],
) -> None:
    configure(tmp_path)
    prompts = [text(f"u{turn}", LARGE) for turn in range(4)]
    for turn, prompt in enumerate(prompts):
        more = ["-c"] if turn else []
        code, streams = run(monkeypatch, workspace, *mode, *more, *BASE, prompt)
        assert (code, streams.stderr) == (0, "")
    assert len(wire.summarizer.calls) == 3
    sent = [m["content"] for m in wire.run.calls[-1][1]["body"]["messages"]]
    assert any(SUMMARY_PREFIX in content for content in sent)
    assert prompts[0] not in sent and prompts[3] in sent
    # The whole history is still stored.
    (store,) = session_stores(tmp_path)
    with sdk.open_durable_sync_session(
        store, workspace=workspace, profile=profile(tmp_path, wire), tools={}
    ) as session:
        messages: list[Any] = [m.decode() for m in session.completed().messages]
    texts = [m.content.value for m in messages]
    assert [t for t in texts if t in prompts] == prompts


def test_the_setting_turns_it_off(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    wire: Both,
) -> None:
    configure(tmp_path, enabled=False)
    for turn in range(3):
        more = ["-c"] if turn else []
        prompt = text(f"u{turn}", LARGE)
        assert run(monkeypatch, workspace, "-p", *more, *BASE, prompt)[0] == 0
    assert wire.summarizer.calls == [] and len(wire.run.calls) == 3


def test_a_failed_summary_is_named_and_the_prompt_answered(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    wire: Both,
) -> None:
    configure(tmp_path)
    wire.summarizer.answers = [error(400, "private-provider-text")]
    notices = []
    for turn in range(AUTOMATIC_FAILURES + 2):
        more = ["-c"] if turn else []
        prompt = text(f"u{turn}", LARGE)
        code, streams = run(monkeypatch, workspace, "-p", *more, *BASE, prompt)
        assert (code, streams.stdout) == (0, "done\n"), streams.stderr
        assert "private-provider-text" not in streams.stderr
        notices.append(streams.stderr)
    expected = [f"pipy: {compaction_notice(n)}\n" for n in (1, 2, 3)]
    # Nothing to cut in the first prompt; told once per failure.
    assert notices == ["", *expected, ""]
    assert len(wire.summarizer.calls) == AUTOMATIC_FAILURES


def test_a_failure_is_named_though_a_later_attempt_succeeds(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One submission holds both: a tool round between them, whose answer
    reports a full context again."""
    monkeypatch.setenv(ENV, "1")
    configure(tmp_path)
    database(tmp_path)
    answers = Summarizer(error(400, "bad request"), {"content": "SUMMARY"})

    class Full(Script):  # type: ignore[misc]
        def post_json(self, url: str, **kwargs: Any) -> Any:
            response = super().post_json(url, **kwargs)
            response.body["usage"] = {
                "prompt_tokens": 1000,
                "completion_tokens": 10,
                "total_tokens": 1010,
            }
            return response

    wire = Both(Full((), [("keyed", GOOD)]), answers)
    notices: list[str] = []
    settings = SettingsManager.for_workspace(workspace, project_trusted=False)
    with sdk.create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, wire),
        tools=registry(tmp_path),
        settings=settings,
        diagnostic_sink=notices.append,
    ) as session:
        session.submit(text("u0", LARGE))
        assert notices == []
        session.submit(text("u1", LARGE))
    assert len(answers.calls) == 2
    assert notices == [f"pipy: {compaction_notice(1)}\n"]


def test_the_sdk_and_its_session_changes_carry_the_policy(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    wire: Both,
) -> None:
    configure(tmp_path)
    assert run(monkeypatch, workspace, "-p", *BASE, text("u0", LARGE))[0] == 0
    (store,) = session_stores(tmp_path)
    settings = SettingsManager.for_workspace(workspace, project_trusted=False)

    def auto(session: Any) -> bool:
        product = session._sync._product
        return bool(session._sync._call(product.configuration).auto_compaction)

    with sdk.open_product_session(
        workspace=workspace,
        session_path=store,
        provider=profile(tmp_path, wire),
        tools={},
        settings=settings,
    ) as session:
        assert auto(session)
        assert session.new_session().status == "completed"
        assert auto(session)
        # The setting is read at each use.
        configure(tmp_path, enabled=False)
        settings.reload()
        assert not auto(session)


def test_rpc_follows_the_setting_and_names_a_failure(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    wire: Both,
) -> None:
    configure(tmp_path)
    wire.summarizer.answers = [error(400, "private-provider-text")]
    rpc = Ordinary(tmp_path, "--mode", "rpc", *BASE)
    try:
        state = command(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["autoCompactionEnabled"] is True
        for turn in range(2):
            message = {"type": "prompt", "message": text(f"u{turn}", LARGE)}
            assert command(rpc, {"id": f"p{turn}", **message})["success"]
            rpc.until(ends(1))
        assert compaction_notice(1) in rpc.errors.read_text()
        assert "private-provider-text" not in rpc.errors.read_text()
        # The session's own switch wins over the setting.
        off = {"id": "o", "type": "set_auto_compaction", "enabled": False}
        assert command(rpc, off)["success"]
        message = {"type": "prompt", "message": text("u2", LARGE)}
        assert command(rpc, {"id": "p2", **message})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert len(wire.summarizer.calls) == 1 and len(wire.run.calls) == 3


def test_the_terminal_follows_the_setting_and_names_a_failure(
    tmp_path: Path,
    workspace: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    wire: Both,
) -> None:
    configure(tmp_path)
    wire.summarizer.answers = [error(400, "bad request"), {"content": "SUMMARY"}]
    notices: list[str] = []

    def drive(binding: Any, **_kwargs: Any) -> int:
        async def session() -> None:
            product, _ = await binding.open(notices.append)
            try:
                for turn in range(3):
                    assert await ask(product, f"u{turn}") == "completed"
                assert await live(product) == {}
            finally:
                await product.close()

        asyncio.run(session())
        return 0

    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(durable_tui, "run_terminal", drive)
    assert cli.main([*BASE, "--cwd", str(workspace)]) == 0
    assert notices == [compaction_notice(1)]
    assert len(wire.summarizer.calls) == 2
