"""B31: a parked tool's nested calls and subagents go on without it (Pi 1.6).

Pi 1.12.0 (145f6b3a) ``harness-park-children.test.ts`` and
``harness-tool-parks.test.ts``: a tool starts nested calls without waiting,
parks on their tasks and collects the results by key across its wakes.
"""

import asyncio
import threading
import time
from dataclasses import replace
from typing import Any, cast

import pytest
from generation_support import definition, seed
from report_routes import report_routes_reset  # noqa: F401 - autouse
from test_product_session import profile
from test_tool_gates import APPROVAL, waited
from test_tool_hooks import harness
from test_tool_parks import (
    GO,
    Sleeper,
    chat_fixture,  # noqa: F401 - the Memory/SQLite fixture
    stored_fixture,  # noqa: F401 - SQLite with ``reopen``
)
from tool_support import CountedWire, database

from pipy_harness.durable_product_api import (
    create_durable_product_session,
    open_durable_product_session,
)
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.live_tools import _status
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.released_work import BESIDE
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_parks import ToolPark

TOPIC = {"type": "object", "properties": {"topic": {"type": "string"}}}


def definitions(root, *ports):
    """The model calls ``keyed``, the first port; the others are nested.
    Each is ``(port, replay)``."""
    database(root)
    registry = Registry()
    registry.install(
        Extension("coding", tools=tuple(DurableTool(p.definition) for p, _ in ports))
    )
    tool = define_tool_task(
        {
            port.definition.name: ToolRegistration(port, "test.job", "1", replay)
            for port, replay in ports
        },
        workspace_root=root,
    )
    generation = definition(
        root, CountedWire(root, ("keyed",)), agent=AgentSource(registry)
    )
    snapshot = snapshot_provider_request(
        replace(
            seed(root).request,
            system_prompt="",
            available_tools=(ports[0][0].definition,),
        )
    )
    return generation, tool, snapshot


def answered(context):
    """Pi's ``research``: parks on its answer, then returns it."""
    state = context.api.read_signal(APPROVAL, "go")
    if state is None:
        return ToolPark(signals=[GO])
    return f"allowed {state.value['allow']}"


def research(run=answered):
    return Sleeper(run, name="research", schema=TOPIC)


def nested(chat, key):
    """The nested call under ``key``."""
    return next(
        r
        for r in chat.rows()
        if r["kind"] == "pi.tool" and r["input"].get("key") == key
    )


def caller(chat):
    return next(
        r
        for r in chat.rows()
        if r["kind"] == "pi.tool" and r["input"]["kind"] == "model"
    )


def quiet(chat, *keys):
    """The named calls sleep and nothing runs: the host may suspend."""

    def idle():
        rows = {row["input"].get("key"): row for row in chat.rows() if "input" in row}
        return (
            all(k in rows and rows[k]["state"]["status"] == "sleeping" for k in keys)
            and not chat.scheduler.wake()["active"]
        )

    waited(idle, f"not idle: {chat.rows()}")


def joined(policy, count):
    """Starts ``count`` calls and parks on those still open."""

    def run(context):
        api = context.api
        calls = [
            api.start_tool("research", {"topic": str(n)}, key=f"k{n}")
            for n in range(count)
        ]
        done = set(api.checkpoint or ())
        if api.wake is not None:
            done.update(api.wake["ended"])
        left = [call.task_id for call in calls if call.task_id not in done]
        if left:
            return ToolPark(on=left, policy=policy, checkpoint=sorted(done))
        return " + ".join(call.result().content for call in calls)

    return run


def test_a_tool_waits_for_the_first_of_its_calls_and_collects_by_key(chat):
    port, child = Sleeper(joined("any", 2)), research()
    chat.start(definitions=definitions(chat.root, (port, "safe"), (child, "safe")))
    quiet(chat, "k0", "k1")
    row = caller(chat)
    first, second = nested(chat, "k0")["id"], nested(chat, "k1")["id"]
    assert row["state"]["status"] == "waiting" == _status(row)
    assert (row["state"]["on"], row["state"]["policy"]) == ([first, second], "any")
    chat.signal(second, {"allow": False})
    waited(lambda: len(port.runs) == 2 and caller(chat)["state"].get("on") == [first])
    chat.signal(first, {"allow": True})
    assert chat.done() == "completed"
    assert chat.text() == "allowed True + allowed False"
    assert [wake for _, wake, _ in port.runs] == [
        None,
        {"reason": "tasks", "ended": [second]},
        {"reason": "tasks", "ended": [first]},
    ]


def test_a_tool_waits_for_all_of_its_calls(chat):
    port, child = Sleeper(joined("allSettled", 2)), research()
    chat.start(definitions=definitions(chat.root, (port, "safe"), (child, "safe")))
    quiet(chat, "k0", "k1")
    ids = [nested(chat, key)["id"] for key in ("k0", "k1")]
    chat.signal(ids[0], {"allow": True})
    waited(lambda: nested(chat, "k0")["state"]["status"] == "terminal")
    quiet(chat, "k1")
    assert len(port.runs) == 1
    chat.signal(ids[1], {"allow": True})
    assert chat.done() == "completed"
    assert [wake for _, wake, _ in port.runs][1:] == [{"reason": "tasks", "ended": ids}]


def test_a_failed_call_aborts_the_others_a_tool_waits_for(chat):
    def broken(context):
        if context.api.wake is None:
            return ToolPark(signals=[GO])
        raise RuntimeError("no")

    def run(context):
        api = context.api
        calls = [
            api.start_tool(name, {"topic": ""}, key=name)
            for name in ("research", "broken")
        ]
        if api.wake is None:
            return ToolPark(on=[c.task_id for c in calls], policy="failFast")
        return "|".join(str(c.result().is_error) for c in calls)

    child, bad = research(), Sleeper(broken, name="broken", schema=TOPIC)
    chat.start(
        definitions=definitions(
            chat.root, (Sleeper(run), "safe"), (child, "safe"), (bad, "safe")
        )
    )
    quiet(chat, "research", "broken")
    chat.signal(nested(chat, "broken")["id"], {"allow": True})
    assert chat.done() == "completed"
    assert chat.text() == "True|True"
    assert nested(chat, "research")["state"]["outcome"]["status"] == "aborted"
    assert len(child.cancels) == 1


def test_calls_need_explicit_keys_after_a_wake(chat):
    errors = []

    def run(context):
        if context.api.wake is None:
            return ToolPark(until=0)
        for start in (context.api.start_tool, context.nested_tools.execute):
            with pytest.raises(ValueError) as error:
                start("research", {"topic": "x"})
            errors.append(str(error.value).split(" needs ")[1])
        return "ok"

    chat.start(
        definitions=definitions(
            chat.root, (Sleeper(run), "unsafe"), (research(), "safe")
        )
    )
    assert chat.done() == "completed" and chat.text() == "ok"
    assert errors == ["explicit keys after a wake"] * 2


@pytest.mark.parametrize(
    ("park", "why"),
    [
        (lambda _own, me: ToolPark(on=[me]), "is not owned by the call"),
        (lambda _own, _me: ToolPark(on=[999_999]), "Task 999999 does not exist"),
        (lambda own, _me: ToolPark(on=[own], until=1), "not both"),
        (
            lambda own, _me: ToolPark(on=[own], policy=cast(Any, "first")),
            "unknown wait policy",
        ),
        (lambda _own, _me: ToolPark(on=cast(Any, "7")), "list of task IDs"),
    ],
)
def test_a_wait_that_is_not_for_its_own_calls_ends_the_call(chat, park, why):
    def run(context):
        own = context.api.start_tool("research", {"topic": ""}).task_id
        return park(own, context.api.task_id)

    child = research()
    port = Sleeper(run)
    chat.start(definitions=definitions(chat.root, (port, "safe"), (child, "safe")))
    assert chat.done() == "completed"
    assert "error (invalid_park)" in chat.text() and why in chat.text()
    assert nested(chat, "1")["state"]["outcome"]["status"] == "aborted"


def test_a_restart_keeps_the_calls_of_a_parked_unsafe_caller(stored):
    def run(context):
        call = context.api.start_tool("research", {"topic": ""}, key="a")
        if context.api.wake is None:
            return ToolPark(on=[call.task_id])
        return call.result().content

    def found():
        return definitions(stored.root, (Sleeper(run), "unsafe"), (research(), "safe"))

    stored.start(definitions=found())
    quiet(stored, "a")
    stored.reopen(found())
    quiet(stored, "a")
    child = nested(stored, "a")
    assert child["abandonOnRestart"] and not child["abortRequested"]
    stored.signal(child["id"], {"allow": True})
    assert stored.done() == "completed" and stored.text() == "allowed True"


def test_a_restart_abandons_the_parked_calls_of_a_caller_cut_off(stored):
    release, seen = threading.Event(), []

    def run(context):
        context.api.start_tool("research", {"topic": ""}, key="a")
        seen.append(True)
        release.wait(15)
        raise RuntimeError("cut off")

    child = research()
    stored.start(
        definitions=definitions(stored.root, (Sleeper(run), "unsafe"), (child, "safe"))
    )
    waited(lambda: seen and nested(stored, "a")["state"]["status"] == "sleeping")
    session = stored.session
    closing = threading.Thread(target=lambda: session.close(timeout=10))
    closing.start()
    waited(lambda: session._owner._line_sealed)
    release.set()
    closing.join()
    later = research()
    stored.reopen(definitions(stored.root, (Sleeper(run), "unsafe"), (later, "safe")))
    assert stored.done() == "completed" and "interrupted" in stored.text()
    row = nested(stored, "a")
    assert row["abortReason"] == "restart"
    assert row["state"]["outcome"]["status"] == "aborted"
    assert len(later.cancels) == 1 and later.runs == []


def test_an_abort_ends_a_waiting_tool_and_its_calls(chat):
    port, child = Sleeper(joined("any", 2)), research()
    chat.start(definitions=definitions(chat.root, (port, "safe"), (child, "safe")))
    quiet(chat, "k0", "k1")
    asyncio.run(chat.scheduler.aabort_conversation(chat.conversation))
    assert chat.done() == "aborted"
    assert len(child.cancels) == 2 and len(port.cancels) == 1
    assert chat.text() == harness("aborted", "Tool keyed was aborted")


def test_a_call_left_behind_asleep_cleans_up_before_its_caller_ends(chat):
    asleep = threading.Event()

    def run(context):
        context.api.start_tool("research", {"topic": ""})
        assert asleep.wait(10)
        return "gone"

    child = research()
    chat.start(
        definitions=definitions(chat.root, (Sleeper(run), "safe"), (child, "safe"))
    )
    waited(lambda: chat.sleeping())
    asleep.set()
    assert chat.done() == "completed" and chat.text() == "gone"
    assert len(child.cancels) == 1
    assert nested(chat, "1")["state"]["outcome"]["status"] == "aborted"


def test_a_deadline_wakes_a_tool_while_its_call_still_runs(chat):
    release, entered = threading.Event(), threading.Event()

    def busy(_context):
        entered.set()
        assert release.wait(15)
        return "late"

    def run(context):
        api = context.api
        call = api.start_tool("research", {"topic": ""}, key="a")
        if api.wake is None:
            return ToolPark(until=api.now() + 200)
        if api.wake["reason"] == "time":
            release.set()
            return ToolPark(on=[call.task_id])
        return call.result().content

    port = Sleeper(run)
    chat.start(
        definitions=definitions(chat.root, (port, "safe"), (research(busy), "safe"))
    )
    assert chat.done() == "completed" and chat.text() == "late"
    assert [w and w["reason"] for _, w, _ in port.runs] == [None, "time", "tasks"]


def test_a_nested_tool_waits_for_calls_of_its_own(chat):
    def middle(context):
        call = context.api.start_tool("research", {"topic": ""}, key="deep")
        if context.api.wake is None:
            return ToolPark(on=[call.task_id])
        return "middle " + call.result().content

    def run(context):
        call = context.api.start_tool("middle", {"topic": ""}, key="mid")
        if context.api.wake is None:
            return ToolPark(on=[call.task_id])
        return call.result().content

    chat.start(
        definitions=definitions(
            chat.root,
            (Sleeper(run), "safe"),
            (Sleeper(middle, name="middle", schema=TOPIC), "safe"),
            (research(), "safe"),
        )
    )
    quiet(chat, "deep")
    chat.signal(nested(chat, "deep")["id"], {"allow": True})
    assert chat.done() == "completed" and chat.text() == "middle allowed True"


@pytest.mark.parametrize("parks", [False, True])
def test_started_calls_run_beside_each_other_up_to_a_bound(chat, parks):
    lock, state = threading.Lock(), {"now": 0, "peak": 0}

    def busy(_context):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        waited(lambda: state["peak"] >= BESIDE)
        time.sleep(0.02)
        with lock:
            state["now"] -= 1
        return "x"

    def run(context):
        api = context.api
        calls = [
            api.start_tool("research", {"topic": str(n)}, key=f"k{n}")
            for n in range(BESIDE + 3)
        ]
        if parks and api.wake is None:
            return ToolPark(on=[c.task_id for c in calls])
        return "".join(c.result().content for c in calls)

    chat.start(
        definitions=definitions(
            chat.root, (Sleeper(run), "safe"), (research(busy), "safe")
        )
    )
    assert chat.done() == "completed" and chat.text() == "x" * (BESIDE + 3)
    assert state["peak"] == BESIDE


def test_a_result_wait_ends_with_the_tool(chat):
    """The tool returns while a thread of its own still waits for a call that
    sleeps: the wait raises and does not hold the tool."""
    errors, waiting = [], threading.Event()

    def run(context):
        call = context.api.start_tool("research", {"topic": ""})

        def wait():
            waiting.set()
            try:
                call.result()
            except RuntimeError as error:
                errors.append(str(error))

        thread = threading.Thread(target=wait)
        thread.start()
        assert waiting.wait(10)
        threads.append(thread)
        return "done"

    threads: list[threading.Thread] = []
    chat.start(
        definitions=definitions(chat.root, (Sleeper(run), "safe"), (research(), "safe"))
    )
    assert chat.done() == "completed" and chat.text() == "done"
    threads[0].join(10)
    assert len(errors) == 1 and errors[0].endswith("has settled")


def started(name, count, parks=True):
    """A tool that starts ``count`` calls of ``research`` and waits for all."""

    def run(context):
        api = context.api
        calls = [
            api.start_tool("research", {"topic": str(n)}, key=f"k{n}")
            for n in range(count)
        ]
        if parks and api.wake is None:
            return ToolPark(on=[call.task_id for call in calls])
        return f"{name} " + "".join(call.result().content for call in calls)

    return Sleeper(run, name=name, schema=TOPIC)


def awaiting_middle(context):
    """Waits awake for a nested call that parks on calls of its own."""
    call = context.api.start_tool("middle", {"topic": ""}, key="mid")
    return call.result().content


def test_a_pause_keeps_what_a_running_tool_waits_for(chat):
    """``apause`` waits for the running tool, which waits for a parked call:
    the calls of that one still start."""
    held = threading.Event()
    count = BESIDE + 1

    def leaf(context):
        assert held.wait(20)
        return "x"

    chat.start(
        definitions=definitions(
            chat.root,
            (Sleeper(awaiting_middle), "safe"),
            (started("middle", count), "safe"),
            (research(leaf), "safe"),
        )
    )
    scheduler = chat.scheduler
    waited(
        lambda: any(
            r["input"].get("key") == "mid" and r["state"]["status"] == "waiting"
            for r in chat.rows()
            if r["kind"] == "pi.tool"
        ),
        "the middle call did not park",
    )
    pausing = threading.Thread(target=lambda: asyncio.run(scheduler.apause()))
    pausing.start()
    time.sleep(0.1)
    held.set()
    pausing.join(20)
    assert not pausing.is_alive()
    assert caller(chat)["state"]["status"] == "terminal"
    scheduler.resume()
    assert chat.done() == "completed" and chat.text() == "middle " + "x" * count


@pytest.mark.parametrize("ending", ["resume", "abort"])
def test_a_product_session_takes_over_a_parked_tool_and_its_calls(tmp_path, ending):
    """Closed and opened again while the tool waits for a sleeping call: the
    session goes on with both, or aborts them."""
    until = time.time() * 1000 + 1500

    def leaf(context):
        return ToolPark(until=until) if context.api.wake is None else "x"

    def options(ports):
        database(tmp_path)
        return {
            "workspace": tmp_path,
            "profile": profile(tmp_path, CountedWire(tmp_path, ("keyed",))),
            "tools": {
                port.definition.name: ToolRegistration(port, "test.job", "1", "safe")
                for port in ports
            },
        }

    def ports():
        return Sleeper(started("outer", 1).run), research(leaf)

    async def scenario():
        path = tmp_path / "product.sqlite"
        first = ports()
        product = await create_durable_product_session(path, **options(first))
        await product.submit("input")
        running = asyncio.create_task(product.resume())
        await asyncio.to_thread(
            waited, lambda: len(first[1].runs) == 1 or running.done()
        )
        assert first[1].runs, running.exception() or running.result().inspection
        await asyncio.sleep(0.2)
        await product.close()
        await asyncio.gather(running, return_exceptions=True)
        second = ports()
        async with await open_durable_product_session(
            path, **options(second)
        ) as product:
            if ending == "abort":
                await product.abort()
            result = await product.resume()
        return result.inspection.outcome, second

    outcome, (outer, child) = asyncio.run(asyncio.wait_for(scenario(), 60))
    if ending == "abort":
        assert outcome == "aborted" and child.runs == [] and len(child.cancels) == 1
    else:
        assert outcome == "completed"
        assert [len(outer.runs), len(child.runs)] == [1, 1]


@pytest.mark.parametrize("case", ["running", "sleeping", "woken"])
def test_a_changed_catalog_refuses_a_nested_replay_below_a_parked_tool(tmp_path, case):
    """An unrelated tool is gone: a safe nested call that would run again
    refuses the takeover before any write, as a direct one does, also below a
    tool that woke and was cut off itself; one that sleeps goes on."""
    park = case == "sleeping"
    until = time.time() * 1000 + 1500
    held, awake = threading.Event(), threading.Event()
    first_call = threading.Lock()

    def leaf(context):
        if park:
            return ToolPark(until=until) if context.api.wake is None else "x"
        if case == "woken" and first_call.acquire(blocking=False):
            return "x"
        held.wait(20)
        return "x"

    def outer(context):
        if context.api.wake is not None and case == "woken":
            awake.set()
            held.wait(20)
        return joined("any", 2 if case == "woken" else 1)(context)

    def options(ports):
        database(tmp_path)
        return {
            "workspace": tmp_path,
            "profile": profile(tmp_path, CountedWire(tmp_path, ("keyed",))),
            "tools": {
                port.definition.name: ToolRegistration(port, "test.job", "1", "safe")
                for port in ports
            },
        }

    def ports():
        return Sleeper(outer), research(leaf)

    async def scenario():
        path = tmp_path / "product.sqlite"
        first, extra = ports(), Sleeper(lambda _context: "x")
        extra.definition = replace(extra.definition, name="extra")
        product = await create_durable_product_session(path, **options((*first, extra)))
        await product.submit("input")
        running = asyncio.create_task(product.resume())
        await asyncio.to_thread(
            waited,
            lambda: (
                len(first[1].runs) == (2 if case == "woken" else 1)
                and awake.is_set() == (case == "woken")
                or running.done()
            ),
        )
        await asyncio.sleep(0.2)
        closing = asyncio.create_task(product.close())
        await asyncio.sleep(0.2)
        held.set()
        await closing
        await asyncio.gather(running, return_exceptions=True)
        second = ports()
        async with await open_durable_product_session(
            path, **options(second)
        ) as product:
            before = await product.inspect()
            if park:
                assert (await product.resume()).inspection.outcome == "completed"
                return len(second[1].runs)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.resume()
            assert await product.inspect() == before
        return len(second[1].runs)

    assert asyncio.run(asyncio.wait_for(scenario(), 60)) == int(park)
