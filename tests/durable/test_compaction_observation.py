"""DE29g: compaction status in views and watches (Pi ``harness-compaction.test.ts``).

Ports the Pi 1.5 "compaction live status" cases and the view halves of the
compaction cases to native: a conversation view mounts ``pipy.live`` where
Pi mounts ``pi.live``, so an observer sees a compaction listed from the
commit that starts it to the commit that ends it, a late joiner (a
conversation watch or a document watch of ``pipy.live``) starts with a
summarizing compaction and with its retry backoff, the value that drops a
failed compaction's status records ``compactionFailure``, the value that
drops a placed compaction's status appends its summary, and a watched view
takes the summary in place. Memory and SQLite, with a reopen of the stored
state. The product cases (the background and blocking threshold) are in
``test_compaction_observation_product.py``; the SIGKILL cuts in
``test_compaction_observation_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import (
    Summarizer,
    conversation,
    definition,
    error,
    live,
)
from test_compaction_outcomes import RETRY, Rig, Timers, outcome

from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.conversation_views import (
    ConversationView,
    ConversationWindow,
    ViewValue,
)
from pipy_harness.native.durable.document_observers import WatchEnd
from pipy_harness.native.durable.submissions import LIVE


@pytest.fixture(params=["memory", "sqlite"])
def rig(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Rig]:
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    made = Rig(request.param, tmp_path)
    yield made
    made.session.close(timeout=10)


class History:
    """Pi ``viewHistory``: every value a conversation observer is given."""

    def __init__(self, rig: Rig | Any, cid: int, window: Any = None) -> None:
        session = rig.session if isinstance(rig, Rig) else rig
        self.views: list[ConversationView] = []
        self.ends: list[WatchEnd] = []
        self.changed = threading.Condition()
        observation = session.observe_conversation(cid, self, window=window)
        self.views.append(observation.value)
        self.detach = observation.detach

    def advance(self, call: ViewValue, context: Any) -> None:
        with self.changed:
            self.views.append(call.value)
            self.changed.notify_all()

    def end(self, end: WatchEnd) -> None:
        self.ends.append(end)

    def live(self) -> list[dict[str, Any]]:
        """The ``pipy.live`` value of each view, ``{}`` where it is absent."""
        with self.changed:
            views = list(self.views)
        return [live_of(view) for view in views]

    def kinds(self, index: int) -> list[str]:
        """The kinds of the entries view ``index`` appended to the one before."""
        before, after = self.views[index - 1], self.views[index]
        known = {entry.id for entry in before.entries}
        return [
            cast(dict[str, Any], entry.to_tree())["kind"]
            for entry in after.entries
            if entry.id not in known
        ]

    def wait(self, test: Any) -> None:
        with self.changed:
            assert self.changed.wait_for(lambda: test(self.views[-1]), 10)


def live_of(view: ConversationView) -> dict[str, Any]:
    found = view.docs.get("pipy.live")
    return {} if found is None else cast(dict[str, Any], found.thaw())


def listed(states: list[dict[str, Any]], task_id: int) -> int:
    return next(
        index
        for index, state in enumerate(states)
        if any(s["taskId"] == task_id for s in state.get("compactions", ()))
    )


def ended(states: list[dict[str, Any]], task_id: int) -> int:
    """The index of the value that drops ``task_id``'s status after listing it."""
    start = listed(states, task_id)
    return next(
        index
        for index in range(start + 1, len(states))
        if not any(s["taskId"] == task_id for s in states[index].get("compactions", ()))
    )


def late_live(rig: Rig, cid: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """A late joiner's ``pipy.live``: through a conversation watch and a
    document watch of ``pipy.live`` acquired now."""
    view = rig.session.watch_conversation(cid, window=ConversationWindow(min=4))
    doc = rig.session.watch_doc(LIVE, conversation_id=cid)
    try:
        assert "pipy.live" in view.value.docs
        assert doc is not None
        seen = cast(dict[str, Any], view.value.docs["pipy.live"].thaw())
        return seen, cast(dict[str, Any], doc.value.thaw())
    finally:
        view.stop()
        if doc is not None:
            doc.stop()


def test_lists_a_compaction_from_start_to_end_with_its_retry_backoff(rig: Rig) -> None:
    """Pi "lists a compaction from start to end, with its retry backoff in
    a late joiner's view"; also across a reopen while it sleeps."""
    timers = Timers()
    wire = Summarizer(error(503, "overloaded"))
    retry = {**RETRY, "baseDelayMs": 60_000}
    task = definition(rig.tmp_path, wire, retry=retry)
    cid = conversation(rig.session, "1", "2", "3")
    history = History(rig, cid)
    scheduler = rig.run(task, now=lambda: timers.now, set_timer=timers.set_timer)
    task_id = compact(rig.session, task, cid)
    until = rig.tracker.wait(task_id, "sleeping")["until"]

    status = {"taskId": task_id, "trigger": "manual", "blocking": False}
    reason = live(rig.session, cid)["compactions"][0]["retry"]["error"]
    assert "503" in reason
    started = timers.now
    assert started < until
    retrying = {"from": started, "at": until, "error": reason}
    backoff = {**status, "attempt": 1, "retry": retrying}
    seen, doc = late_live(rig, cid)
    assert seen == doc == {"compactions": [backoff]}
    assert live(rig.session, cid) == seen

    history.detach()
    states = history.live()
    assert states[0] == {}
    first = listed(states, task_id)
    assert states[first] == {"compactions": [{**status, "attempt": 1}]}
    assert states[-1] == {"compactions": [backoff]}

    # A late joiner of the reopened store starts with the backoff too.
    rig.reopen()
    seen, doc = late_live(rig, cid)
    assert seen == doc == {"compactions": [backoff]}
    history = History(rig, cid)
    scheduler = rig.run(
        definition(rig.tmp_path, Summarizer(), retry=retry),
        now=lambda: timers.now,
        set_timer=timers.set_timer,
    )
    assert asyncio.run(scheduler.aabort_task(task_id)) in ("marked", "terminal")
    assert outcome(rig, task_id)["status"] == "aborted"
    history.wait(lambda view: not live_of(view))
    history.detach()
    states = history.live()
    assert states[0] == {"compactions": [backoff]}
    # An abort is not a failure.
    assert states[-1] == {}
    assert len(wire.calls) == 1


def test_shows_a_late_joiner_a_compaction_that_is_summarizing(rig: Rig) -> None:
    """Pi "shows a late joiner a compaction that is summarizing"."""
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    try:
        assert wire.entered.wait(10)
        seen, doc = late_live(rig, cid)
        status = {"taskId": task_id, "trigger": "manual", "blocking": False}
        assert seen == doc == {"compactions": [{**status, "attempt": 1}]}
    finally:
        wire.release.set()
    assert outcome(rig, task_id)["status"] == "completed"
    seen, doc = late_live(rig, cid)
    assert seen == doc == {}


def test_places_a_summary_in_the_commit_that_ends_its_compaction(rig: Rig) -> None:
    """Pi "places a summary at once in the commit that ends its compaction"."""
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    history = History(rig, cid)
    rig.run(task)
    task_id = compact(rig.session, task, cid)
    assert outcome(rig, task_id)["status"] == "completed"
    history.wait(lambda view: view.entries[-1].to_tree()["kind"] == "pi.compaction")
    history.detach()
    states = history.live()
    end = ended(states, task_id)
    assert history.kinds(end) == ["pi.compaction"]
    # No other value appends anything.
    assert all(history.kinds(i) == [] for i in range(1, len(states)) if i != end)


def test_records_a_failure_in_the_commit_that_ends_the_compaction(rig: Rig) -> None:
    """Pi "records a failure in pi.live, in the commit that ends the
    compaction, until a summary is produced" (manual here; the threshold
    trigger is a product case)."""
    wire = Summarizer(error(400, "bad request"), {"content": "SUMMARY"})
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    history = History(rig, cid)
    rig.run(task)
    failed = compact(rig.session, task, cid)
    result = outcome(rig, failed)
    assert result["status"] == "failed"
    recorded = {
        "taskId": failed,
        "trigger": "manual",
        "error": result["error"]["message"],
    }
    assert recorded["error"].startswith("Summarization failed: ")
    history.wait(lambda view: "compactionFailure" in live_of(view))
    # The value that drops the compaction's status records its failure.
    assert history.live()[ended(history.live(), failed)] == {
        "compactionFailure": recorded
    }
    # A late joiner starts with it, also over the reopened store.
    seen, doc = late_live(rig, cid)
    assert seen == doc == {"compactionFailure": recorded}
    history.detach()
    rig.reopen()
    seen, doc = late_live(rig, cid)
    assert seen == doc == {"compactionFailure": recorded}

    # A compaction that produces a summary removes the failure in the
    # commit that ends it, which also appends the summary.
    history = History(rig, cid)
    rig.run(definition(rig.tmp_path, wire))
    placed = compact(rig.session, task, cid)
    assert outcome(rig, placed)["status"] == "completed"
    history.wait(lambda view: view.entries[-1].to_tree()["kind"] == "pi.compaction")
    history.detach()
    states = history.live()
    end = ended(states, placed)
    assert states[end] == {}
    assert states[end - 1]["compactionFailure"] == recorded
    assert history.kinds(end) == ["pi.compaction"]


def test_appends_the_summary_to_a_watched_view_in_place(rig: Rig) -> None:
    """Pi "appends the summary to the conversation view in place, its head
    on a kept entry" through a started conversation watch."""
    wire = Summarizer()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    watch = rig.session.watch_conversation(cid)
    before = watch.value.entries
    delivered = threading.Event()

    def listener(call: ViewValue, context: Any) -> None:
        if call.value.entries[-1].to_tree()["kind"] == "pi.compaction":
            delivered.set()

    watch.start(listener)
    try:
        rig.run(task)
        assert outcome(rig, compact(rig.session, task, cid))["status"] == "completed"
        assert delivered.wait(10)
        entries = watch.value.entries
        # Nothing leaves the window: the summary is appended where it was written.
        assert entries[: len(before)] == before
        assert [entry.to_tree() for entry in entries] == rig.entries(cid)
        head = entries[-1].to_tree()
        assert head["kind"] == "pi.compaction"
        assert head["head"] in {entry.id for entry in before}
        assert live_of(watch.value) == {}
    finally:
        watch.stop()


def test_lists_concurrent_compactions_in_task_id_order_in_the_view(rig: Rig) -> None:
    """Pi "lists concurrent compactions in task ID order", as a view sees
    them: the second is listed after the first while it summarizes."""
    wire = Summarizer()
    wire.release.clear()
    task = definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    history = History(rig, cid)
    rig.run(task)
    first = compact(rig.session, task, cid)
    try:
        assert wire.entered.wait(10)
        second = compact(rig.session, task, cid)
        seen, _ = late_live(rig, cid)
        assert [s["taskId"] for s in seen["compactions"]] == [first, second]
    finally:
        wire.release.set()
    assert outcome(rig, first)["status"] == "completed"
    assert outcome(rig, second)["status"] == "completed"
    history.wait(lambda view: not live_of(view))
    history.detach()
    states = history.live()
    both = [[s["taskId"] for s in state.get("compactions", ())] for state in states]
    assert [first, second] in both
    assert all(ids in ([], [first], [second], [first, second]) for ids in both)
