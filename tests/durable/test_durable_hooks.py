"""DE22a: durable hook composition, HookApi reads and memos, unadapted hooks."""

import asyncio
import threading

import pytest
from generation_support import agent_of as generation_agent
from generation_support import completion
from test_task_runtime import CaptureClose, abort

from pipy_harness.native.durable.agent import resolve_agent
from pipy_harness.native.durable.agent_settings import resolve_settings
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.hooks import (
    HookRunner,
    UnadaptedHook,
    phase_hooks,
    select_hooks,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

TASK = "fixture.hooked"


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    store = (
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "hooks.sqlite"), mode="create")
    )
    store = CaptureClose(store)
    SINKS.clear()
    session = Session(store, on_report=route)
    yield session, store
    session.close(timeout=5)


# The Session's report sink routes to the latest source's sink (DE39b: the
# Session holds the one sink; an AgentSource has none).
SINKS: list = []


def route(report):
    if SINKS:
        SINKS[-1](report)


def source_of(*extensions, reports=None):
    registry = Registry()
    for extension in extensions:
        registry.install(extension)
    sink = reports if reports is not None else []
    SINKS.append(lambda report: sink.append((str(report.error), report.extension)))
    return AgentSource(registry)


def create(session, definition):
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    task_id = session.commit(
        lambda tx: tx.create_task(
            definition, {}, conversation_id=cid, ownership={"kind": "conversation"}
        )
    )
    return cid, task_id


def run(session, phase, name=TASK):
    definition = define_task(name, 1, lambda _: {"phase": "run"}, {"run": phase}, abort)
    cid, task_id = create(session, definition)
    done, _ = completion(session, task_id)
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    scheduler.resume()
    return cid, task_id, done


def outcome(session, task_id):
    return session.commit(lambda tx: tx.task(task_id)).to_tree()["state"]


def finish(value):
    return lambda tx, current: {
        "status": "terminal",
        "outcome": {"status": "completed", "result": value},
    }


def test_hooks_compose_in_extension_order_and_a_throw_is_reported(rig):
    session, _ = rig
    reports = []

    def first(value, api, context):
        return value + ["first"]

    def broken(value, api, context):
        raise ValueError("hook refused")

    async def last(value, api, context):
        await asyncio.sleep(0)
        return value + [f"last:{api.task_id}"]

    source = source_of(
        Extension("a", hooks=(Hook(TASK, {"step": first}),)),
        Extension("b", hooks=(Hook(TASK, {"step": broken, "other": first}),)),
        Extension("c", hooks=(Hook(TASK, {"step": last}),)),
        reports=reports,
    )

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        value = []

        async def step(handler):
            nonlocal value
            value = await hooks.call(handler, value)

        await hooks.each("step", step)
        await hooks.each("missing", step)
        await runtime.commit(finish(value))

    _, task_id, done = run(session, phase)
    assert done.wait(5)
    state = outcome(session, task_id)
    assert state["outcome"]["result"] == ["first", f"last:{task_id}"]
    assert reports == [("hook refused", "b")]


def test_a_failing_report_sink_does_not_fail_the_phase(rig):
    session, _ = rig

    def broken(api, context):
        raise ValueError("hook refused")

    registry = Registry()
    registry.install(Extension("a", hooks=(Hook(TASK, {"step": broken}),)))

    def report(report):
        raise RuntimeError("sink broke")

    SINKS.append(report)
    source = AgentSource(registry)

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        await hooks.each("step", lambda handler: hooks.call(handler))
        await runtime.commit(finish("done"))

    _, task_id, done = run(session, phase)
    assert done.wait(5)
    assert outcome(session, task_id)["outcome"]["result"] == "done"


def test_cancel_propagates_and_is_not_reported(rig):
    session, store = rig
    reports = []
    entered = threading.Event()
    after = []

    async def waits(api, context):
        entered.set()
        await context.signal.wait()
        raise ValueError("cut off")

    def later(api, context):
        after.append("ran")

    source = source_of(
        Extension("a", hooks=(Hook(TASK, {"step": waits}),)),
        Extension("b", hooks=(Hook(TASK, {"step": later}),)),
        reports=reports,
    )
    raised = []

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        try:
            await hooks.each("step", lambda handler: hooks.call(handler))
        except ValueError as error:
            raised.append(str(error))
            raise
        await runtime.commit(finish("consumed"))

    _, task_id, _ = run(session, phase)
    assert entered.wait(5)
    session.close(timeout=5)
    assert raised == ["cut off"]
    assert reports == [] and after == []
    (row,) = [r.to_tree() for r in store.latest if r.to_tree()["id"] == task_id]
    assert row["state"] == {"status": "pending", "checkpoint": {"phase": "run"}}


def test_hook_reads_see_raw_history_of_the_task_conversation(rig):
    session, _ = rig
    other = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    foreign = session.commit(
        lambda tx: tx.append_entry(other, {"kind": "note", "data": {"n": 0}})
    ).id
    seen = []

    async def read(api, context):
        entries = await api.entries({"order": "ascending"}, 10)
        seen.append([entry.to_tree()["data"] for entry in entries.items])
        first = entries.items[0].to_tree()["id"]
        seen.append((await api.entry(first)).to_tree()["data"])
        seen.append(await api.entry(foreign))
        seen.append(api.conversation_id)
        with pytest.raises(TypeError):
            await api.entry("1")
        with pytest.raises(TypeError):
            await api.entries({"conversationId": other}, 10)

    source = source_of(Extension("a", hooks=(Hook(TASK, {"read": read}),)))

    async def phase(task, runtime, context):
        async def notes(tx, current):
            for n in (1, 2):
                await tx.append_entry({"kind": "note", "data": {"n": n}})

        await runtime.commit(notes)
        hooks = await phase_hooks(source, runtime, context, TASK)
        await hooks.each("read", lambda handler: hooks.call(handler))
        await runtime.commit(finish("read"))

    cid, task_id, done = run(session, phase)
    assert done.wait(5)
    assert outcome(session, task_id)["outcome"]["result"] == "read"
    assert seen == [[{"n": 1}, {"n": 2}], {"n": 1}, None, cid]


def test_memo_race_between_task_and_hooks_has_one_first_writer(rig):
    session, _ = rig
    seen = []

    async def pick(api, context):
        seen.append(await api.memo("winner", "hook"))
        seen.append(await api.memo("absent"))

    source = source_of(Extension("a", hooks=(Hook(TASK, {"pick": pick}),)))

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        task_value, _ = await asyncio.gather(
            runtime.memo("winner", "task"),
            hooks.each("pick", lambda handler: hooks.call(handler)),
        )
        seen.append(task_value)
        await runtime.commit(finish(task_value))

    _, task_id, done = run(session, phase)
    assert done.wait(5)
    winner = outcome(session, task_id)["outcome"]["result"]
    assert winner in ("task", "hook")
    assert sorted(map(str, seen)) == sorted([winner, "None", winner])


def test_hook_replays_before_the_consuming_commit_with_the_first_writer(tmp_path):
    path = str(tmp_path / "replay.sqlite")
    decisions = []
    evaluated = threading.Event()

    async def decide(value, api, context):
        candidates = ("late-a", "late-b") if decisions else ("a", "b")
        # Two contending candidates in one hook run: one first writer.
        picked = await asyncio.gather(*(api.memo("decision", c) for c in candidates))
        assert picked[0] == picked[1]
        decisions.append(picked[0])
        return f"{value}:{picked[0]}"

    source = source_of(Extension("a", hooks=(Hook(TASK, {"decide": decide}),)))

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        value = "raw"

        async def step(handler):
            nonlocal value
            value = await hooks.call(handler, value)

        await hooks.each("decide", step)
        if len(decisions) == 1:
            # Crash point: the hook ran, its consuming commit did not.
            evaluated.set()
            await context.signal.wait()
            return
        await runtime.commit(finish(value))

    definition = define_task(TASK, 1, lambda _: {"phase": "run"}, {"run": phase}, abort)
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        _, task_id = create(session, definition)
        scheduler = TaskScheduler(session, [definition])
        scheduler.open()
        scheduler.resume()
        assert evaluated.wait(5)
    finally:
        session.close(timeout=5)

    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert outcome(session, task_id) == {
            "status": "pending",
            "checkpoint": {"phase": "run"},
        }
        done, _ = completion(session, task_id)
        scheduler = TaskScheduler(session, [definition])
        scheduler.open()
        scheduler.resume()
        assert done.wait(5)
        result = outcome(session, task_id)["outcome"]["result"]
    finally:
        session.close(timeout=5)
    assert decisions[0] in ("a", "b")
    assert decisions == [decisions[0], decisions[0]]
    assert result == f"raw:{decisions[0]}"


def agent_of(*extensions):
    registry = Registry()
    for extension in extensions:
        registry.install(extension)
    return resolve_agent(None, registry.snapshot(), resolve_settings(None), print)


def noop(*args):
    return None


@pytest.mark.parametrize(
    ("task", "handlers", "message"),
    [
        (
            "pi.tool",
            {"onYield": noop},
            "Hook onYield of extension x for pi.tool is not a hook of this task",
        ),
        # onYield is adapted since DE25c2; afterTools is not.
        ("pi.generation", {"afterTools": noop}, "is not adapted"),
        (
            "pi.generation",
            {"afterResponse": noop},
            "is not adapted to durable execution",
        ),
        (
            "pi.generation",
            {"beforeRequest": noop},
            "is not adapted to durable execution",
        ),
        # beforeCompact is adapted since DE29d.
        (
            "pi.compaction",
            {"afterCompact": noop},
            "is not a hook of this task",
        ),
        ("pi.tool", {"after_tool": noop}, "is not a hook of this task"),
        ("pi.tool", object(), "must map hook names to callables"),
        ("pi.tool", {"afterTool": "not callable"}, "must map hook names to callables"),
        ("pi.tool", {1: noop}, "must map hook names to callables"),
        (TASK, [("step", noop)], "must map hook names to callables"),
    ],
)
def test_unadapted_hooks_are_refused(task, handlers, message):
    agent = agent_of(
        Extension("ok", hooks=(Hook("pi.generation.other", {"any": noop}),)),
        Extension("x", hooks=(Hook(task, handlers),)),
    )
    with pytest.raises(UnadaptedHook, match=message):
        select_hooks(agent, task)


def test_an_empty_handler_mapping_selects_nothing():
    agent = agent_of(Extension("x", hooks=(Hook("pi.tool", {}),)))
    assert select_hooks(agent, "pi.tool") == ()


def test_extension_task_hooks_are_selected_in_order():
    agent = agent_of(
        Extension("a", hooks=(Hook(TASK, {"anything": noop}),)),
        Extension("b", hooks=(Hook("other.task", {"x": noop}),)),
        Extension("c", hooks=(Hook(TASK, {"else": noop}),)),
    )
    assert [s.extension for s in select_hooks(agent, TASK)] == ["a", "c"]
    assert select_hooks(agent, "pi.compaction") == ()


def test_an_unadapted_hook_faults_the_phase_before_it_runs(rig):
    session, _ = rig
    ran = []
    source = source_of(
        Extension("x", hooks=(Hook("pi.tool", {"onYield": lambda *a: ran.append(a)}),))
    )

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, "pi.tool")
        ran.append(hooks)

    _, task_id, done = run(session, phase)
    assert done.wait(5)
    state = outcome(session, task_id)
    assert state["status"] == "terminal"
    assert state["outcome"]["status"] == "faulted"
    assert "is not a hook of this task" in state["outcome"]["error"]["message"]
    assert ran == []


def test_runner_without_hooks_is_empty(rig):
    session, _ = rig
    seen = []

    async def phase(task, runtime, context):
        hooks = await phase_hooks(None, runtime, context, "pi.tool")
        seen.append((bool(hooks), hooks.has("afterTool")))
        await hooks.each("afterTool", lambda handler: seen.append("ran"))
        await runtime.commit(finish(None))

    _, _, done = run(session, phase)
    assert done.wait(5)
    assert seen == [(False, False)]
    assert isinstance(HookRunner, type)


@pytest.mark.parametrize(
    ("task", "name", "why"),
    [
        ("pi.tool", "afterTools", "is not a hook of this task"),
        ("pi.generation", "afterTools", "is not adapted to durable execution"),
        ("pi.generation", "afterResponse", "is not adapted to durable execution"),
    ],
)
def test_a_generation_refuses_unadapted_hooks_before_any_request(
    tmp_path, monkeypatch, task, name, why
):
    from test_agent_generation import Rig
    from test_tool_boundaries import isolated

    isolated(monkeypatch, tmp_path)
    ran = []
    session = Session(open_sqlite_storage(str(tmp_path / "g.sqlite"), mode="create"))
    try:
        rig = Rig(tmp_path, ((),))
        rig.registry.install(
            Extension("audit", hooks=(Hook(task, {name: lambda *a: ran.append(a)}),))
        )
        _, record = rig.run(session)
    finally:
        session.close(timeout=10)
    assert record["state"]["outcome"]["status"] == "faulted"
    assert record["state"]["outcome"]["error"]["message"] == (
        f"Hook {name} of extension audit for {task} {why}"
    )
    assert rig.wire.calls == [] and ran == []


def test_a_hook_mapping_is_captured_when_the_hook_is_built():
    handlers = {"afterTool": noop}
    hook = Hook("pi.tool", handlers)
    agent = agent_of(Extension("x", hooks=(hook,)))
    handlers.clear()
    handlers["afterTools"] = noop  # would refuse if it reached the snapshot
    (selected,) = select_hooks(agent, "pi.tool")
    assert dict(selected.handlers) == {"afterTool": noop}
    with pytest.raises(TypeError):
        hook.handlers["beforeTool"] = noop  # type: ignore[index]


def test_a_recovered_request_refuses_an_unadapted_hook_before_dispatch(
    tmp_path, monkeypatch
):
    from test_agent_generation import Rig
    from test_tool_boundaries import isolated, run_idle

    from pipy_harness.native.durable import generation as generation_module

    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "g.sqlite")
    entered = threading.Event()

    async def held(self, record, runtime, context):
        entered.set()
        await context.signal.wait()

    with monkeypatch.context() as patch:
        patch.setattr(generation_module._Generation, "request", held)
        rig = Rig(tmp_path, ((),))
        session = Session(open_sqlite_storage(path, mode="create"))
        try:
            from generation_support import admit

            _, _, task = admit(session, rig.generation, rig.seed)
            scheduler = TaskScheduler(
                session,
                [rig.generation, rig.tool],
                agent=generation_agent([rig.generation]),
            )
            scheduler.open()
            scheduler.resume()
            assert entered.wait(10)
        finally:
            session.close(timeout=10)

    ran = []
    rig = Rig(tmp_path, ((),))
    rig.registry.install(
        Extension(
            "audit",
            hooks=(Hook("pi.generation", {"afterResponse": lambda *a: ran.append(a)}),),
        )
    )
    session = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert outcome(session, task)["checkpoint"]["phase"] == "request"
        scheduler = run_idle(session, [rig.generation, rig.tool])
        record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    finally:
        session.close(timeout=10)
    assert record["state"]["outcome"]["status"] == "faulted"
    assert record["state"]["outcome"]["error"]["message"] == (
        "Hook afterResponse of extension audit for pi.generation "
        "is not adapted to durable execution"
    )
    assert rig.wire.calls == [] and ran == []


def test_a_hook_raising_cancelled_error_does_not_fail_an_abort(rig):
    session, _ = rig
    entered = threading.Event()

    async def waits(api, context):
        entered.set()
        await context.signal.wait()
        raise asyncio.CancelledError

    source = source_of(Extension("a", hooks=(Hook(TASK, {"step": waits}),)))

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        await hooks.each("step", lambda handler: hooks.call(handler))
        await runtime.commit(finish("consumed"))

    async def aborting(task, runtime, context):
        await runtime.commit(
            lambda tx, current: {"status": "terminal", "outcome": {"status": "aborted"}}
        )

    definition = define_task(
        TASK, 1, lambda _: {"phase": "run"}, {"run": phase}, aborting
    )
    _, task_id = create(session, definition)
    done, _ = completion(session, task_id)
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    scheduler.resume()
    assert entered.wait(5)
    assert asyncio.run(scheduler.aabort_task(task_id)) == "marked"
    assert done.wait(5)
    assert outcome(session, task_id)["outcome"]["status"] == "aborted"
    # The Session still serves other work.
    session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))


def test_a_hook_raising_cancelled_error_uncancelled_is_reported(rig):
    session, _ = rig
    reports = []

    def raises(value, api, context):
        raise asyncio.CancelledError

    def last(value, api, context):
        return value + ["last"]

    source = source_of(
        Extension("a", hooks=(Hook(TASK, {"step": raises}),)),
        Extension("b", hooks=(Hook(TASK, {"step": last}),)),
        reports=reports,
    )

    async def phase(task, runtime, context):
        hooks = await phase_hooks(source, runtime, context, TASK)
        value = []

        async def step(handler):
            nonlocal value
            value = await hooks.call(handler, value)

        await hooks.each("step", step)
        await runtime.commit(finish(value))

    _, task_id, done = run(session, phase)
    assert done.wait(5)
    assert outcome(session, task_id)["outcome"]["result"] == ["last"]
    assert [extension for _, extension in reports] == ["a"]
