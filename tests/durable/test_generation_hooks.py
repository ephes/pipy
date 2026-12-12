"""DE22c: ``beforeProviderRequest`` in the durable generation.

Real generations over Memory and SQLite with an agent source (Pi 1.5.0
``generation.ts``, bridge U47): the hooks replace the outgoing provider
request for one attempt, compose in extension order, and run again on a
recovered attempt; the saved request is unchanged.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Any

import pytest
from generation_support import admit, agent_of
from report_routes import (
    listen,
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_agent_generation import Rig, entries, requests, session_fixture
from test_de17_generation import owners
from test_tool_boundaries import isolated, run_idle

from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

__all__ = ["owners", "session_fixture"]


def generation_hooks(name="audit", **handlers):
    return Extension(name, hooks=(Hook("pi.generation", handlers),))


def system_prompts(rig) -> list[str]:
    """The system/developer text of each wire request body."""
    found = []
    for _url, kwargs in rig.wire.calls:
        messages = kwargs["body"]["messages"]
        found.append(
            "\n".join(
                str(m.get("content"))
                for m in messages
                if m["role"] in ("system", "developer")
            )
        )
    return found


def test_before_provider_request_composes_for_one_request(session, tmp_path):
    seen: list[Any] = []

    def first(request, api, context):
        seen.append(("a", request["model"].model_id, api.task_id > 0))
        payload = request["payload"]
        return {"payload": replace(payload, system_prompt="hooked-a")}

    def broken(request, api, context):
        raise ValueError("refused body")

    async def last(request, api, context):
        seen.append(("c", request["payload"].system_prompt))
        payload = request["payload"]
        return {"payload": replace(payload, system_prompt=payload.system_prompt + "+c")}

    rig = Rig(tmp_path, ((),))
    for extension in (
        generation_hooks("a", beforeProviderRequest=first),
        generation_hooks("b", beforeProviderRequest=broken),
        generation_hooks("c", beforeProviderRequest=last),
    ):
        rig.registry.install(extension)
    conversation, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert seen == [("a", "gpt-test", True), ("c", "hooked-a")]
    assert rig.reports == [("refused body", "b")]
    assert "hooked-a+c" in system_prompts(rig)[0]
    # The saved request is the prepared one, not the hook's replacement.
    (saved,) = requests(entries(session, conversation))
    assert saved.system_prompt != "hooked-a+c"


@pytest.mark.parametrize(
    "returned",
    [
        "not a dict",
        {"payload": "not a request"},
        {"payload": None, "extra": 1},
        "other model",
        "no messages",
        "a header callback that is no callable",
    ],
)
def test_an_invalid_replacement_is_reported_and_dropped(session, tmp_path, returned):
    def replace_body(request, api, context):
        if returned == "other model":
            return {"payload": replace(request["payload"], model_id="other")}
        if returned == "no messages":
            return {"payload": replace(request["payload"], messages=None)}
        if returned == "a header callback that is no callable":
            payload = replace(request["payload"], provider_header_callback="x")
            return {"payload": payload}
        return returned

    rig = Rig(tmp_path, ((),))
    rig.registry.install(generation_hooks(beforeProviderRequest=replace_body))
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert len(rig.reports) == 1 and rig.reports[0][1] == "audit"
    assert len(rig.wire.calls) == 1
    assert rig.wire.calls[0][1]["body"]["model"] == "gpt-test"


def test_every_round_runs_the_hook(session, tmp_path):
    rounds = []

    def count(request, api, context):
        rounds.append(len(request["payload"].messages))

    rig = Rig(tmp_path, (("read",), ()))
    rig.registry.install(generation_hooks(beforeProviderRequest=count))
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert len(rounds) == 2 == len(rig.wire.calls)
    assert rounds[1] > rounds[0]


def test_a_cancelled_hook_dispatches_nothing_and_reruns_on_recovery(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "g.sqlite")
    entered = threading.Event()
    reports: list[Any] = []

    async def waits(request, api, context):
        await api.memo("first-run", "child")
        entered.set()
        await context.signal.wait()
        raise RuntimeError("cut off")

    rig = Rig(tmp_path, ((),))
    rig.registry.install(generation_hooks(beforeProviderRequest=waits))
    session = Session(open_sqlite_storage(path, mode="create"), on_report=route)
    try:
        _, _, task = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(
            session,
            [rig.generation, rig.tool],
            agent=agent_of([rig.generation]),
        )
        scheduler.open()
        scheduler.resume()
        assert entered.wait(10)
    finally:
        session.close(timeout=10)
    assert rig.wire.calls == [] and rig.reports == []

    seen = []

    async def replays(request, api, context):
        seen.append(await api.memo("first-run", "parent"))
        return {"payload": replace(request["payload"], system_prompt="recovered")}

    rig = Rig(tmp_path, ((),))
    rig.registry.install(generation_hooks(beforeProviderRequest=replays))
    session = Session(open_sqlite_storage(path, mode="open"), on_report=route)
    try:
        scheduler = run_idle(session, [rig.generation, rig.tool])
        record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    finally:
        session.close(timeout=10)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert seen == ["child"]
    assert len(rig.wire.calls) == 1 and "recovered" in system_prompts(rig)[0]
    assert reports == []


def test_handlers_get_detached_model_and_request(session, tmp_path):
    from generation_support import SPEC

    seen = []

    def mutate_then_raise(request, api, context):
        request["model"].thinking_level_map["leak"] = "x"
        object.__setattr__(request["payload"], "system_prompt", "leaked")
        raise ValueError("after mutating")

    def observe(request, api, context):
        seen.append(
            (
                "leak" in request["model"].thinking_level_map,
                request["payload"].system_prompt == "leaked",
            )
        )

    rig = Rig(tmp_path, ((),))
    rig.registry.install(generation_hooks("a", beforeProviderRequest=mutate_then_raise))
    rig.registry.install(generation_hooks("b", beforeProviderRequest=observe))
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert seen == [(False, False)]
    assert "leak" not in SPEC.thinking_level_map
    assert "leaked" not in system_prompts(rig)[0]


def _deferred_rig(tmp_path, remote, *extensions):
    from generation_support import Wire, definition
    from test_de17_scheduler_sleep import Timers

    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.generation_backoff import GenerationRetry
    from pipy_harness.native.durable.registry import Registry

    registry = Registry()
    for extension in extensions:
        registry.install(extension)
    reports: list[Any] = []
    task = definition(
        tmp_path,
        Wire(),
        retry=GenerationRetry(False, 0, 0),
        deferred=remote,
        agent=AgentSource(registry),
    )
    listen(lambda error, ext: reports.append((str(error), ext)))
    return task, registry, Timers(), reports


def test_a_deferred_poll_runs_no_transform(owners, tmp_path):
    from generation_support import completion, seed
    from test_de17_generation import Deferred, answer

    class Answers(Deferred):
        async def poll(self, provider, request, handle, context):
            self.polls.append(handle)
            return answer(provider)

    calls = []

    def count(request, api, context):
        calls.append(request["payload"].model_id)

    remote = Answers()
    task, _, clock, reports = _deferred_rig(
        tmp_path, remote, generation_hooks(beforeProviderRequest=count)
    )
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    done, _ = completion(session, tid)
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    clock.advance_to(alarm.at)
    alarm.late_fire()
    assert done.wait(5)
    assert remote.requests == 1 and remote.polls == ["job-47"]
    assert calls == ["gpt-test"] and reports == []


def test_a_refused_poll_cancels_its_saved_job(owners, tmp_path):
    from generation_support import seed
    from test_de17_generation import Deferred, cut

    remote = Deferred()
    task, registry, clock, _ = _deferred_rig(tmp_path, remote)
    session, scheduler = owners(task, clock)
    _, _, tid = admit(session, task, seed(tmp_path))
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    assert remote.requests == 1
    cut(session, clean=True)
    registry.install(generation_hooks(afterResponse=lambda *a: None))
    session, scheduler = owners(task, clock)
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    clock.advance_to(alarm.at)
    alarm.late_fire()
    import time

    deadline = time.monotonic() + 5
    while True:
        record = next(r.to_tree() for r in scheduler.inspect() if r.id == tid)
        if record["state"]["status"] == "terminal" or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    assert record["state"]["outcome"]["status"] == "faulted", record
    assert "afterResponse" in record["state"]["outcome"]["error"]["message"]
    assert remote.cancelled == ["job-47"] and remote.polls == []


def test_a_catalog_spec_with_read_only_mappings_reaches_the_hook(tmp_path, monkeypatch):
    from types import MappingProxyType

    from generation_support import SPEC, Wire, seed
    from test_tool_boundaries import isolated, run_idle

    from pipy_harness.native.durable.generation import define_generation
    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.registry import Registry

    isolated(monkeypatch, tmp_path)
    seen, reports = [], []
    registry = Registry()

    def observe(request, api, context):
        seen.append(dict(request["model"].thinking_level_map))
        return {"payload": replace(request["payload"], system_prompt="hooked")}

    registry.install(generation_hooks(beforeProviderRequest=observe))
    wire = Wire()
    source = AgentSource(registry)
    listen(lambda e, x: reports.append(str(e)))
    task = define_generation(
        replace(SPEC, thinking_level_map=MappingProxyType({"high": "high"})),
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        agent=True,
    )
    session = Session(MemoryStorage(), on_report=route)
    try:
        admit(session, task, seed(tmp_path))
        run_idle(session, [task], agent=source)
    finally:
        session.close(timeout=10)
    assert reports == [] and seen == [{"high": "high"}]
    body = wire.calls[0][1]["body"]
    assert "hooked" in str(body["messages"])


def test_the_validated_replacement_is_what_is_sent(session, tmp_path):
    def doubled(request, api, context):
        payload = request["payload"]
        tools = payload.available_tools
        return {"payload": replace(payload, available_tools=tools + tools)}

    rig = Rig(tmp_path, ((),))
    rig.registry.install(generation_hooks(beforeProviderRequest=doubled))
    _, record = rig.run(session)
    assert record["state"]["outcome"]["status"] == "completed", record
    names = [t["function"]["name"] for t in rig.wire.calls[0][1]["body"]["tools"]]
    assert sorted(names) == sorted(set(names)) and names


def test_a_nested_read_only_compat_mapping_reaches_the_hook(tmp_path, monkeypatch):
    from types import MappingProxyType

    from generation_support import SPEC, Wire, seed

    from pipy_harness.native.durable.generation import define_generation
    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.registry import Registry

    isolated(monkeypatch, tmp_path)
    seen, reports = [], []
    registry = Registry()

    def observe(request, api, context):
        compat = request["model"].compat
        seen.append(dict(compat["routing"]))
        return {"payload": replace(request["payload"], system_prompt="hooked")}

    registry.install(generation_hooks(beforeProviderRequest=observe))
    wire = Wire()
    compat = MappingProxyType({"routing": MappingProxyType({"order": ("a",)})})
    source = AgentSource(registry)
    listen(lambda e, x: reports.append(str(e)))
    task = define_generation(
        replace(SPEC, compat=compat),
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        agent=True,
    )
    session = Session(MemoryStorage(), on_report=route)
    try:
        admit(session, task, seed(tmp_path))
        run_idle(session, [task], agent=source)
    finally:
        session.close(timeout=10)
    assert reports == [] and seen == [{"order": ("a",)}]
    assert "hooked" in str(wire.calls[0][1]["body"]["messages"])


@pytest.mark.parametrize("kind", [list, tuple])
def test_a_compat_sequence_reaches_each_hook_detached(tmp_path, monkeypatch, kind):
    from generation_support import SPEC, Wire, seed

    from pipy_harness.native.durable.generation import define_generation
    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.registry import Registry

    isolated(monkeypatch, tmp_path)
    seen, reports = [], []
    registry = Registry()

    def mutate(request, api, context):
        compat = request["model"].compat
        try:
            compat[0]["leak"] = "x"
        finally:
            if type(compat) is list:
                compat.append("leak")

    def observe(request, api, context):
        compat = request["model"].compat
        seen.append((len(compat), "leak" in compat[0]))

    registry.install(generation_hooks("a", beforeProviderRequest=mutate))
    registry.install(generation_hooks("b", beforeProviderRequest=observe))
    live = {"routing": "first"}
    source = AgentSource(registry)
    listen(lambda e, x: reports.append(str(e)))
    task = define_generation(
        replace(SPEC, compat=kind([live])),
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=Wire(),
        agent=True,
    )
    session = Session(MemoryStorage(), on_report=route)
    try:
        admit(session, task, seed(tmp_path))
        run_idle(session, [task], agent=source)
    finally:
        session.close(timeout=10)
    assert seen == [(1, False)]
    assert live == {"routing": "first"}
    assert len(reports) == 1
