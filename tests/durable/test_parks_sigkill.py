"""Process death (SIGKILL) while a tool sleeps, a gate waits, or a run ends.

The other tests of tool parks (B31), released work, gates (B32), signals (B30),
code mode parks (B37) and ``onRunEnd`` (B34) end the first process with an
orderly close, which still settles what runs. Here a child process works on the
SQLite store, reaches a stated point and kills itself there; this process opens
what it left. The child waits for the point itself, never for a time.
"""

import asyncio
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import test_released_work as released
from generation_support import Wire
from report_routes import report_routes_reset, route  # noqa: F401 - autouse
from test_codemode_park import BOTH, Rig
from test_durable_codemode_tool import needs_runtime, runs
from test_durable_tool_search import DONE
from test_product_after_run import until
from test_run_ends import agent_with, noting, product, watcher
from test_scheduler_pause import admit
from test_signals import ANSWER, WOKE, ask, opened, result, row, until_status, value
from test_tool_boundaries import isolated
from test_tool_gates import APPROVAL, YES, Chat, approvals, waited
from test_tool_parks import Sleeper, definitions, waiting

from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_parks import ToolPark
from pipy_harness.sdk import (
    create_durable_product_session,
    open_durable_product_session,
)

HERE = Path(__file__).parent
CHILD = """
import sys
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
import test_parks_sigkill
getattr(test_parks_sigkill, sys.argv[3])(Path(sys.argv[4]), *sys.argv[5:])
raise AssertionError("the child was not killed")
"""


@pytest.fixture(autouse=True)
def isolation(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)


def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Nothing goes on until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")


def killed(root, cut, *arguments):
    """Run ``cut`` in a process of its own, to its death."""
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(HERE),
            str(HERE.parent),
            cut,
            str(root),
            *arguments,
        ],
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ},
        check=False,
    )
    assert done.returncode == -signal.SIGKILL, done.stderr


def note(root, line):
    """What happened in any process: an outside effect no store takes back."""
    with open(root / "notes", "a", encoding="utf-8") as out:
        out.write(f"{line}\n")


def notes(root):
    path = root / "notes"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def store(root, mode):
    return open_sqlite_storage(str(root / "session.sqlite"), mode=mode)


def generation(session):
    """The one run's task ID and conversation."""
    rows = session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 128)).items
    (found,) = [r for r in map(lambda r: r.to_tree(), rows) if is_run(r)]
    return found["id"], found["conversationId"]


def is_run(row):
    return row["kind"] == "pi.generation"


def next_chat(root):
    """A chat over the store the dead process left, not started yet."""
    chat = Chat(root, store(root, "open"))
    chat.task, chat.conversation = generation(chat.session)
    return chat


# -- a tool that sleeps ---------------------------------------------------------


def cut_asleep(root):
    chat = Chat(root, store(root, "create"))
    chat.start(definitions=definitions(root, Sleeper(waiting))).gated()
    die()


def test_a_sleeping_call_outlives_its_process(tmp_path):
    """Nothing ran when the process died: even an unsafe tool goes on."""
    killed(tmp_path, "cut_asleep")
    chat, port = next_chat(tmp_path), Sleeper(waiting)
    try:
        row = chat.start(definitions=definitions(tmp_path, port)).gated()
        assert port.runs == [] and "restarts" not in row
        assert chat.signal(row["id"], YES) == "delivered"
        assert chat.done() == "completed"
        assert chat.text() == "signal value {'job': 7}"
        assert len(port.runs) == 1 and port.cancels == []
    finally:
        chat.session.close(timeout=10)


def cut_woken(root, replay):
    def run(context):
        if context.api.wake is None:
            return waiting(context)
        note(root, "woken")
        die()

    chat = Chat(root, store(root, "create"))
    chat.start(definitions=definitions(root, Sleeper(run), replay=replay))
    chat.signal(chat.gated()["id"], YES)
    threading.Event().wait(60)


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_a_woken_run_that_died_runs_again_only_when_it_is_safe(tmp_path, replay):
    killed(tmp_path, "cut_woken", replay)
    assert notes(tmp_path) == ["woken"]
    chat, port = next_chat(tmp_path), Sleeper(waiting)
    try:
        chat.start(definitions=definitions(tmp_path, port, replay=replay))
        assert chat.done() == "completed"
        if replay == "safe":
            # It wakes again with its answer and what it slept with.
            assert chat.text() == "signal value {'job': 7}"
            ((_, wake, saved),) = port.runs
            assert wake["reason"] == "signal" and saved == {"job": 7}
            assert port.cancels == []
        else:
            assert "interrupted" in chat.text() and port.runs == []
            assert [saved for *_, saved in port.cancels] == [{"job": 7}]
    finally:
        chat.session.close(timeout=10)


# -- a tool that waits for its own calls ----------------------------------------


def both(context):
    """Starts a call that sleeps and one that works, and waits for both."""
    api = context.api
    calls = [
        api.start_tool(name, {"topic": ""}, key=name) for name in ("research", "slow")
    ]
    if api.wake is None:
        return ToolPark(on=[call.task_id for call in calls])
    return " + ".join(call.result().content for call in calls)


def family(root, caller, slow, replay):
    return released.definitions(
        root,
        (caller, "unsafe"),
        (released.research(), "safe"),
        (Sleeper(slow, name="slow", schema=released.TOPIC), replay),
    )


def cut_below_a_waiting_call(root, replay):
    def slow(_context):
        note(root, "slow")
        threading.Event().wait(60)

    chat = Chat(root, store(root, "create"))
    chat.start(definitions=family(root, Sleeper(both), slow, replay))
    waited(
        lambda: (
            notes(root)
            and released.caller(chat)["state"]["status"] == "waiting"
            and released.nested(chat, "research")["state"]["status"] == "sleeping"
        )
    )
    die()


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_a_waiting_call_keeps_the_calls_below_it(tmp_path, replay):
    """One of them slept, the other ran: the first sleeps on, the second runs
    again or ends as interrupted, and the caller, unsafe itself, wakes once."""
    killed(tmp_path, "cut_below_a_waiting_call", replay)
    chat, caller = next_chat(tmp_path), Sleeper(both)

    def slow(_context):
        note(tmp_path, "again")
        return "slow again"

    try:
        chat.start(definitions=family(tmp_path, caller, slow, replay))
        ended = waited(
            lambda: (
                (found := released.nested(chat, "slow"))["state"]["status"]
                == "terminal"
                and found
            )
        )
        released.quiet(chat, "research")
        assert caller.runs == []
        chat.signal(released.nested(chat, "research")["id"], {"allow": True})
        assert chat.done() == "completed"
        first, second = chat.text().split(" + ", 1)
        assert first == "allowed True" and len(caller.runs) == 1
        if replay == "safe":
            assert second == "slow again" and notes(tmp_path) == ["slow", "again"]
        else:
            assert "interrupted" in second and notes(tmp_path) == ["slow"]
            assert ended["state"]["outcome"]["status"] == "failed"
        assert [r["id"] for r in chat.rows() if is_live(r)] == []
    finally:
        chat.session.close(timeout=10)


def three_levels(root, caller, middle, slow):
    return released.definitions(
        root,
        (caller, "unsafe"),
        (Sleeper(middle, name="middle", schema=released.TOPIC), "unsafe"),
        (Sleeper(slow, name="slow", schema=released.TOPIC), "safe"),
    )


def waits_for_slow(context):
    call = context.api.start_tool("slow", {"topic": ""}, key="slow")
    return ToolPark(on=[call.task_id])


def cut_two_levels_up(root):
    def caller(context):
        context.api.start_tool("middle", {"topic": ""}, key="middle")
        threading.Event().wait(60)

    def slow(_context):
        note(root, "slow")
        threading.Event().wait(60)

    chat = Chat(root, store(root, "create"))
    chat.start(definitions=three_levels(root, Sleeper(caller), waits_for_slow, slow))
    waited(
        lambda: (
            notes(root)
            and released.nested(chat, "middle")["state"]["status"] == "waiting"
            and released.caller(chat)["state"]["status"] == "running"
        )
    )
    die()


def test_a_call_below_an_abandoned_one_never_runs_again(tmp_path):
    """The top caller was running and cannot rerun. The call below it waited
    and would keep its own, but is abandoned itself, and so is what it kept."""
    killed(tmp_path, "cut_two_levels_up")
    chat, caller = next_chat(tmp_path), Sleeper(waits_for_slow)

    def slow(_context):
        note(tmp_path, "again")
        return "slow again"

    try:
        chat.start(definitions=three_levels(tmp_path, caller, waits_for_slow, slow))
        assert chat.done() == "completed" and "interrupted" in chat.text()
        assert caller.runs == [] and notes(tmp_path) == ["slow"]
        for key in ("middle", "slow"):
            assert released.nested(chat, key)["state"]["outcome"]["status"] == "aborted"
        assert [r["id"] for r in chat.rows() if is_live(r)] == []
    finally:
        chat.session.close(timeout=10)


def is_live(row):
    return row["state"]["status"] != "terminal"


# -- a call held for an approval ------------------------------------------------


def cut_at_a_gate(root):
    chat = Chat(root, store(root, "create"))
    chat.start(approvals([])).gated()
    assert chat.ran() == 0
    die()


def test_a_held_call_asks_again_and_runs_once(tmp_path):
    killed(tmp_path, "cut_at_a_gate")
    chat, passes = next_chat(tmp_path), []
    try:
        row = chat.start(approvals(passes)).gated()
        assert chat.ran() == 0 and "restarts" not in row
        assert row["state"]["signals"] == [APPROVAL.key("go")]
        assert chat.signal(row["id"], YES) == "delivered"
        assert chat.done() == "completed" and chat.ran() == 1
        assert chat.text() == "actual fixture output"
        assert len(passes) == 2  # at the open, and with the answer
    finally:
        chat.session.close(timeout=10)


# -- an answer that was stored, but woke nobody yet -----------------------------


def cut_after_an_answer(root):
    session = Session(store(root, "create"))
    task = ask("a")
    id = admit(session, task)
    scheduler = opened(session, task)
    scheduler.resume()
    until_status(session, id, "sleeping")
    # A paused scheduler starts nothing, also not for the commit of an answer.
    asyncio.run(scheduler.apause())

    async def answer(tx):
        return await tx.signal(id, ANSWER, "a", {"text": "go"})

    assert asyncio.run(session.acommit(answer)) == "delivered"
    die()


def test_a_stored_answer_wakes_the_task_in_the_next_process(tmp_path):
    killed(tmp_path, "cut_after_an_answer")
    session = Session(store(tmp_path, "open"), on_report=route)
    try:
        rows = session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 128)).items
        (id,) = [r.id for r in rows]
        stored = row(session, id)
        assert stored["state"]["status"] == "sleeping"
        assert "pi.signal.test.answer/a" in stored["memos"]
        assert result(opened(session, ask("a")), id) == {
            "status": "completed",
            "result": {"wake": WOKE, "states": [value("go")]},
        }
    finally:
        session.close(timeout=10)


# -- a code mode script that waits for its calls --------------------------------


def next_rig(root):
    rig = Rig(root, store(root, "open"))
    _, rig.cid = generation(rig.session)
    rig.responses = [DONE]
    rig.host = rig.hosted()
    rig.host.open()
    return rig


def cut_script_parked(root):
    rig = Rig(root, store(root, "create"))
    rig.start("b = tools.echo({'v': 'p'})\n" + BOTH + "text(b)")
    rig.parked("c2", "c3")
    die()


def cut_script_parked_again(root):
    rig = next_rig(root)
    rig.parked("c2", "c3")
    rig.answer("c3")
    rig.parked("c2")
    die()


@needs_runtime
def test_a_parked_script_outlives_two_processes(tmp_path):
    """Each process replays the script; each of its calls runs once."""
    killed(tmp_path, "cut_script_parked")
    assert runs(tmp_path) == ['"p"']
    killed(tmp_path, "cut_script_parked_again")
    assert runs(tmp_path) == ['"p"', '"b"']
    rig = next_rig(tmp_path)
    try:
        assert "restarts" not in rig.parked("c2")
        rig.answer("c2")
        output = rig.output()
        assert "echo a|echo b\n" in output and output.endswith("echo p")
        assert runs(tmp_path) == ['"p"', '"b"', '"a"']
    finally:
        rig.session.close(timeout=10)


# -- the end of a run -----------------------------------------------------------


class Dying(Wire):
    def post_json(self, url, **kwargs):
        die()


def cut_before_the_end(root):
    run_once(root, Dying(), lambda end, *_: note(root, end["taskId"]))


def cut_in_the_hook(root):
    def dying(end, _api, _context):
        note(root, end["taskId"])
        die()

    run_once(root, Wire(), dying)


def run_once(root, wire, hook):
    async def scenario():
        async with await product(root, wire, agent_with(watcher("status", hook))) as p:
            await p.submit("first")
            await p.resume()
            await asyncio.sleep(60)

    asyncio.run(scenario())


@pytest.mark.parametrize("cut", ["cut_before_the_end", "cut_in_the_hook"])
def test_a_runs_end_is_told_by_the_process_that_stores_it(tmp_path, cut):
    """Before the end is stored, the next process ends the run and tells it.
    Once it is stored, nobody tells it again (Pi stores no such call)."""
    killed(tmp_path, cut)
    told, ends = notes(tmp_path), []

    async def scenario():
        async with await product(
            tmp_path, Wire(), agent_with(watcher("status", noting(ends))), again=True
        ) as p:
            if not told:
                resumed = await p.resume()
                assert resumed.inspection.outcome == "completed"
                await until(lambda: ends)
                assert [e["taskId"] for e in ends] == [resumed.task_id]
                assert ends[0]["kind"] == "answered"
            await p.submit("second")
            resumed = await p.resume()
            await until(lambda: len(ends) == (1 if told else 2))
            assert ends[-1]["taskId"] == resumed.task_id
            assert str(resumed.task_id) not in told

    asyncio.run(asyncio.wait_for(scenario(), 60))
    assert told == notes(tmp_path) and len(told) == (cut == "cut_in_the_hook")


# -- a tool of a product session that created a conversation --------------------


def with_conversation(root, port):
    from test_product_session import profile
    from tool_support import CountedWire, database

    database(root)
    return {
        "workspace": root,
        "profile": profile(root, CountedWire(root, ("keyed",))),
        "tools": {"keyed": ToolRegistration(port, "test.job", "1", "safe")},
    }


async def own_conversation(tx):
    """The call's conversation: created once, found again by a rerun."""
    found = await tx.scan_conversations()
    return int(found[0].id if found else (await tx.create_conversation()).id)


def cut_after_a_conversation(root):
    def run(context):
        note(root, context.api.commit(own_conversation))
        die()

    async def scenario():
        async with await create_durable_product_session(
            root / "product.sqlite", **with_conversation(root, Sleeper(run))
        ) as p:
            await p.submit("input")
            await p.resume()

    asyncio.run(scenario())


def test_a_product_goes_on_after_a_tool_created_a_conversation(tmp_path):
    killed(tmp_path, "cut_after_a_conversation")
    port = Sleeper(lambda context: str(context.api.commit(own_conversation)))

    async def scenario():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite", **with_conversation(tmp_path, port)
        ) as p:
            resumed = await p.resume()
            assert resumed.status == "terminal"
            assert resumed.inspection.outcome == "completed"
            assert len(port.runs) == 1

    asyncio.run(asyncio.wait_for(scenario(), 60))
