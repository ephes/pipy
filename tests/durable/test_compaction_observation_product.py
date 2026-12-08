"""DE29g: threshold compaction status in product conversation views.

Ports the view halves of Pi 1.5 "lists a background compaction in the
preparation commit, with the entries it appends", "records a failure in
pi.live, in the commit that ends the compaction" (threshold trigger) and the
blocking status Pi's Esc case reads, to product runs over Memory and SQLite
(the ``stores`` fixture), each with a view attached to the reopened store.

Native difference: native appends an agent's ``pi.system`` entries in their
own commit before the preparation commit (DE29e decision 2), so the value
that lists the background compaction appends no entry; the product here
has no agent, and its run's user entry is appended by the earlier run-start
commit.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import error, text
from generation_support import Wire
from test_compaction_blocking import BLOCKING
from test_compaction_busy import Product
from test_compaction_observation import History, ended, listed, live_of
from test_compaction_threshold import BACKGROUND, LARGE, compactions, history
from test_initial_submission_identity import stores  # noqa: F401

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import HarnessSettings


def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: Any) -> Product:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Product(tmp_path, monkeypatch)
    made.policy = cast(Any, lambda: HarnessSettings(compaction=dict(policy)))
    return made


async def attach(product: Product) -> History:
    session, cid = product.p._session, product.p._conversation_id
    return await asyncio.to_thread(History, session, cid)


async def reopened(product: Product) -> dict[str, Any]:
    """``pipy.live`` as a view of the reopened store shows it first."""
    p = await api.open_durable_product_session(product.path, workspace=product.tmp_path)
    async with p:
        session, cid = p._session, p._conversation_id
        observed = await asyncio.to_thread(History, session, cid)
        observed.detach()
        return live_of(observed.views[0])


def test_lists_a_background_compaction_in_the_preparation_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores: Any,  # noqa: F811
) -> None:
    product = make(tmp_path, monkeypatch, BACKGROUND)

    async def exercise() -> None:
        async with await history(product, Wire()) as p:
            views = await attach(product)
            product.summarizer.release.clear()
            await p.submit(text("u4", LARGE))
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
                [task] = await compactions(product)
            finally:
                product.summarizer.release.set()
            assert (await running).inspection.outcome == "completed"
            assert (await product.outcome(task["id"]))["status"] == "completed"
            await asyncio.to_thread(
                views.wait,
                lambda view: view.entries[-1].to_tree()["kind"] == "pi.compaction",
            )
            views.detach()
            states = views.live()
            start = listed(states, task["id"])
            assert states[start]["compactions"] == [
                {
                    "taskId": task["id"],
                    "trigger": "threshold",
                    "blocking": False,
                    "attempt": 1,
                }
            ]
            # The preparation commit appends nothing (native difference
            # above); the user entry precedes it, the answer follows it.
            assert views.kinds(start) == []
            before = [k for i in range(1, start) for k in views.kinds(i)]
            assert before[-1] == "pi.user"
            end = ended(states, task["id"])
            after = [k for i in range(start + 1, end) for k in views.kinds(i)]
            assert after == ["pi.assistant"]
            # The summary is appended in the commit that drops the status.
            assert views.kinds(end) == ["pi.compaction"]
            assert states[end] == {}
        assert await reopened(product) == {}

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_records_a_threshold_failure_in_the_value_that_ends_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores: Any,  # noqa: F811
) -> None:
    product = make(tmp_path, monkeypatch, BACKGROUND)
    product.summarizer.answers = [error(400, "bad request")]

    async def exercise() -> None:
        async with await history(product, Wire()) as p:
            views = await attach(product)
            await p.submit(text("u4", LARGE))
            assert (await p.resume()).inspection.outcome == "completed"
            [task] = await compactions(product)
            result = await product.outcome(task["id"])
            assert result["status"] == "failed"
            recorded = {
                "taskId": task["id"],
                "trigger": "threshold",
                "error": result["error"]["message"],
            }
            await asyncio.to_thread(
                views.wait, lambda view: "compactionFailure" in live_of(view)
            )
            views.detach()
            states = views.live()
            assert states[ended(states, task["id"])] == {"compactionFailure": recorded}
            assert states[-1] == {"compactionFailure": recorded}
        # A late joiner of the reopened store starts with it.
        assert await reopened(product) == {"compactionFailure": recorded}

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_lists_a_blocking_compaction_until_its_summary_precedes_the_answer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stores: Any,  # noqa: F811
) -> None:
    product = make(tmp_path, monkeypatch, BLOCKING)

    async def exercise() -> None:
        async with await history(product, Wire()) as p:
            views = await attach(product)
            product.summarizer.release.clear()
            await p.submit(text("u4", LARGE))
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
                [task] = await compactions(product)
                # A late joiner sees the blocking compaction summarizing.
                late = await asyncio.to_thread(History, p._session, p._conversation_id)
                late.detach()
                status = {
                    "taskId": task["id"],
                    "trigger": "threshold",
                    "blocking": True,
                    "attempt": 1,
                }
                assert live_of(late.views[0]) == {"compactions": [status]}
            finally:
                product.summarizer.release.set()
            assert (await running).inspection.outcome == "completed"
            await asyncio.to_thread(
                views.wait,
                lambda view: view.entries[-1].to_tree()["kind"] == "pi.assistant",
            )
            views.detach()
            states = views.live()
            start = listed(states, task["id"])
            assert states[start] == {"compactions": [status]}
            # The waiting commit appends nothing; the summary is appended
            # in the commit that drops the status, before the answer.
            assert views.kinds(start) == []
            end = ended(states, task["id"])
            assert views.kinds(end) == ["pi.compaction"]
            after = [k for i in range(end + 1, len(states)) for k in views.kinds(i)]
            assert after == ["pi.assistant"]
        assert await reopened(product) == {}

    asyncio.run(asyncio.wait_for(exercise(), 60))
