"""DE29e: background threshold compaction (Pi ``harness-compaction.test.ts``).

Ports Pi 1.5 "background threshold compaction", the background cases of
"compaction and generation" and the background part of "per-model
compaction overrides" to native: generation preparation estimates the
context and, above ``contextWindow - reserveTokens - backgroundTokens`` with
a cut, starts a conversation-owned background compaction in the commit that
ends preparation, unless one is listed in that commit. The run does not
wait for it; idle waits and a conversation abort without ``background``
ignore it; ``abortTask`` and an abort with ``background`` stop it.

The product drives the runs, its scheduler also running ``pi.compaction``
(``Product`` of the DE29c tests); Memory and SQLite through the ``stores``
fixture, with dispatch-free reopens. The SIGKILL cuts are in
``test_compaction_threshold_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import (
    Summarizer,
    conversation,
    definition,
    error,
    live,
    text,
)
from generation_support import SPEC, Wire
from test_compaction_busy import Product
from test_inbox_boundaries import reopened_twice, state
from test_initial_submission_identity import stores  # noqa: F401

from pipy_harness.native.durable import generation_compaction
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import (
    compact,
    create_compaction,
    define_compaction,
)
from pipy_harness.native.durable.storage import TaskQuery

SUMMARY = f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"
# The fixture model has a 128000-token window: the blocking threshold is at
# 2000 tokens and the background threshold at 500 (Pi ``BACKGROUND``).
BACKGROUND = {
    "enabled": True,
    "reserveTokens": 126_000,
    "keepRecentTokens": 150,
    "backgroundTokens": 1500,
}
# About 686 estimated tokens: above the background threshold, below blocking.
LARGE = 600


@pytest.fixture
def product(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores: Any,  # noqa: F811
) -> Product:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Product(tmp_path, monkeypatch)
    made.policy = cast(Any, lambda: HarnessSettings(compaction=dict(BACKGROUND)))
    return made


def use(product: Product, **compaction: Any) -> None:
    product.policy = cast(
        Any, lambda: HarnessSettings(compaction={**BACKGROUND, **compaction})
    )


async def compactions(product: Product) -> list[dict[str, Any]]:
    def read() -> list[dict[str, Any]]:
        storage = product.p._session._owner.storage
        page = storage.scan_tasks(TaskQuery({}), 100)
        rows = [row.to_tree() for row in page.items]
        return [row for row in rows if row["kind"] == "pi.compaction"]

    return await product.p._read(read)


async def history(product: Product, wire: Wire) -> Any:
    p = await product.open(wire)
    await product.turns("1", "2", "3")
    return p


async def large_turn(product: Product, tokens: int = LARGE) -> None:
    await product.p.submit(text("u4", tokens))
    assert (await product.p.resume()).inspection.outcome == "completed"


async def held_turn(product: Product) -> tuple[asyncio.Task[Any], dict[str, Any]]:
    """A large turn whose background compaction holds in its summarizer
    request; returns the running ``resume`` and the compaction task. The
    sequential scheduler runs the generation's request first, so the run is
    answered while the compaction still summarizes."""
    product.summarizer.release.clear()
    await product.p.submit(text("u4", LARGE))
    running = asyncio.create_task(product.p.resume())
    assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
    [task] = await compactions(product)
    return running, task


def test_starts_above_the_background_threshold_without_blocking_the_run(
    product: Product,
) -> None:
    async def exercise() -> None:
        wire = Wire()
        async with await history(product, wire) as p:
            running, task = await held_turn(product)
            try:
                assert task["background"] is True
                assert "owner" not in task
                assert task["input"] == {"reason": "threshold"}
                seen = await state(p)
                assert seen["live"]["compactions"] == [
                    {
                        "taskId": task["id"],
                        "trigger": "threshold",
                        "blocking": False,
                        "attempt": 1,
                    }
                ]
                # The run was answered and ended while the compaction
                # still summarizes: it never waits for it.
                assert len(wire.calls) == 4
                assert [k for _, k, _ in seen["trace"]][-2:] == [
                    "pi.user",
                    "pi.assistant",
                ]
                assert seen["tasks"][seen["latest"]] == "terminal"
                assert seen["tasks"][task["id"]] == "running"
            finally:
                product.summarizer.release.set()
            assert (await running).inspection.outcome == "completed"
            outcome = await product.outcome(task["id"])
            assert outcome["status"] == "completed"
            seen = await state(p)
            assert seen["trace"][-1][1:] == ("pi.compaction", (SUMMARY,))
            assert seen["live"] == {}
            assert len(product.summarizer.calls) == 1
            assert len(wire.calls) == 4
        assert await reopened_twice(product.path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize(
    ("name", "policy", "tokens"),
    [
        ("disabled", {"enabled": False}, LARGE),
        ("backgroundTokens is 0", {"backgroundTokens": 0}, LARGE),
        ("there is no cut", {"keepRecentTokens": 100_000}, LARGE),
        ("below the threshold", {}, 300),
    ],
)
def test_does_not_start(
    product: Product, name: str, policy: dict[str, Any], tokens: int
) -> None:
    async def exercise() -> None:
        use(product, **policy)
        async with await history(product, Wire()):
            await large_turn(product, tokens)
            assert await compactions(product) == [], name
            assert product.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("when", ["before", "during"])
def test_does_not_start_while_another_compaction_is_listed(
    product: Product, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """A manual compaction listed when preparation starts, or admitted
    between the estimate and the commit that ends preparation (Pi "does not
    start a background compaction when a manual one was admitted during
    preparation"): the check in that commit sees it."""

    estimate = generation_compaction.background_threshold
    admitted: list[int] = []
    armed: list[bool] = []

    async def admit() -> None:
        session, cid = product.p._session, product.p._conversation_id
        admitted.append(await asyncio.to_thread(compact, session, product.task, cid))

    async def admitting(runtime: Any, spec: Any, cutoff: int) -> Any:
        if when == "before" and armed and not admitted:
            await admit()
        found = await estimate(runtime, spec, cutoff)
        if when == "during" and found is not None and not admitted:
            await admit()
        return found

    monkeypatch.setattr(generation_compaction, "background_threshold", admitting)

    async def exercise() -> None:
        async with await history(product, Wire()):
            armed.append(True)
            await large_turn(product)
            assert len(admitted) == 1
            assert (await product.outcome(admitted[0]))["status"] == "completed"
            tasks = await compactions(product)
            assert [task["id"] for task in tasks] == admitted
            assert tasks[0]["input"] == {"reason": "manual"}
            # A background compaction would have sent its own request.
            assert len(product.summarizer.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_records_a_failure_until_a_summary_is_produced(product: Product) -> None:
    async def exercise() -> None:
        product.summarizer.answers = [error(400, "bad request")]
        async with await history(product, Wire()) as p:
            await large_turn(product)
            [task] = await compactions(product)
            outcome = await product.outcome(task["id"])
            assert outcome["status"] == "failed"
            failure = (await state(p))["live"]["compactionFailure"]
            assert failure["taskId"] == task["id"]
            assert failure["trigger"] == "threshold"
            assert failure["error"].startswith("Summarization failed:")
            assert "compactions" not in (await state(p))["live"]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_raising_settings_getter_at_the_threshold_is_reported(
    product: Product,
) -> None:
    """DE39b review 9: the generation reads the compaction's settings getter
    for its thresholds; a getter that raises is a ``host_error`` about
    ``settings`` with the generation and the exception it raised, and no
    compaction starts."""

    async def exercise() -> None:
        broke = RuntimeError("settings broke")

        def raising() -> Any:
            raise broke

        async with await history(product, Wire()) as p:
            seen: list[Any] = []
            p._session._reporter = seen.append
            product.policy = cast(Any, raising)
            await p.submit(text("u4", LARGE))
            await p.resume()
            hosts = [r for r in seen if r.kind == "host_error"]
            assert hosts and all(
                (r.error, r.callback, r.task.kind)
                == (broke, "settings", "pi.generation")
                for r in hosts
            )
            assert await compactions(product) == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("model", ["none", "other"])
def test_does_not_start_for_a_definition_of_another_model(
    product: Product, model: str
) -> None:
    """A compaction that would fail ``no_model``, or select under another
    model's policy, is never started by a threshold."""

    async def exercise() -> None:
        spec = None if model == "none" else replace(SPEC, model_id="other")
        product.task = define_compaction(
            spec,
            auth_path=product.tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=product.summarizer,
            settings=lambda: product.policy(),
        )
        async with await history(product, Wire()) as p:
            await large_turn(product)
            assert await compactions(product) == []
            assert "compactionFailure" not in ((await state(p))["live"] or {})
            assert product.summarizer.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("key", ["openai/gpt-test", "openai/other"])
def test_applies_the_model_override_at_the_background_threshold(
    product: Product, key: str
) -> None:
    async def exercise() -> None:
        # Harness-wide: no background compaction; the override enables it.
        use(
            product,
            backgroundTokens=0,
            modelOverrides={key: {"backgroundTokens": 1500}},
        )
        async with await history(product, Wire()):
            await large_turn(product)
            tasks = await compactions(product)
            assert len(tasks) == (1 if key == "openai/gpt-test" else 0)
            for task in tasks:
                assert (await product.outcome(task["id"]))["status"] == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 60))


# ─── Background semantics on a plain store ───────────────────────────────
# The product pauses its own scheduler between operations, so the idle wait
# and the aborts run on the DE29c rig: the conversation-owned background
# compaction a threshold creates, summarizing in a held request.


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Any:
    from test_compaction_task import Rig

    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.session.close(timeout=10)


def in_thread(work: Any) -> threading.Thread:
    thread = threading.Thread(target=lambda: asyncio.run(work()), daemon=True)
    thread.start()
    return thread


@pytest.mark.parametrize("stop", ["idle", "conversation", "background", "task"])
def test_background_abort_semantics(rig: Any, stop: str) -> None:
    """Idle waits and a conversation abort ignore a background compaction;
    an abort with ``background`` and ``abortTask`` stop it (Pi "starts above
    the background threshold …; idle waits and Esc ignore it" and "stops
    through abortTask() and Conversation.abort() with background")."""

    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = rig.session.commit(
        lambda tx: create_compaction(tx, task, cid, "threshold")
    )
    scheduler = rig.scheduler
    try:
        assert wire.entered.wait(10)
        if stop == "idle":
            waiter = in_thread(lambda: scheduler.await_idle(cid))
        elif stop == "conversation":
            waiter = in_thread(lambda: scheduler.aabort_conversation(cid))
        elif stop == "background":
            waiter = in_thread(
                lambda: scheduler.aabort_conversation(cid, background=True)
            )
        else:
            waiter = in_thread(lambda: scheduler.aabort_task(task_id))
        if stop in ("idle", "conversation"):
            # Returns while the compaction still summarizes.
            waiter.join(10)
            assert not waiter.is_alive()
            found = rig.session.commit(lambda tx: tx.task(task_id))
            assert found.to_tree()["state"]["status"] == "running"
            assert found.to_tree()["abortRequested"] is False
        else:
            deadline = time.monotonic() + 10
            while not rig.session.commit(lambda tx: tx.task(task_id)).to_tree()[
                "abortRequested"
            ]:
                assert time.monotonic() < deadline
                time.sleep(0.01)
    finally:
        wire.release.set()
    outcome = rig.tracker.wait(task_id)["outcome"]
    waiter.join(10)
    assert not waiter.is_alive()
    if stop in ("idle", "conversation"):
        assert outcome["status"] == "completed"
        assert live(rig.session, cid) == {}
        return
    assert outcome == {"status": "aborted"}
    assert live(rig.session, cid) == {}
    assert "pi.compaction" not in [e["kind"] for e in rig.entries(cid)]
