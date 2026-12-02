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
from generation_support import admit
from test_agent_generation import Rig, entries, requests, session_fixture
from test_tool_boundaries import isolated, run_idle

from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

__all__ = ["session_fixture"]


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
    ],
)
def test_an_invalid_replacement_is_reported_and_dropped(session, tmp_path, returned):
    def replace_body(request, api, context):
        if returned == "other model":
            return {"payload": replace(request["payload"], model_id="other")}
        if returned == "no messages":
            return {"payload": replace(request["payload"], messages=None)}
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
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        _, _, task = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(session, [rig.generation, rig.tool])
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
    session = Session(open_sqlite_storage(path, mode="open"))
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
