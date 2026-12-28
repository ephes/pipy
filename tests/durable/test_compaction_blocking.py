"""DE29f1: blocking threshold compaction (Pi ``harness-compaction.test.ts``).

Ports Pi 1.5 "blocking threshold compaction", "keeps a generation waiting
on its blocking compaction across reopen", "starts no background compaction
after a blocking one in the same generation", "fails the run when its
blocking compaction faults", "sends the request when a blocking compaction
finds nothing under a policy changed after preparation" and the blocking
part of "per-model compaction overrides" to native: above ``contextWindow -
reserveTokens`` with a cut, preparation appends nothing, creates a
``pi.compaction`` its generation owns and waits for it in one commit; the
compaction appends its summary directly and the request is sent once
afterwards, also when the compaction declines, finds nothing, fails or
faults (native; Pi fails the run then); a directly aborted compaction fails
the run ``model_error``; a blocking summary wins over a background one. Esc (Pi: aborts both, the
compaction first) is the host's conversation abort, which reaches the
generation root since DE43c4.

The product drives the runs (``Product`` of the DE29c tests, its scheduler
also running ``pi.compaction``) over Memory and SQLite through the
``stores`` fixture, with dispatch-free reopens; the aborts and the
in-process reopen run on a plain store. The SIGKILL cuts are in
``test_compaction_blocking_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import FrameType
from typing import Any, cast

import pytest
from compaction_task_support import (
    Summarizer,
    Tracker,
    error,
    live,
    text,
    turns,
)
from generation_support import SPEC, Wire, seed
from generation_support import definition as generation
from test_compaction_busy import Product
from test_compaction_threshold import compactions, history
from test_inbox_boundaries import reopened_twice, state
from test_initial_submission_identity import stores  # noqa: F401

from pipy_harness.native.durable.agent import AgentChange, aconfigure
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import define_compaction
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, TaskQuery

SUMMARY = f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"
# The fixture model has a 128000-token window: the blocking threshold is at
# 500 tokens (Pi ``BLOCKING`` blocks at 700 of a 1000-token window).
BLOCKING = {
    "enabled": True,
    "reserveTokens": 127_500,
    "keepRecentTokens": 150,
    "backgroundTokens": 0,
}
RESERVE = {"reserveTokens": 127_500}
# About 686 estimated tokens: above the blocking threshold on its own, so
# the kept part (from the large input on) stays above it after the summary.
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
    made.policy = cast(Any, lambda: HarnessSettings(compaction=dict(BLOCKING)))
    return made


def use(product: Product, **compaction: Any) -> None:
    product.policy = cast(
        Any, lambda: HarnessSettings(compaction={**BLOCKING, **compaction})
    )


def kinds(seen: dict[str, Any]) -> list[str]:
    return [kind for _, kind, _ in seen["trace"]]


def body(call: tuple[str, dict[str, Any]]) -> str:
    return json.dumps(call[1]["body"])


async def rows(product: Product) -> dict[int, dict[str, Any]]:
    def read() -> dict[int, dict[str, Any]]:
        storage = product.p._session._owner.storage
        page = storage.scan_tasks(TaskQuery({}), 100)
        return {row.id: row.to_tree() for row in page.items}

    return cast(dict[int, dict[str, Any]], await product.p._read(read))


async def large_turn(product: Product) -> Any:
    sid = (await product.p.submit(text("u4", LARGE))).submission_id
    assert (await product.p.resume()).inspection.outcome == "completed"
    return sid


def test_waits_for_its_compaction_which_appends_the_summary_before_the_request(
    product: Product,
) -> None:
    async def exercise() -> None:
        wire = Wire()
        async with await history(product, wire) as p:
            product.summarizer.release.clear()
            sid = (await p.submit(text("u4", LARGE))).submission_id
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
                [task] = await compactions(product)
                seen = await state(p)
                generation_id = seen["latest"]
                assert task["owner"] == generation_id
                assert task["background"] is False
                assert task["input"] == {"reason": "threshold"}
                waiting = (await rows(product))[generation_id]["state"]
                assert waiting["status"] == "waiting"
                assert (waiting["on"], waiting["policy"]) == (
                    [task["id"]],
                    "allSettled",
                )
                checkpoint = waiting["checkpoint"]
                assert checkpoint["phase"] == "prepare"
                assert (checkpoint["compacted"], checkpoint["threshold"]) == (
                    task["id"],
                    True,
                )
                assert seen["live"]["compactions"] == [
                    {
                        "taskId": task["id"],
                        "trigger": "threshold",
                        "blocking": True,
                        "attempt": 1,
                    }
                ]
                # Nothing was appended before the wait, nothing requested.
                assert kinds(seen)[-1] == "pi.user"
                assert len(wire.calls) == 3
            finally:
                product.summarizer.release.set()
            assert (await running).inspection.outcome == "completed"
            outcome = await product.outcome(task["id"])
            assert outcome["status"] == "completed"
            seen = await state(p)
            assert kinds(seen)[-3:] == ["pi.user", "pi.compaction", "pi.assistant"]
            assert seen["trace"][-2][0] == outcome["result"]["entryId"]
            assert seen["trace"][-2][2] == (SUMMARY,)
            assert seen["submissions"][sid]["status"] == "done"
            assert seen["live"] == {}
            # The request was sent once, after the summary, which it starts
            # with; the summarized turns are gone, the large input kept.
            assert len(wire.calls) == 4
            sent = body(wire.calls[-1])
            assert "SUMMARY" in sent and "u4 " in sent and "u1 " not in sent
            # No second compaction, though the kept part is still above.
            assert len(product.summarizer.calls) == 1
            assert len(await compactions(product)) == 1
        assert await reopened_twice(product.path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_agent_appends_its_sections_after_the_summary(product: Product) -> None:
    """Pi "waits for its compaction, which appends the summary before the
    request" with a new section: preparation has a system entry to append
    but appends nothing before the wait; the prepare after it renders
    against the compacted context and appends one system entry after the
    summary."""

    from pipy_harness.native.durable.prompt import PromptSection

    shown: list[bool] = []

    async def extra(_prompt) -> str | None:
        return "EXTRA" if shown else None

    registry: Registry[Any] = Registry()
    registry.install(Extension("extra", sections=(PromptSection("extra", extra),)))

    async def exercise() -> None:
        wire = Wire()
        async with await product.open(wire, {}, AgentSource(registry)) as p:
            await product.turns("1", "2", "3")
            shown.append(True)
            product.summarizer.release.clear()
            await p.submit(text("u4", LARGE))
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(product.summarizer.entered.wait, 10)
                assert kinds(await state(p))[-1] == "pi.user"
            finally:
                product.summarizer.release.set()
            assert (await running).inspection.outcome == "completed"
            seen = await state(p)
            assert kinds(seen)[-4:] == [
                "pi.user",
                "pi.compaction",
                "pi.system",
                "pi.assistant",
            ]
            assert "EXTRA" in body(wire.calls[-1])
            assert len(product.summarizer.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_starts_no_background_compaction_after_a_blocking_one(
    product: Product,
) -> None:
    """Blocking at 500, background at 100 (Pi "starts no background
    compaction after a blocking one in the same generation")."""

    async def exercise() -> None:
        async with await history(product, Wire()):
            use(product, backgroundTokens=400)
            await large_turn(product)
            assert len(product.summarizer.calls) == 1
            [task] = await compactions(product)
            assert "owner" in task

    asyncio.run(asyncio.wait_for(exercise(), 60))


class Changing:
    """Blocking for the generation's threshold, nothing to compact for the
    compaction's selection (Pi: a policy changed after preparation)."""

    def __call__(self) -> HarnessSettings:
        frame: FrameType | None = sys._getframe(1)
        while frame is not None:
            code = frame.f_code
            if code.co_name == "select" and code.co_filename.endswith(
                "compaction_task.py"
            ):
                return HarnessSettings(
                    compaction={**BLOCKING, "keepRecentTokens": 100_000}
                )
            frame = frame.f_back
        return HarnessSettings(compaction=dict(BLOCKING))


@pytest.mark.parametrize("found", ["declined", "nothing"])
def test_sends_the_request_when_its_compaction_completes_without_a_summary(
    product: Product, found: str
) -> None:
    """Pi "sends the request anyway when its compaction declines" and "sends
    the request when a blocking compaction finds nothing under a policy
    changed after preparation"."""

    async def exercise() -> None:
        wire = Wire()
        agent = None
        registry: Any = None
        if found == "declined":
            hooks: Registry[Any] = Registry()
            hooks.install(
                Extension(
                    "decline",
                    hooks=(
                        Hook(
                            "pi.compaction",
                            {"beforeCompact": lambda *_: {"decline": True}},
                        ),
                    ),
                )
            )
            agent, registry = AgentSource(hooks), {}
        else:
            product.policy = cast(Any, Changing())
        p = await product.open(wire, registry, agent)
        async with p:
            await product.turns("1", "2", "3")
            calls = len(wire.calls)
            sid = await large_turn(product)
            [task] = await compactions(product)
            outcome = await product.outcome(task["id"])
            assert outcome == {"status": "completed", "result": {}}
            assert product.summarizer.calls == []
            seen = await state(p)
            assert "pi.compaction" not in kinds(seen)
            assert seen["submissions"][sid]["status"] == "done"
            assert len(wire.calls) == calls + 1
            assert "u1 " in body(wire.calls[-1])
            assert seen["live"] == {}

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("cause", ["failed", "faulted"])
def test_sends_the_request_on_the_full_context_when_its_compaction_fails(
    product: Product, cause: str
) -> None:
    """Native: a failed or faulted compaction leaves the session usable. Pi
    "fails the run with the compaction's error, without a request, when its
    compaction fails"; here the request goes out once on the unchanged
    context, and the failure stays recorded."""

    async def exercise() -> None:
        if cause == "failed":
            product.summarizer.answers = [error(400, "bad request")]
        else:
            # The settings source breaks in select: the phase faults.
            reads: list[bool] = []

            def breaking() -> HarnessSettings:
                reads.append(True)
                if len(reads) > 1:
                    frame: FrameType | None = sys._getframe(1)
                    while frame is not None:
                        if frame.f_code.co_name == "select":
                            raise RuntimeError("settings broke")
                        frame = frame.f_back
                return HarnessSettings(compaction=dict(BLOCKING))

            product.policy = cast(Any, breaking)
        wire = Wire()
        async with await history(product, wire) as p:
            sid = (await p.submit(text("u4", LARGE))).submission_id
            await p.resume()
            [task] = await compactions(product)
            outcome = await product.outcome(task["id"])
            assert outcome["status"] == cause
            seen = await state(p)
            assert seen["submissions"][sid]["status"] == "done"
            message = outcome["error"]["message"]
            if cause == "failed":
                assert message.startswith("Summarization failed:")
            # One request with the whole history, no second compaction.
            assert len(wire.calls) == 4
            assert "u1 " in body(wire.calls[-1])
            assert "pi.compaction" not in kinds(seen)
            assert seen["live"] == {
                "compactionFailure": {
                    "taskId": task["id"],
                    "trigger": "threshold",
                    "error": message,
                }
            }
        assert await reopened_twice(product.path, {}) == seen

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("key", ["openai/gpt-test", "openai/other"])
def test_applies_the_model_override_to_the_blocking_threshold(
    product: Product, key: str
) -> None:
    async def exercise() -> None:
        # Harness-wide: blocking only above the full window.
        use(product, reserveTokens=0, modelOverrides={key: {"reserveTokens": 127_500}})
        async with await history(product, Wire()):
            await large_turn(product)
            tasks = await compactions(product)
            assert len(tasks) == (1 if key == "openai/gpt-test" else 0)
            assert all("owner" in task for task in tasks)

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize(
    ("conversation", "count"),
    [
        (None, 1),
        ({"enabled": False}, 0),
        (
            {
                "enabled": False,
                "modelOverrides": {"openai/gpt-test": {"enabled": True}},
            },
            1,
        ),
        ({"reserveTokens": 0}, 1),
        ({"modelOverrides": {"openai/gpt-test": {"reserveTokens": 0}}}, 0),
    ],
)
def test_the_conversation_s_settings_decide_the_blocking_threshold(
    product: Product, conversation: dict[str, Any] | None, count: int
) -> None:
    """Pi 1.12 "lets the conversation's enabled: false beat the harness's
    model override, and its own model override beat that"."""

    async def exercise() -> None:
        use(
            product,
            reserveTokens=0,
            modelOverrides={"openai/gpt-test": {"enabled": True, **RESERVE}},
        )
        async with await history(product, Wire()) as p:
            change = AgentChange(compaction=conversation)
            await p._session.acommit(
                lambda tx: aconfigure(tx, p._conversation_id, change)
            )
            await large_turn(product)
            assert len(await compactions(product)) == count

    asyncio.run(asyncio.wait_for(exercise(), 60))


# ─── Plain store: aborts and reopen ──────────────────────────────────────


class Rig:
    """A plain store running a fixture generation and ``pi.compaction``."""

    def __init__(self, kind: str, tmp_path: Path) -> None:
        self.kind, self.tmp_path = kind, tmp_path
        self.path = tmp_path / "session.sqlite"
        self.memory = MemoryStorage()
        self.session = Session(
            self.memory
            if kind == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.tracker = Tracker(self.session)
        self.summarizer = Summarizer()
        self.wire = Wire()
        self.generation = generation(tmp_path, self.wire)
        self.compaction = define_compaction(
            SPEC,
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=self.summarizer,
            settings=HarnessSettings(compaction=dict(BLOCKING)),
        )
        self.scheduler: TaskScheduler | None = None

    def start(self) -> tuple[int, int]:
        """Three turns and a large input, then the generation."""
        self.summarizer.release.clear()
        snapshot = seed(self.tmp_path)
        cid, _, task_id = admit_large(self.session, self.generation, snapshot)
        self.run()
        assert self.summarizer.entered.wait(10)
        return cid, task_id

    def run(self) -> None:
        self.scheduler = TaskScheduler(self.session, [self.generation, self.compaction])
        self.scheduler.open()
        self.scheduler.resume()

    def reopen(self) -> None:
        self.session.close(timeout=10)
        if self.kind == "memory":
            fresh = MemoryStorage()
            with self.memory._lock:
                fresh._state = self.memory._state
            self.memory = fresh
            self.session = Session(fresh)
        else:
            self.session = Session(open_sqlite_storage(str(self.path), mode="open"))
        self.tracker = Tracker(self.session)

    def row(self, task_id: int) -> dict[str, Any]:
        found = self.session.commit(lambda tx: tx.task(task_id))
        assert found is not None
        return cast(dict[str, Any], found.to_tree())

    def compaction_id(self) -> int:
        page = self.session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 100))
        [task_id] = [r.id for r in page.items if r.to_tree()["kind"] == "pi.compaction"]
        return task_id

    def kinds(self, cid: int) -> list[str]:
        page = self.session.commit(
            lambda tx: tx.scan_entries(
                EntryQuery({"conversationId": cid, "order": "ascending"}), 100
            )
        )
        return [str(record.to_tree()["kind"]) for record in page.items]

    def wait(self, task_id: int) -> dict[str, Any]:
        deadline = time.monotonic() + 20
        while (row := self.row(task_id))["state"]["status"] != "terminal":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return cast(dict[str, Any], row["state"]["outcome"])


def admit_large(session: Session, task: Any, snapshot: Any) -> tuple[int, int, int]:
    """Pi ``history`` plus a large input: three turns, then ``u4`` and its
    generation."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import message_entry

    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    turns(session, cid, "1", "2", "3")
    draft = message_entry(AgentUserMessage(ProductContent(text("u4", LARGE))))
    source = session.commit(lambda tx: tx.append_entry(cid, draft))
    task_id = session.commit(
        lambda tx: tx.create_task(
            task,
            encode_canonical(snapshot),
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
    )
    return cid, source.id, task_id


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Rig]:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.summarizer.release.set()
    made.session.close(timeout=10)


def test_fails_the_generation_when_its_compaction_is_aborted_directly(
    rig: Rig,
) -> None:
    cid, generation_id = rig.start()
    compaction_id = rig.compaction_id()
    scheduler = rig.scheduler
    assert scheduler is not None
    aborting = threading.Thread(
        target=lambda: asyncio.run(scheduler.aabort_task(compaction_id)), daemon=True
    )
    aborting.start()
    deadline = time.monotonic() + 10
    while not rig.row(compaction_id)["abortRequested"]:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    rig.summarizer.release.set()
    assert rig.wait(compaction_id) == {"status": "aborted"}
    aborting.join(10)
    assert rig.wait(generation_id) == {
        "status": "failed",
        "error": {
            "message": "Compaction was aborted",
            "detail": {"reason": "model_error"},
        },
    }
    # Aborting is not a failure; no request, nothing appended.
    assert live(rig.session, cid) == {}
    assert len(rig.wire.calls) == 0
    assert rig.kinds(cid)[-1] == "pi.user"


def test_a_conversation_abort_aborts_the_waiting_generation(rig: Rig) -> None:
    """Esc (Pi "is aborted with its generation by Esc, before the
    generation's abort handler"): the host's conversation abort of an
    ownerless conversation marks the generation root and its blocking
    compaction in one commit (DE43c4: the plain mark grants the generation
    its cleanup authority). The compaction ends ``aborted`` first, then the
    generation's abort handler ends the run ``aborted``; no request is sent
    and nothing is appended. Before DE43c4 the mark refused."""

    cid, generation_id = rig.start()
    compaction_id = rig.compaction_id()
    scheduler = rig.scheduler
    assert scheduler is not None
    failures: list[BaseException] = []

    def abort() -> None:
        try:
            asyncio.run(scheduler.aabort_conversation(cid))
        except BaseException as error:  # noqa: BLE001 - reported below
            failures.append(error)

    aborting = threading.Thread(target=abort, daemon=True)
    aborting.start()
    deadline = time.monotonic() + 10
    while not rig.row(generation_id)["abortRequested"]:
        assert not failures, failures
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert rig.row(compaction_id)["abortRequested"] is True
    rig.summarizer.release.set()
    aborting.join(10)
    assert not aborting.is_alive()
    assert failures == []
    assert rig.wait(compaction_id) == {"status": "aborted"}
    assert rig.wait(generation_id) == {"status": "aborted"}
    assert rig.row(compaction_id)["state"]["status"] == "terminal"
    assert len(rig.wire.calls) == 0
    assert rig.kinds(cid)[-1] == "pi.user"
    assert live(rig.session, cid) == {}


def test_a_blocking_summary_wins_over_a_background_one(rig: Rig) -> None:
    """Pi "wins over a background compaction still in flight, which then
    settles stale": a background compaction selected before the next input
    sleeps in its retry backoff while the generation compacts blocking at a
    later cut; its summary, admitted afterwards, settles ``stale``."""

    from pipy_harness.native.agent.content import ProductContent, TextContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentUserMessage,
    )
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.compaction_task import create_compaction
    from pipy_harness.native.durable.generation import message_entry

    rig.compaction = define_compaction(
        SPEC,
        auth_path=rig.tmp_path / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=rig.summarizer,
        settings=HarnessSettings(
            compaction=dict(BLOCKING),
            retry={"enabled": True, "maxRetries": 2, "baseDelayMs": 1500},
        ),
    )
    rig.summarizer.answers = [
        error(503, "overloaded"),
        {"content": "BLOCKING"},
        {"content": "BACKGROUND"},
    ]
    session = rig.session
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    turns(session, cid, "1", "2", "3")
    user = message_entry(AgentUserMessage(ProductContent(text("u4", LARGE))))
    session.commit(lambda tx: tx.append_entry(cid, user))
    background = session.commit(
        lambda tx: create_compaction(tx, rig.compaction, cid, "threshold")
    )
    rig.run()
    deadline = time.monotonic() + 10
    while rig.row(background)["state"]["status"] != "sleeping":
        assert time.monotonic() < deadline
        time.sleep(0.01)
    for message in (
        AgentAssistantMessage.from_blocks([TextContent(text("a4", 100))]),
        AgentUserMessage(ProductContent(text("u5", LARGE))),
    ):
        draft: dict[str, Any] = message_entry(message)

        def append(tx: Any, draft: dict[str, Any] = draft) -> Any:
            return tx.append_entry(cid, draft)

        session.commit(append)
    snapshot = seed(rig.tmp_path)
    generation_id = session.commit(
        lambda tx: tx.create_task(
            rig.generation,
            encode_canonical(snapshot),
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
    )
    assert rig.wait(generation_id)["status"] == "completed"
    assert "BLOCKING" in body(rig.wire.calls[-1])
    queued = rig.wait(background)
    assert queued["status"] == "completed"
    written = session.commit(lambda tx: tx.submission(queued["result"]["submissionId"]))
    assert written is not None
    row = written.to_tree()
    assert (row["status"], row["reason"]) == ("unanswered", "stale")
    assert rig.kinds(cid).count("pi.compaction") == 1
    assert len(rig.summarizer.calls) == 3
    assert live(rig.session, cid) == {}


def test_keeps_the_generation_waiting_across_reopen(rig: Rig) -> None:
    """Pi "keeps a generation waiting on its blocking compaction across
    reopen": the reopened compaction resends its request once, then the
    generation sends its own once."""

    cid, generation_id = rig.start()
    compaction_id = rig.compaction_id()
    closing = threading.Thread(target=rig.reopen, daemon=True)
    closing.start()
    rig.summarizer.release.set()
    closing.join(20)
    assert not closing.is_alive()
    waiting = rig.row(generation_id)["state"]
    assert waiting["status"] == "waiting"
    assert waiting["on"] == [compaction_id]
    calls = len(rig.summarizer.calls)
    rig.run()
    assert rig.wait(compaction_id)["status"] == "completed"
    assert rig.wait(generation_id)["status"] == "completed"
    assert len(rig.summarizer.calls) == calls + 1
    assert len(rig.wire.calls) == 1
    assert rig.kinds(cid)[-2:] == ["pi.compaction", "pi.assistant"]
    assert live(rig.session, cid) == {}
