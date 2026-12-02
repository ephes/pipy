"""Committed durable facts on the terminal transcript (DE42).

The opt-in durable TUI draws its transcript from the store only. A
``CompletedWatch`` baseline and its later replacement snapshots go through
:class:`~pipy_harness.native.durable.event_projection.CommittedEventProjection`,
which emits each committed fact's events once under a stable key, and from
there through the ordinary rendering adapter and reducer to the ordinary TUI
renderer. Nothing here writes: a reopened store's history is painted, never
appended again, and no event reaches the product-session append path.

The ordinary loop echoes a prompt when it is typed; here the committed input
entry draws it, so a prompt that was never admitted is never shown as sent,
and a reopened prompt appears once, above its run.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from pipy_harness.native.agent.events import (
    AgentEvent,
    AgentRunCompleted,
    MessageCompleted,
    MessageStarted,
)
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.agent.results import AgentRunOutcome
from pipy_harness.native.durable.completed_projection import CompletedWatch
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.event_projection import CommittedEventProjection
from pipy_harness.native.ui.components.transcript import TranscriptComponent
from pipy_harness.native.ui.rendering import (
    AgentEventRenderer,
    RenderingAgentEventAdapter,
)
from pipy_harness.native.ui.stopped_turn import stopped_assistant_marker

UNSUPPORTED_NOTICE = (
    "Durable transcript: later committed history has a shape this view cannot "
    "show yet; the store is unchanged."
)


class DurableTranscriptSink:
    """Route projected events to the transcript and the ordinary reducer.

    ``live`` tells whether a run is executing in this process; while it is,
    the working row is shown again after each fact, since committed facts
    arrive in bursts with no provider stream between them.
    """

    def __init__(
        self,
        renderer: AgentEventRenderer,
        transcript: TranscriptComponent,
        *,
        show_working: Callable[[], None] | None = None,
        live: Callable[[], bool] = lambda: False,
    ) -> None:
        self._adapter = RenderingAgentEventAdapter(renderer)
        self._transcript = transcript
        self._show_working = show_working
        self._live = live

    def emit(self, event: AgentEvent) -> None:
        if isinstance(event, (MessageStarted, MessageCompleted)) and (
            type(event.message) is AgentUserMessage
        ):
            if isinstance(event, MessageCompleted):
                self._transcript.submit_user_message(event.message.content.value)
            return
        self._adapter.emit(event)
        if isinstance(event, AgentRunCompleted):
            self._run_failure(event)
            return
        if self._show_working is not None and self._live():
            self._show_working()

    def _run_failure(self, event: AgentRunCompleted) -> None:
        """A failed run's cause, unless its stopped answer already shows one.

        The reducer draws a stopped assistant's own marker (``Error: ...``),
        as the ordinary loop does; a run that failed without one (a fault
        before any answer, a restart limit) gets its durable cause here.
        """
        result = event.result
        if result.outcome is not AgentRunOutcome.FAILED or result.failure is None:
            return
        last = result.messages[-1] if result.messages else None
        if (
            isinstance(last, AgentAssistantMessage)
            and stopped_assistant_marker(last) is not None
        ):
            return
        self._transcript.add_error("Error: " + result.failure.message.value)


@dataclass(slots=True)
class DurableTranscriptFeed:
    """One watch projected onto one transcript; ``stop`` detaches it."""

    watch: CompletedWatch
    projection: CommittedEventProjection
    transcript: TranscriptComponent
    unsupported: bool = False

    def apply(self, snapshot: CompletedSnapshot) -> None:
        if self.unsupported:
            return
        try:
            self.projection.apply(snapshot)
        except ValueError:
            # A committed shape the projection refuses (for example entries a
            # boundary placed): say so once and stop drawing, rather than
            # guess an attribution. The store and the session stay usable.
            self.unsupported = True
            self.transcript.add_notice(UNSUPPORTED_NOTICE)

    def stop(self) -> None:
        self.watch.stop()


def attach_transcript(
    watch: CompletedWatch, sink: DurableTranscriptSink, transcript: TranscriptComponent
) -> DurableTranscriptFeed:
    """Paint the watch's committed baseline now, then each later snapshot.

    Call on the watch's loop before anything else starts it.
    """

    snapshot = watch.snapshot
    feed = DurableTranscriptFeed(
        watch, CommittedEventProjection(snapshot.conversation_id, sink), transcript
    )
    feed.apply(snapshot)

    async def listen(later: CompletedSnapshot) -> None:
        feed.apply(later)

    watch.start(listen)
    return feed


__all__ = [
    "DurableTranscriptFeed",
    "DurableTranscriptSink",
    "UNSUPPORTED_NOTICE",
    "attach_transcript",
]
