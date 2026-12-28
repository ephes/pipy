"""DE43c5: durable configuration on the async and sync SDK.

Pi durable v1.5.0 (f9a26365): ``Conversation.configure`` writes ``pi.agent``
in one commit and the generation reads it at its next prepare;
``HarnessSettings`` (queue modes, compaction, retry) are read at every
resolution. The product keeps the host-set fields in one session document
(``pipy.product.settings``): queue modes are read inside each inbox
boundary's commit, the thinking level, auto-compaction and auto-retry at the
next prepare or charged attempt. A model change rebinds the header's
selection while nothing is live and refuses ``busy`` otherwise.

Memory and SQLite through the ``stores`` fixture; RPC and the SIGKILL cuts
are in ``test_product_configure_modes.py``.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import replace

import pytest
from compaction_task_support import text
from generation_support import SPEC, JsonResponse
from test_compaction_threshold import BACKGROUND, LARGE
from test_inbox_boundaries import Script
from test_initial_submission_identity import stores  # noqa: F401
from test_run_ownership import NONCE, fail_a_answer_b
from test_submission_settlement import Failing
from test_sync_product_session import texts

from pipy_harness.native.durable.agent import AgentChange, aconfigure
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.inspection_read import peek_document, tasks
from pipy_harness.native.durable.product_settings import SETTINGS
from pipy_harness.sdk import (
    DurableConfiguration,
    DurableProductError,
    DurableProviderProfile,
    HarnessSettings,
    create_durable_product_session,
    create_durable_sync_session,
    open_durable_product_session,
)

pytestmark = pytest.mark.usefixtures("stores")

REASONING = replace(SPEC, reasoning=True)
OTHER = replace(SPEC, model_id="gpt-other", display_name="Other")
FAST_RETRY = GenerationRetry(True, 3, 0, 0)


def make_profile(root, wire, spec=SPEC, **options):
    return DurableProviderProfile(
        spec,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        **options,
    )


async def create(root, wire, spec=SPEC, **options):
    settings = options.pop("settings", None)
    return await create_durable_product_session(
        root / "product.sqlite",
        workspace=root,
        profile=make_profile(root, wire, spec, **options),
        tools={},
        **({} if settings is None else {"settings": settings}),
    )


async def reopen(root, wire, spec=SPEC, **options):
    return await open_durable_product_session(
        root / "product.sqlite",
        workspace=root,
        profile=make_profile(root, wire, spec, **options),
        tools={},
    )


async def settings_document(product):
    def read():
        found = peek_document(product._session._owner.storage, SETTINGS, None)
        return None if found is None else found["value"]

    return await product._read(read)


def users(wire, index):
    return [text for role, text in wire.texts(index) if role == "user"]


async def queued_while_running(product, wire, control, change):
    """``first`` holds its provider request while two inputs queue through
    ``control`` and ``change`` configures; the resume runs to rest."""
    await product.submit("first")
    wire.gate.clear()
    running = asyncio.create_task(product.resume())
    try:
        assert await asyncio.to_thread(wire.reached.wait, 5)
        await getattr(product, control)("a")
        await getattr(product, control)("b")
        if change:
            assert await product.configure(**change) is None
    finally:
        wire.gate.set()
    return await running


@pytest.mark.parametrize(
    ("control", "field"),
    [("follow_up", "follow_up_mode"), ("steer", "steering_mode")],
)
@pytest.mark.parametrize("mode", [None, "all"])
def test_queue_mode_set_while_running_applies_at_the_boundary(
    tmp_path, control, field, mode
):
    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            change = {} if mode is None else {field: mode}
            result = await queued_while_running(product, wire, control, change)
            assert result.inspection.outcome == "completed"
            if mode == "all":
                # Both queued inputs reach the next request together.
                assert texts(result.completed) == ["first", "done", "a", "b", "done"]
                assert len(wire.bodies) == 2
                assert users(wire, 1)[-2:] == ["a", "b"]
            else:
                assert texts(result.completed) == [
                    "first",
                    "done",
                    "a",
                    "done",
                    "b",
                    "done",
                ]
                assert len(wire.bodies) == 3
            configured = await product.configuration()
            assert getattr(configured, field) == (mode or "one-at-a-time")

    asyncio.run(asyncio.wait_for(run(), 30))


def test_queue_modes_survive_a_reopen(tmp_path):
    async def run():
        async with await create(tmp_path, Script()) as product:
            await product.configure(follow_up_mode="all", steering_mode="all")
            assert await settings_document(product) == {
                "steeringMode": "all",
                "followUpMode": "all",
            }
        wire = Script()
        async with await reopen(tmp_path, wire) as product:
            configured = await product.configuration()
            assert (configured.steering_mode, configured.follow_up_mode) == (
                "all",
                "all",
            )
            result = await queued_while_running(product, wire, "follow_up", {})
            assert texts(result.completed) == ["first", "done", "a", "b", "done"]
            assert len(wire.bodies) == 2

    asyncio.run(asyncio.wait_for(run(), 30))


def test_thinking_reaches_the_next_request_and_survives_a_reopen(tmp_path):
    async def run():
        wire = Script()
        async with await create(tmp_path, wire, REASONING) as product:
            assert (await product.configuration()).thinking == "off"
            await product.submit("first")
            await product.resume()
            assert "reasoning_effort" not in wire.bodies[0]
            await product.configure(thinking="high")
            assert (await product.configuration()).thinking == "high"
            await product.submit("second")
            await product.resume()
            assert wire.bodies[1]["reasoning_effort"] == "high"
        wire = Script()
        async with await reopen(tmp_path, wire, REASONING) as product:
            assert (await product.configuration()).thinking == "high"
            await product.submit("third")
            await product.resume()
            assert wire.bodies[0]["reasoning_effort"] == "high"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_thinking_set_while_a_request_runs_reaches_the_next_turn(tmp_path):
    """The prepared request keeps its level; the run's next prepare reads
    the new one (Pi: read at prepare)."""

    async def run():
        from test_product_session import tools

        wire = Script(tool_at={0})
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=make_profile(tmp_path, wire, REASONING, thinking="low"),
            tools=tools(tmp_path),
        ) as product:
            await product.submit("first")
            wire.gate.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                await product.configure(thinking="high")
            finally:
                wire.gate.set()
            result = await running
            assert result.inspection.outcome == "completed"
        assert [body.get("reasoning_effort") for body in wire.bodies] == [
            "low",
            "high",
        ]

    asyncio.run(asyncio.wait_for(run(), 30))


class Unavailable(Script):
    """Answer HTTP 503 (retryable) on the first request."""

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        if len(self.bodies) == 1:
            return JsonResponse(503, {"error": {"message": "Service Unavailable"}})
        return response


@pytest.mark.parametrize("auto_retry", [None, False])
def test_auto_retry_off_ends_a_failing_run_after_one_attempt(tmp_path, auto_retry):
    async def run():
        wire = Unavailable()
        async with await create(tmp_path, wire, retry=FAST_RETRY) as product:
            assert (await product.configuration()).auto_retry is True
            if auto_retry is not None:
                await product.configure(auto_retry=auto_retry)
                assert (await product.configuration()).auto_retry is False
            await product.submit("first")
            result = await product.resume()
        if auto_retry is None:
            assert (result.inspection.outcome, len(wire.bodies)) == ("completed", 2)
        else:
            assert (result.inspection.outcome, len(wire.bodies)) == ("failed", 1)

    asyncio.run(asyncio.wait_for(run(), 30))


def test_auto_compaction_on_starts_the_threshold_compaction(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))

    async def compactions(product):
        rows = await product._read(lambda: tasks(product._session._owner.storage))
        return [row for row in rows if row["kind"] == "pi.compaction"]

    async def run():
        settings = HarnessSettings(compaction={**BACKGROUND, "enabled": False})
        async with await create(tmp_path, Script(), settings=settings) as product:
            assert (await product.configuration()).auto_compaction is False
            for label in ("1", "2", "3"):
                await product.submit(label)
                await product.resume()
            await product.submit(text("u4", LARGE))
            await product.resume()
            assert await compactions(product) == []
            await product.configure(auto_compaction=True)
            assert (await product.configuration()).auto_compaction is True
            await product.submit(text("u5", LARGE))
            await product.resume()
            assert len(await compactions(product)) == 1
            # The conversation's own setting (Pi 1.12) beats the session's.
            change = AgentChange(compaction={"enabled": False})
            await product._session.acommit(
                lambda tx: aconfigure(tx, product._conversation_id, change)
            )
            assert (await product.configuration()).auto_compaction is False

    asyncio.run(asyncio.wait_for(run(), 60))


def test_model_change_idle_rebinds_the_header_selection(tmp_path):
    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await product.submit("first")
            first = await product.resume()
            await product.configure(profile=make_profile(tmp_path, wire, OTHER))
            configured = await product.configuration()
            assert (configured.provider, configured.model) == ("openai", "gpt-other")
            await product.submit("second")
            second = await product.resume()
            assert second.inspection.outcome == "completed"
            assert [body["model"] for body in wire.bodies] == [
                "gpt-test",
                "gpt-other",
            ]
            assert texts(second.completed) == ["first", "done", "second", "done"]
            header = await product._read(product._header)
            assert header["selection"][:2] == ["openai", "gpt-other"]
            assert [b["selection"][:2] for b in header["bindings"]] == [
                ["openai", "gpt-test"]
            ]
            # The same profile again writes nothing.
            await product.configure(profile=make_profile(tmp_path, wire, OTHER))
            assert await product._read(product._header) == header
        with pytest.raises(DurableProductError, match="incompatible"):
            await reopen(tmp_path, Script())
        wire = Script()
        async with await reopen(tmp_path, wire, OTHER) as product:
            # The run before the change still reads and inspects.
            inspected = await product.inspect(first.task_id)
            assert inspected.outcome == "completed"
            await product.submit("third")
            third = await product.resume()
            assert texts(third.completed)[-2:] == ["third", "done"]
            assert wire.bodies[0]["model"] == "gpt-other"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_model_change_refuses_busy_while_a_run_is_live(tmp_path):
    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            before = await product._read(product._header)
            await product.submit("first")
            # Admitted but not resumed: the run is live.
            with pytest.raises(DurableProductError, match="busy"):
                await product.configure(profile=make_profile(tmp_path, wire, OTHER))
            wire.gate.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                with pytest.raises(DurableProductError, match="busy"):
                    await product.configure(
                        profile=make_profile(tmp_path, wire, OTHER),
                        follow_up_mode="all",
                    )
            finally:
                wire.gate.set()
            await running
            after = await product._read(product._header)
            assert after["selection"] == before["selection"]
            assert "bindings" not in after
            # The refused call wrote no setting either.
            assert await settings_document(product) is None

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_retry_of_a_run_before_the_model_change_refuses(tmp_path):
    async def run():
        wire = Failing(fail_at=(0,))
        async with await create(tmp_path, wire) as product:
            a, _ = await fail_a_answer_b(product)
            await product.configure(profile=make_profile(tmp_path, wire, OTHER))
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.authorize_retry(a.generation_task_id, nonce=NONCE)
            rows = await product._read(lambda: tasks(product._session._owner.storage))
            assert len(rows) == 2

    asyncio.run(asyncio.wait_for(run(), 30))


def test_configure_refuses_bad_values_and_options_before_writing(tmp_path):
    async def run():
        async with await create(tmp_path, Script()) as product:
            for bad in (
                {"steering_mode": "some"},
                {"follow_up_mode": 1},
                {"auto_compaction": "yes"},
                {"auto_retry": 0},
                {"thinking": "extreme"},
                {"profile": "gpt-other"},
            ):
                with pytest.raises(DurableProductError, match="invalid_request"):
                    await product.configure(**bad)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.configure(model="x")
            assert await settings_document(product) is None
            # Nothing given changes nothing.
            assert await product.configure() is None
            assert await settings_document(product) is None
            configured = await product.configuration()
            assert configured == DurableConfiguration(
                provider="openai",
                model="gpt-test",
                thinking="off",
                steering_mode="one-at-a-time",
                follow_up_mode="one-at-a-time",
                auto_compaction=False,
                auto_retry=True,
            )

    asyncio.run(asyncio.wait_for(run(), 30))


def test_sync_configure_from_another_thread_while_running(tmp_path):
    wire = Script()
    with create_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=make_profile(tmp_path, wire),
        tools={},
    ) as session:
        session.submit("first")
        wire.gate.clear()
        results = []
        runner = threading.Thread(target=lambda: results.append(session.resume()))
        runner.start()
        try:
            assert wire.reached.wait(5)
            session.follow_up("a")
            session.follow_up("b")
            assert session.configure(follow_up_mode="all") is None
            assert session.configuration().follow_up_mode == "all"
        finally:
            wire.gate.set()
        runner.join(20)
        assert not runner.is_alive()
        assert texts(results[0].completed) == ["first", "done", "a", "b", "done"]
        with pytest.raises(DurableProductError, match="invalid_request"):
            session.configure(steering_mode="some")


def _changed(publication, kind):
    from pipy_harness.native.durable.tx import DocumentChanged

    return any(
        type(change) is DocumentChanged and change.record.to_tree()["kind"] == kind
        for change in publication.changes
    )


def test_settings_are_adopted_before_their_commit_releases_the_line(tmp_path):
    """A read ordered after the settings commit (the scheduler's next charge)
    sees the new value, also before ``configure`` returns."""

    async def run():
        async with await create(tmp_path, Script()) as product:
            seen = []

            def stored(publication):
                if _changed(publication, SETTINGS.kind):
                    seen.append(product._config.stored.get("autoRetry"))

            product._session._follow_commits(stored)
            await product.configure(auto_retry=False)
            assert seen == [False]

    asyncio.run(asyncio.wait_for(run(), 30))


def test_auto_compaction_off_wins_over_a_model_override(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))

    async def run():
        override = {"openai/gpt-test": {"enabled": True}}
        settings = HarnessSettings(
            compaction={**BACKGROUND, "enabled": False, "modelOverrides": override}
        )
        async with await create(tmp_path, Script(), settings=settings) as product:
            # The model's override decides until the switch is set.
            assert (await product.configuration()).auto_compaction is True
            await product.configure(auto_compaction=False)
            assert (await product.configuration()).auto_compaction is False
            for label in ("1", "2", "3"):
                await product.submit(label)
                await product.resume()
            await product.submit(text("u4", LARGE))
            await product.resume()
            rows = await product._read(lambda: tasks(product._session._owner.storage))
            assert [row for row in rows if row["kind"] == "pi.compaction"] == []

    asyncio.run(asyncio.wait_for(run(), 60))


def test_configuration_during_a_model_change_reads_one_revision(tmp_path):
    """Between the rebind commit and the product's own bookkeeping, a
    concurrent ``configuration`` reports the new selection with its own
    profile's thinking level."""
    higher = replace(REASONING, model_id="gpt-other")

    async def run():
        wire = Script()
        async with await create(tmp_path, wire, REASONING, thinking="low") as product:
            armed, seen = [], []
            read = product._read

            async def reading(job):
                if armed:
                    armed.clear()
                    seen.append(await product.configuration())
                return await read(job)

            product._read = reading
            product._session._follow_commits(
                lambda publication: (
                    armed.append(True)
                    if _changed(publication, "pipy.product.binding")
                    else None
                )
            )
            profile = make_profile(tmp_path, wire, higher, thinking="high")
            await product.configure(profile=profile)
            assert [(c.model, c.thinking) for c in seen] == [("gpt-other", "high")]
            assert (await product.configuration()).thinking == "high"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_refused_model_change_leaves_the_bound_profile(tmp_path):
    """Two model changes queued while the first model is bound: the first
    commits, a submission makes the second (to a third model) refuse
    ``busy``, and the configuration and the next request keep the first
    change's profile."""
    higher = replace(REASONING, model_id="gpt-other")
    third = replace(REASONING, model_id="gpt-third")

    async def run():
        wire = Script()
        async with await create(tmp_path, wire, REASONING, thinking="low") as product:
            high = make_profile(tmp_path, wire, higher, thinking="high")
            low = make_profile(tmp_path, wire, third, thinking="low")
            await product.configure(profile=high)
            await product.submit("first")
            # The second change passed its own idle check before the first
            # committed; under the control it finds the run live.
            with pytest.raises(DurableProductError, match="busy"):
                await product._owned(lambda: product._config._rebind_model(low, {}))
            configured = await product.configuration()
            assert (configured.model, configured.thinking) == ("gpt-other", "high")
            await product.resume()
            assert wire.bodies[0]["reasoning_effort"] == "high"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_queued_change_to_the_bound_model_only_stores_its_fields(tmp_path):
    """Two model changes to the same model queued while the first model is
    bound: the second finds it bound under the control, stores only its
    settings and keeps the first change's profile and header."""
    higher = replace(REASONING, model_id="gpt-other")

    async def run():
        wire = Script()
        async with await create(tmp_path, wire, REASONING, thinking="low") as product:
            high = make_profile(tmp_path, wire, higher, thinking="high")
            low = make_profile(tmp_path, wire, higher, thinking="low")
            await product.configure(profile=high)
            header = await product._read(product._header)
            await product._owned(
                lambda: product._config._rebind_model(low, {"followUpMode": "all"})
            )
            assert await product._read(product._header) == header
            configured = await product.configuration()
            assert (configured.thinking, configured.follow_up_mode) == ("high", "all")
            await product.submit("first")
            await product.resume()
            assert wire.bodies[0]["reasoning_effort"] == "high"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_change_classified_before_a_rebind_commits_takes_the_rebind(tmp_path):
    """A change naming model A whose settings commit finds B bound (a
    concurrent change committed first) writes nothing there; the call goes
    on to rebind A with its settings, as if it ran after the other."""

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            first = make_profile(tmp_path, wire)
            await product.configure(
                profile=make_profile(tmp_path, wire, OTHER),
                follow_up_mode="one-at-a-time",
            )
            outcome = await product._config._store_settings(
                {"followUpMode": "all"}, first._selection
            )
            assert outcome == "rebind"
            assert await settings_document(product) == {"followUpMode": "one-at-a-time"}
            await product.configure(profile=first, follow_up_mode="all")
            configured = await product.configuration()
            assert (configured.model, configured.follow_up_mode) == ("gpt-test", "all")

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_change_held_before_its_commit_stays_atomic(tmp_path):
    """A change to B with its follow-up mode is held before its commit while
    a change naming the bound A with another mode completes: the result is
    one of the two serial orders, never B with A's mode."""

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            first = make_profile(tmp_path, wire)
            held, release = asyncio.Event(), asyncio.Event()
            commit = product._paused_commit

            async def gated(change):
                held.set()
                await release.wait()
                return await commit(change)

            product._paused_commit = gated
            published = []
            product._session._follow_commits(
                lambda publication: published.append(
                    (
                        _changed(publication, "pipy.product.binding"),
                        _changed(publication, SETTINGS.kind),
                    )
                )
            )
            to_b = asyncio.create_task(
                product.configure(
                    profile=make_profile(tmp_path, wire, OTHER),
                    follow_up_mode="one-at-a-time",
                )
            )
            try:
                await held.wait()
                await product.configure(profile=first, follow_up_mode="all")
            finally:
                release.set()
            await to_b
            configured = await product.configuration()
            assert (configured.model, configured.follow_up_mode) == (
                "gpt-other",
                "one-at-a-time",
            )
            # The binding and its settings publish in one commit.
            assert [both for both in published if both[0]] == [(True, True)]

    asyncio.run(asyncio.wait_for(run(), 30))


def test_settings_reach_the_store_while_a_model_change_waits(tmp_path):
    """A model change that waits for the control (a finishing holder) does
    not hold up settings-only calls."""

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            async with product._control:
                to_b = asyncio.create_task(
                    product.configure(profile=make_profile(tmp_path, wire, OTHER))
                )
                await asyncio.sleep(0.05)
                assert not to_b.done()
                await asyncio.wait_for(product.configure(auto_retry=False), 5)
                assert (await product.configuration()).auto_retry is False
            await to_b
            assert (await product.configuration()).model == "gpt-other"

    asyncio.run(asyncio.wait_for(run(), 30))


def test_a_cancelled_caller_does_not_withdraw_a_started_model_change(tmp_path):
    """The caller is cancelled right after the deciding commit chose the
    rebind: the change still lands with its settings."""

    async def run():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            decide = product._config._store_settings
            caller = []

            async def deciding(fields, selection, *start):
                outcome = await decide(fields, selection, *start)
                if outcome == "rebind":
                    caller[0].cancel()
                return outcome

            product._config._store_settings = deciding
            caller.append(
                asyncio.create_task(
                    product.configure(
                        profile=make_profile(tmp_path, wire, OTHER),
                        follow_up_mode="all",
                    )
                )
            )
            with pytest.raises(asyncio.CancelledError):
                await caller[0]
            while product._operations:
                await asyncio.gather(*product._operations, return_exceptions=True)
            configured = await product.configuration()
            assert (configured.model, configured.follow_up_mode) == ("gpt-other", "all")

    asyncio.run(asyncio.wait_for(run(), 30))
