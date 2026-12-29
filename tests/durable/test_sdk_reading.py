"""What a program reads of a conversation: ``docs/sdk.md``, Reading a conversation."""

from __future__ import annotations

import ast
import asyncio
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import pytest

from pipy_harness import sdk
from pipy_harness.native.durable.inspection_values import OUTCOMES, REASONS
from pipy_harness.native.durable.live_tools import SlotStatus

TEXT = (
    (Path(__file__).resolve().parents[2] / "docs" / "sdk.md")
    .read_text(encoding="utf-8")
    .split("\n## Reading a conversation\n")[1]
    .split("\n## ")[0]
)
CALLS: Any = object()


def guide() -> dict[str, Any]:
    """The functions of the guide's example."""
    found = re.search(
        r"<!-- tests/durable/test_sdk_reading\.py.*?-->\n```python\n(.*?)```",
        TEXT,
        re.S,
    )
    assert found is not None
    imports = [
        node
        for node in ast.walk(ast.parse(found.group(1)))
        if isinstance(node, ast.Import | ast.ImportFrom)
    ]
    assert [getattr(node, "module", None) for node in imports] == ["pipy_harness.sdk"]
    names: dict[str, Any] = {}
    exec(compile(found.group(1), "docs/sdk.md", "exec"), names)
    return names


class Tool:
    definition = sdk.ToolDefinition(
        "work",
        "Works.",
        {
            "type": "object",
            "properties": {"job": {"type": "string"}},
            "required": ["job"],
            "additionalProperties": False,
        },
    )

    def __init__(self, work: Callable[[str, Any], Any]) -> None:
        self.work = work

    def invoke(self, request: Any, context: Any) -> sdk.ToolExecutionResult:
        return sdk.ToolExecutionResult(
            request.tool_request_id,
            "ok",
            provider_correlation_id=request.provider_correlation_id,
            details=self.work(request.arguments["job"], context),
        )


class Model:
    """Gives the next answer: a text, an error, an exception or the tool calls."""

    name, model_id, supports_tool_calls = "own", "m", True

    def __init__(self, answers: list[Any], jobs: tuple[str, ...] = ("one",)) -> None:
        self.answers, self.jobs = answers, jobs
        self.requests: list[list[type]] = []

    def complete(self, request: Any, **_sinks: Any) -> sdk.ProviderResult:
        self.requests.append([type(message) for message in request.messages])
        answer, now = self.answers.pop(0), datetime.now(UTC)
        if isinstance(answer, Exception):
            raise answer
        error = answer[1] if isinstance(answer, tuple) else None
        calls = tuple(
            sdk.ProviderToolCall(f"call-{job}", "work", f'{{"job": "{job}"}}')
            for job in (self.jobs if answer is CALLS else ())
        )
        return sdk.ProviderResult(
            sdk.HarnessStatus.FAILED if error else sdk.HarnessStatus.SUCCEEDED,
            self.name,
            self.model_id,
            now,
            now,
            final_text=answer if isinstance(answer, str) else None,
            tool_calls=calls,
            error_type="Own" if error else None,
            error_message=error,
            metadata={"retryable": True} if error == "overloaded" else None,
        )


def options(folder: Path, model: Model, work: Callable[[str, Any], Any]) -> Any:
    return {
        "workspace": folder,
        "profile": sdk.custom_provider_profile(
            "own", "m", lambda: model, retry=sdk.GenerationRetry(True, 1, 0)
        ),
        "tools": {"work": sdk.ToolRegistration(Tool(work), "test.work", "1")},
    }


def run(
    folder: Path,
    model: Model,
    work: Callable[[str, Any], Any] = lambda job, context: sdk.NO_TOOL_DETAILS,
) -> Any:
    path = folder / "store.sqlite"
    with sdk.create_durable_sync_session(
        path, **options(folder, model, work)
    ) as session:
        session.submit("hi")
        return session.resume()


def test_the_history_tells_the_three_messages_apart(tmp_path: Path) -> None:
    model = Model([("failed", "overloaded"), CALLS, "done"])
    result = run(tmp_path, model, lambda job, context: {"job": job})
    # The failed attempt stays, though the run completed.
    assert guide()["history"](result.completed) == [
        ("user", "hi"),
        ("error", "overloaded"),
        ("tool", "ok", {"job": "one"}),
        ("model", "done"),
    ]
    assert guide()["problem"](result) is None
    assert (result.inspection.outcome, result.inspection.reason) == ("completed", None)
    # The program's own model gets the same classes, without the failed answer.
    assert model.requests[-1] == [
        sdk.AgentUserMessage,
        sdk.AgentAssistantMessage,
        sdk.AgentToolResultMessage,
    ]
    last = result.completed.messages[-1]
    assert last.decode() == last.decode() and last.decode() is not last.decode()
    assert last.decode().error_message is None
    assert [entry.intermediate for entry in result.completed.messages] == [
        False,
        True,
        False,
        False,
        False,
    ]


def test_resume_without_new_input(tmp_path: Path) -> None:
    given = options(tmp_path, Model(["done"]), lambda job, context: None)
    with sdk.create_durable_sync_session(tmp_path / "store.sqlite", **given) as session:
        with pytest.raises(sdk.DurableProductError) as refused:
            session.resume()
        assert refused.value.code == "no_input"
        session.submit("hi")
        first = session.resume()
        assert session.resume().task_id == first.task_id


@pytest.mark.parametrize("abort", [True, False])
def test_an_answer_that_was_cut_off_is_an_attempt(tmp_path: Path, abort: bool) -> None:
    async def exercise() -> Any:
        class Streaming(Model):
            def complete(
                self, request: Any, *, stream_sink: Any = None, **sinks: Any
            ) -> sdk.ProviderResult:
                if self.answers[0] != "half":
                    return super().complete(request, **sinks)
                stream_sink("half")
                assert sinks["cancel_token"].event.wait(60)
                return super().complete(request, **sinks)

        given = options(
            tmp_path, Streaming(["half", "done"]), lambda job, context: None
        )
        path = tmp_path / "store.sqlite"
        async with await sdk.create_durable_product_session(path, **given) as session:
            await session.submit("hi")
            running = asyncio.create_task(session.resume())
            async with asyncio.timeout(60):
                while await session.streamed() != (("text", "half"),):
                    await asyncio.sleep(0.01)
            if abort:
                await session.abort()
                return await running
            await session.close()
            with pytest.raises(sdk.DurableProductError):
                await running
        async with await sdk.open_durable_product_session(path, **given) as session:
            return await session.resume()

    result = asyncio.run(exercise())
    history = guide()["history"](result.completed)
    assert history[:2] == [("user", "hi"), ("attempt", "half")]
    assert history[2:] == ([] if abort else [("model", "done")])
    assert result.completed.messages[1].decode().error_message is None


@pytest.mark.parametrize(
    ("reported", "returned", "stored"),
    [
        ([], sdk.NO_TOOL_DETAILS, sdk.NO_TOOL_DETAILS),
        ([1, {"a": [None, 0.5]}], sdk.NO_TOOL_DETAILS, {"a": [None, 0.5]}),
        ([1], None, None),
        ([1, sdk.NO_TOOL_DETAILS], sdk.NO_TOOL_DETAILS, sdk.NO_TOOL_DETAILS),
    ],
)
def test_a_result_has_the_returned_or_the_last_reported_details(
    tmp_path: Path, reported: list[Any], returned: Any, stored: Any
) -> None:
    def work(job: str, context: Any) -> Any:
        for value in reported:
            context.report_details(value)
        return returned

    result = run(tmp_path, Model([CALLS, "done"]), work)
    message: Any = result.completed.messages[2].decode()
    assert message.details == stored and type(message.details) is type(stored)


@pytest.mark.parametrize(
    "value", [(1,), {1: 2}, 2**53 + 1, "x" * 600_000, [0] * 33_000]
)
def test_refused_details_fail_the_call_that_catches_the_error(
    tmp_path: Path, value: object
) -> None:
    def work(job: str, context: Any) -> Any:
        with pytest.raises(ValueError):
            context.report_details(value)
        return sdk.NO_TOOL_DETAILS

    result = run(tmp_path, Model([CALLS, "done"]), work)
    message: Any = result.completed.messages[2].decode()
    assert message.is_error and message.content.value.startswith("<harness>")


async def _until(watch: Any, seen: asyncio.Event, true: Callable[[Any], bool]) -> Any:
    async with asyncio.timeout(60):
        while not true(watch.snapshot):
            seen.clear()
            await seen.wait()
    return watch.snapshot


def test_the_open_round_shows_the_progress_of_its_calls(tmp_path: Path) -> None:
    release = threading.Event()

    def work(job: str, context: Any) -> Any:
        if job == "slow":
            context.report_details({"step": 1})
            assert release.wait(60)
        return sdk.NO_TOOL_DETAILS

    async def exercise() -> None:
        model = Model([CALLS, "done"], ("slow", "quick"))
        async with await sdk.create_durable_product_session(
            tmp_path / "store.sqlite", **options(tmp_path, model, work)
        ) as session:
            watch = await session.observe_completed()
            seen = asyncio.Event()

            async def listener(_snapshot: Any) -> None:
                seen.set()

            watch.start(listener)
            assert watch.snapshot.tools == ()
            await session.submit("hi")
            running = asyncio.create_task(session.resume())
            try:
                snapshot = await _until(
                    watch,
                    seen,
                    lambda s: guide()["running"](s) and s.tools[1].status == "done",
                )
                slow, quick = snapshot.tools
                assert guide()["running"](snapshot) == {"call-slow": {"step": 1}}
                assert (slow.call_id, slow.name) == ("call-slow", "work")
                assert (slow.status, slow.entry_id) == ("running", None)
                # The later call's result waits for the earlier one's.
                assert quick.progress is None and quick.entry_id is not None
                shown = [entry.entry_id for entry in snapshot.messages]
                assert quick.entry_id not in shown
            finally:
                release.set()
            result = await running
            entries = [entry.entry_id for entry in result.completed.messages]
            assert entries[3] == quick.entry_id and result.completed.tools == ()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("answer", "outcome", "problem", "last"),
    [
        (("failed", "broken"), "failed", "broken", sdk.AgentAssistantMessage),
        (RuntimeError("private"), "faulted", "faulted", sdk.AgentUserMessage),
    ],
)
def test_a_run_that_did_not_complete_tells_why(
    tmp_path: Path, answer: Any, outcome: str, problem: str, last: type
) -> None:
    result = run(tmp_path, Model([answer]))
    assert (result.status, result.inspection.outcome) == ("terminal", outcome)
    assert result.inspection.reason is None
    assert guide()["problem"](result) == problem
    assert type(result.completed.messages[-1].decode()) is last


def test_the_submission_has_the_exact_cause(tmp_path: Path) -> None:
    given = options(tmp_path, Model([("failed", "broken")]), lambda job, context: None)
    with sdk.create_durable_sync_session(tmp_path / "store.sqlite", **given) as session:
        submission = session.submit("hi").submission_id
        session.resume()
        row = session.submission_status(submission).to_tree()
    assert (row["status"], row["reason"]) == ("unanswered", "model_error")
    assert row["detail"] == "broken"


def test_an_aborted_run_keeps_the_details_and_refuses_later_ones(
    tmp_path: Path,
) -> None:
    refused: list[Exception] = []

    async def exercise() -> Any:
        loop, started = asyncio.get_running_loop(), asyncio.Event()

        def work(job: str, context: Any) -> Any:
            context.report_details("so far")
            loop.call_soon_threadsafe(started.set)
            assert context.cancel_event.wait(60)
            try:
                context.report_details("late")
            except RuntimeError as error:
                refused.append(error)
            return sdk.NO_TOOL_DETAILS

        async with await sdk.create_durable_product_session(
            tmp_path / "store.sqlite", **options(tmp_path, Model([CALLS]), work)
        ) as session:
            await session.submit("hi")
            running = asyncio.create_task(session.resume())
            await asyncio.wait_for(started.wait(), 60)
            await session.abort()
            return await running

    result = asyncio.run(exercise())
    assert (result.inspection.outcome, result.inspection.reason) == ("aborted", None)
    assert guide()["problem"](result) == "aborted"
    assert guide()["history"](result.completed)[-1][0] == "tool"
    assert result.completed.messages[-1].decode().details == "so far"
    assert len(refused) == 1


def test_the_guide_names_every_value() -> None:
    runs = TEXT.split("**Runs that did not complete.**")[1]
    table, reasons = runs.split("`inspection.reason` does not explain a failure.")
    assert set(re.findall(r'^\| `"(\w+)"` \|', table, re.M)) == OUTCOMES
    named = set(re.findall(r'`"(\w+)"`', reasons.split("A `resume()` that")[0]))
    assert named == REASONS
    status = next(line for line in TEXT.splitlines() if line.startswith("| `status`"))
    assert set(re.findall(r'"(\w+)"', status)) == set(get_args(SlotStatus))
