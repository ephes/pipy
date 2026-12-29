"""B31: a tool sleeps until an answer or a time comes (Pi 1.6).

Pi 1.12.0 (145f6b3a) ``harness-tool-parks.test.ts``: ``execute`` returns a
park, the call holds nothing meanwhile, and each wake runs the tool again with
its arguments, the reason and what it parked with.
"""

import asyncio
import threading
from dataclasses import replace
from typing import Any, cast

import pytest
from generation_support import definition, seed
from report_routes import SINKS, report_routes_reset, route  # noqa: F401 - autouse
from test_product_session import profile
from test_tool_boundaries import isolated
from test_tool_gates import APPROVAL, DAY, YES, Chat, waited
from test_tool_hooks import harness, tool_hooks
from test_tool_nested import PLANS, nested_definitions, refused, tool_results
from tool_support import CountedWire, database

from pipy_harness.durable_product_api import (
    create_durable_product_session,
    open_durable_product_session,
)
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable import tool_execution
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskRuntime
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_parks import ToolPark, whole_span
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

GO = APPROVAL.key("go")
OTHER_SCHEMA = {"type": "object", "properties": {"y": {"type": "integer"}}}


class Sleeper:
    """A tool whose body is ``run(context)``: a park or the result's text."""

    def __init__(self, run, name="keyed", schema=None):
        self.run, self.runs, self.cancels = run, [], []
        self.definition = ToolDefinition(
            name,
            name,
            schema or {"type": "object", "properties": {"x": {"type": "integer"}}},
        )

    def invoke(self, request, context):
        api = context.api
        self.runs.append((dict(request.arguments), api.wake, api.checkpoint))
        found = self.run(context)
        if not isinstance(found, str):
            return found
        return ToolExecutionResult(
            request.tool_request_id,
            found,
            provider_correlation_id=request.provider_correlation_id,
        )

    def cancel(self, arguments, context):
        self.cancels.append((dict(arguments), context.api.wake, context.api.checkpoint))


def definitions(
    root,
    port,
    *extensions,
    replay="unsafe",
    revision="1",
    offered=None,
    implementation="test.job",
):
    database(root)
    declared = DurableTool((offered or port).definition)
    registry = Registry()
    registry.install(Extension("coding", tools=(declared,)))
    for extension in extensions:
        registry.install(extension)
    source = AgentSource(registry)
    tool = define_tool_task(
        {
            port.definition.name: ToolRegistration(
                port, implementation, revision, replay
            )
        },
        workspace_root=root,
    )
    generation = definition(root, CountedWire(root, ("keyed",)), agent=source)
    snapshot = snapshot_provider_request(
        replace(
            seed(root).request,
            system_prompt="",
            available_tools=((offered or port).definition,),
        )
    )
    return generation, tool, snapshot


def waiting(context):
    """Waits for the answer once, then returns what it woke with."""
    api = context.api
    if api.wake is None:
        context.report_details({"job": 7})
        return ToolPark(signals=[GO], until=api.now() + DAY, checkpoint={"job": 7})
    state = api.read_signal(APPROVAL, "go")
    return f"{api.wake['reason']} {state.kind} {api.checkpoint}"


@pytest.fixture(name="chat", params=["memory", "sqlite"])
def chat_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    chat = Chat(
        tmp_path,
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create"),
    )
    yield chat
    chat.session.close(timeout=10)


@pytest.fixture(name="stored")
def stored_fixture(tmp_path, monkeypatch):
    """A SQLite chat, and ``reopen`` with other definitions."""
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    chat = Chat(tmp_path, open_sqlite_storage(path, mode="create"))

    def reopen(found):
        chat.session.close(timeout=10)
        chat.session = Session(open_sqlite_storage(path, mode="open"), on_report=route)
        return chat.start(definitions=found)

    chat.reopen = reopen
    yield chat
    chat.session.close(timeout=10)


def parked(chat, port, *extensions, **options):
    return chat.start(definitions=definitions(chat.root, port, *extensions, **options))


def test_a_tool_sleeps_and_runs_again_with_the_answer(chat):
    seen = []
    hooks = tool_hooks(
        "count",
        beforeTool=lambda call, *_: seen.append(("before", call.id)),
        afterTool=lambda call, *_: seen.append(("after", call.id)),
    )
    port = Sleeper(waiting)
    row = parked(chat, port, hooks).gated()
    assert row["state"]["checkpoint"]["phase"] == "parked"
    assert row["state"]["signals"] == [GO]
    assert len(port.runs) == 1
    assert chat.signal(row["id"], YES) == "delivered"
    assert chat.done() == "completed"
    assert chat.text() == "signal value {'job': 7}"
    ((first, *_), (second, wake, saved)) = port.runs
    assert first == second and saved == {"job": 7}
    assert wake["reason"] == "signal"
    # The hooks see one call, whatever it took.
    assert [kind for kind, _ in seen] == ["before", "after"]
    assert port.cancels == []


def test_the_deadline_wakes_the_tool_and_the_whole_time_counts(chat, monkeypatch):
    spans = []

    def spanning(*args):
        spans.append(whole_span(*args).execution_seconds)
        return whole_span(*args)

    monkeypatch.setattr(tool_execution, "whole_span", spanning)
    port = Sleeper(waiting)
    row = parked(chat, port).gated()
    chat.offset = DAY
    chat.scheduler.resume()
    assert chat.done() == "completed"
    assert chat.text() == "expired expired {'job': 7}"
    assert chat.signal(row["id"], YES) == "closed"
    assert spans[-1] >= DAY / 1000


def test_a_call_that_a_crash_cut_off_counts_from_its_first_run(stored, monkeypatch):
    """Never slept, replay-safe: the second run's result took the whole time
    (B21); a first run keeps what the executor measured."""
    spans = []

    def spanning(outcome, started, now):
        found = whole_span(outcome, started, now)
        spans.append((started, found.execution_seconds))
        return found

    monkeypatch.setattr(tool_execution, "whole_span", spanning)
    entered, release = threading.Event(), threading.Event()

    def stuck(_context):
        entered.set()
        release.wait(10)
        raise RuntimeError("cut off")

    chat = stored.start(
        definitions=definitions(stored.root, Sleeper(stuck), replay="safe")
    )
    assert entered.wait(10)
    closing = threading.Thread(target=lambda: chat.session.close(timeout=10))
    closing.start()
    waited(lambda: chat.session._owner._line_sealed)
    release.set()
    closing.join()
    spans.clear()
    stored.offset = DAY
    stored.reopen(
        definitions(stored.root, Sleeper(lambda _context: "again"), replay="safe")
    )
    assert stored.done() == "completed" and stored.text() == "again"
    ((started, seconds),) = spans
    assert started is not None and seconds >= DAY / 1000


def test_a_tool_may_sleep_many_times_and_keeps_its_details(chat):
    def polling(context):
        api = context.api
        turn = 0 if api.checkpoint is None else api.checkpoint
        if turn == 0:
            context.report_details({"job": 7})
        if turn < 3:
            return ToolPark(until=api.now(), checkpoint=turn + 1)
        return f"ready after {turn}"

    port = Sleeper(polling)
    parked(chat, port)
    assert chat.done() == "completed"
    assert chat.text() == "ready after 3"
    assert [saved for *_, saved in port.runs] == [None, 1, 2, 3]


@pytest.mark.parametrize(
    ("park", "why"),
    [
        (ToolPark(), "until"),
        (ToolPark(until=float("nan")), "deadline"),
        (ToolPark(until=1, checkpoint=object()), ""),
        (ToolPark(signals=cast(Any, "go")), "list of signal keys"),
        (ToolPark(signals=[{"signal": "x"}]), ""),
    ],
)
def test_a_park_that_cannot_wake_or_is_malformed_ends_the_call(chat, park, why):
    port = Sleeper(lambda _context: park)
    parked(chat, port)
    assert chat.done() == "completed"
    assert len(port.runs) == 1
    text = chat.text()
    assert "error (invalid_park)" in text and why in text


def test_a_used_key_cannot_hold_the_tool_again(chat):
    port = Sleeper(lambda _context: ToolPark(signals=[GO]))
    row = parked(chat, port).gated()
    chat.signal(row["id"], YES)
    assert chat.done() == "completed"
    assert len(port.runs) == 2 and "invalid_park" in chat.text()


def test_a_parked_call_survives_a_restart(stored):
    port = Sleeper(waiting)
    row = parked(stored, port).gated()
    # A new revision of the tool may take over; it reads the old checkpoint.
    later = Sleeper(waiting)
    stored.reopen(definitions(stored.root, later, revision="2")).gated()
    assert later.runs == []
    stored.signal(row["id"], YES)
    assert stored.done() == "completed"
    assert stored.text() == "signal value {'job': 7}"
    assert len(port.runs) == len(later.runs) == 1


@pytest.mark.parametrize("change", ["gone", "declaration"])
def test_a_tool_that_is_gone_or_changed_ends_its_parked_call(stored, change):
    port = Sleeper(waiting)
    row = parked(stored, port).gated()
    if change == "gone":
        other = Sleeper(waiting, name="other")
    else:
        other = Sleeper(waiting, schema=OTHER_SCHEMA)
    stored.reopen(definitions(stored.root, other)).gated()
    stored.signal(row["id"], YES)
    assert stored.done() == "completed"
    assert other.runs == []
    assert stored.text() == harness("tool_unavailable", "Tool keyed is not available")


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_a_woken_run_cut_off_runs_again_only_when_it_is_safe(stored, replay):
    entered, release = threading.Event(), threading.Event()

    def stuck(context):
        if context.api.wake is None:
            return waiting(context)
        entered.set()
        release.wait(10)
        raise RuntimeError("cut off")

    port = Sleeper(stuck)
    row = parked(stored, port, replay=replay).gated()
    stored.signal(row["id"], YES)
    assert entered.wait(10)
    closing = threading.Thread(target=lambda: stored.session.close(timeout=10))
    closing.start()
    waited(lambda: stored.session._owner._line_sealed)
    release.set()
    closing.join()
    later = Sleeper(waiting)
    stored.reopen(definitions(stored.root, later, replay=replay))
    assert stored.done() == "completed"
    if replay == "safe":
        assert stored.text() == "signal value {'job': 7}"
        assert later.cancels == []
    else:
        assert "interrupted" in stored.text() and later.runs == []
        assert [saved for *_, saved in later.cancels] == [{"job": 7}]


def test_an_abort_lets_the_tool_clean_up(chat):
    port = Sleeper(waiting)
    row = parked(chat, port).gated()
    asyncio.run(chat.scheduler.aabort_conversation(chat.conversation))
    assert chat.done() == "aborted"
    ((arguments, wake, saved),) = port.cancels
    assert arguments == port.runs[0][0]
    assert wake is None and saved == {"job": 7}
    assert chat.signal(row["id"], YES) == "closed"


@pytest.mark.parametrize("change", ["revision", "declaration", "implementation"])
def test_an_abort_cleans_up_only_with_the_tool_that_parked(stored, change):
    """Another tool of the same name never gets the call's checkpoint."""
    parked(stored, Sleeper(waiting)).gated()
    later = Sleeper(waiting, schema=OTHER_SCHEMA if change == "declaration" else None)
    options = {
        "revision": {"revision": "2", "replay": "safe"},
        "declaration": {},
        "implementation": {"implementation": "test.other"},
    }[change]
    reports = []
    SINKS.append(lambda report: reports.append(str(report.error)))
    stored.reopen(definitions(stored.root, later, **options)).gated()
    asyncio.run(stored.scheduler.aabort_conversation(stored.conversation))
    assert stored.done() == "aborted"
    assert later.runs == []
    told = [each for each in reports if "was not cancelled" in each]
    if change == "revision":
        assert [saved for *_, saved in later.cancels] == [{"job": 7}]
        assert told == []
    else:
        assert later.cancels == [] and len(told) == 1


async def abort_then(chat, act):
    """Abort the conversation and ``act`` once the call is marked."""
    aborting = asyncio.create_task(
        chat.scheduler.aabort_conversation(chat.conversation)
    )

    def marked():
        call = next(r for r in chat.rows() if r["kind"] == "pi.tool")
        return call["abortRequested"]

    await asyncio.to_thread(waited, marked)
    act()
    await aborting


def test_an_abort_while_the_tool_parks_lets_it_clean_up(chat):
    entered, release = threading.Event(), threading.Event()

    def late(context):
        entered.set()
        assert release.wait(10)
        return ToolPark(until=context.api.now() + DAY, checkpoint={"job": 8})

    port = Sleeper(late)
    parked(chat, port)
    assert entered.wait(10)
    asyncio.run(abort_then(chat, release.set))
    assert chat.done() == "aborted"
    assert [saved for *_, saved in port.cancels] == [{"job": 8}]


def test_an_abort_before_the_parks_commit_lets_the_tool_clean_up(chat, monkeypatch):
    """The tool returned its park; the abort arrives before it is stored."""
    entered, release = threading.Event(), threading.Event()
    commit = tool_execution.park_call

    async def late(*args):
        entered.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return await commit(*args)

    monkeypatch.setattr(tool_execution, "park_call", late)
    port = Sleeper(waiting)
    parked(chat, port)
    assert entered.wait(10)
    asyncio.run(abort_then(chat, release.set))
    assert chat.done() == "aborted"
    assert [saved for *_, saved in port.cancels] == [{"job": 7}]


def test_an_aborted_park_that_is_not_json_still_ends_the_call(chat):
    entered, release = threading.Event(), threading.Event()

    def late(context):
        entered.set()
        assert release.wait(10)
        return ToolPark(until=context.api.now() + DAY, checkpoint={1, 2})

    port = Sleeper(late)
    parked(chat, port)
    assert entered.wait(10)
    asyncio.run(abort_then(chat, release.set))
    assert chat.done() == "aborted"
    assert port.cancels == []


@pytest.mark.parametrize("ends", ["salvage", "end"])
def test_a_woken_call_at_the_restart_limit_cleans_up_once(chat, monkeypatch, ends):
    """``end`` is a call cut off again after the limit: no code of the tool."""

    def ending(_self, record):
        parked = record["state"]["checkpoint"]["phase"] == "parked"
        return ends if parked else None

    port = Sleeper(waiting)
    row = parked(chat, port).gated()
    monkeypatch.setattr(TaskRuntime, "restart_ending", ending)
    chat.signal(row["id"], YES)
    assert chat.done() == "completed"
    assert len(port.runs) == 1
    expected = [{"job": 7}] if ends == "salvage" else []
    assert [saved for *_, saved in port.cancels] == expected


def test_a_product_reopens_a_woken_run_of_a_newer_revision(tmp_path, monkeypatch):
    """Parked under revision 1, woken and cut off under revision 2: the next
    open takes the run over, as the revision the call woke with."""
    isolated(monkeypatch, tmp_path)
    database(tmp_path)
    wire = CountedWire(tmp_path, ("keyed",))
    release = threading.Event()

    def options(port, revision):
        return {
            "workspace": tmp_path,
            "profile": profile(tmp_path, wire),
            "tools": {"keyed": ToolRegistration(port, "test.job", revision, "safe")},
        }

    def first(context):
        return ToolPark(until=context.api.now() + 1000, checkpoint={"job": 7})

    def stuck(_context):
        assert release.wait(10)
        raise RuntimeError("cut off")

    async def cut(opening, port, *, submit=False):
        product = await opening
        if submit:
            await product.submit("input")
        running = asyncio.create_task(product.resume())
        await asyncio.to_thread(waited, lambda: port.runs or running.done())
        assert port.runs, running.exception() or running.result().inspection
        await asyncio.sleep(0.2)
        closing = asyncio.create_task(product.close())
        await asyncio.sleep(0.2)
        release.set()
        await closing
        await asyncio.gather(running, return_exceptions=True)

    async def scenario():
        path = tmp_path / "product.sqlite"
        port = Sleeper(first)
        opening = create_durable_product_session(path, **options(port, "1"))
        await cut(opening, port, submit=True)
        release.clear()
        port = Sleeper(stuck)
        await cut(open_durable_product_session(path, **options(port, "2")), port)
        assert port.runs[0][1]["reason"] == "time"
        port = Sleeper(lambda context: f"{context.api.checkpoint}")
        async with await open_durable_product_session(
            path, **options(port, "2")
        ) as product:
            result = await product.resume()
            assert result.inspection.outcome == "completed"
        assert [saved for *_, saved in port.runs] == [{"job": 7}]

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_a_cancel_that_raises_is_reported_and_the_call_still_ends(chat):
    port = Sleeper(waiting)

    def broken(_arguments, _context):
        raise RuntimeError("no such job")

    port.cancel = broken
    reports = []
    chat.session.close(timeout=10)
    chat.session = Session(
        MemoryStorage(), on_report=lambda error, *_: reports.append(str(error))
    )
    parked(chat, port).gated()
    asyncio.run(chat.scheduler.aabort_conversation(chat.conversation))
    assert chat.done() == "aborted"
    assert any("no such job" in each for each in reports)


def test_a_nested_call_sleeps_while_its_caller_waits(chat, monkeypatch):
    port = Sleeper(waiting, name="sleeper")
    monkeypatch.setitem(PLANS, "sleep", lambda n: [n.execute("sleeper", {"x": 2})])
    found = nested_definitions(chat.root, "sleep", extra=((port, "unsafe"),))
    row = chat.start(definitions=found).gated(nested=True)
    chat.signal(row["id"], YES)
    assert chat.done() == "completed"
    (result,) = tool_results(chat.session, chat.conversation)
    assert "signal value {'job': 7}" in result.content.value


def test_nested_calls_need_keys_after_a_wake(chat):
    asked = []

    def calls(context):
        if context.api.wake is None:
            return ToolPark(until=context.api.now())
        asked.append(refused(lambda: context.nested_tools.execute("keyed", {"x": 1})))
        return "done"

    parked(chat, Sleeper(calls))
    assert chat.done() == "completed"
    assert "needs explicit keys after a wake" in asked[0]


def test_an_abort_cleans_up_a_nested_call_that_sleeps(chat, monkeypatch):
    port = Sleeper(waiting, name="sleeper")
    monkeypatch.setitem(PLANS, "sleep", lambda n: [n.execute("sleeper", {"x": 2})])
    found = nested_definitions(chat.root, "sleep", extra=((port, "unsafe"),))
    chat.start(definitions=found).gated(nested=True)
    asyncio.run(chat.scheduler.aabort_conversation(chat.conversation))
    assert chat.done() == "aborted"
    assert [saved for *_, saved in port.cancels] == [{"job": 7}]
