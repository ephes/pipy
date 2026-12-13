"""Committed durable facts on the terminal transcript (DE42).

The opt-in durable TUI draws its transcript from the store only. A
``CompletedWatch`` baseline and its later replacement snapshots go through
:class:`~pipy_harness.native.durable.event_projection.CommittedEventProjection`,
which emits each committed fact's events once under a stable key, and from
there through the ordinary rendering adapter and reducer to the ordinary TUI
renderer. Nothing here writes: a reopened store's history is painted, never
appended again, and no event reaches the product-session append path.

A recorded ``bashExecution`` display entry (an RPC ``bash``, DE43f) is
drawn as a restored ``!`` command: its ``$ command`` row and output rows.
Other display-only entries are the host's own and draw nothing.

The ordinary loop echoes a prompt when it is typed; here the committed input
entry draws it, so a prompt that was never admitted is never shown as sent,
and a reopened prompt appears once, above its run.

A migrated session's imported branch (DE41) is drawn the same way above
its durable rows (DE44f): the product reads it from the seed, never from
the committed rows, which project nothing for it.

A fork's view (DE30f) starts with its ancestors' messages through the fork
entry; their runs and outcomes are not the fork's. The feed draws them once
as restored history, as Pi draws a forked session (``renderSessionItems``),
and hands the fork's own part to the projection (DE42u1).

A running tool round is drawn as the ordinary TUI draws one (DE42t): the
projection follows the round (``live=True``, DE43f2's derived slots), a
call's row is pending from its start, shows the call's current committed
output (each progress replaces the previous output, as Pi's partial results
do), a ``codemode`` call's nested calls, and the child conversation a
subagent call names in its details, and is committed with its result. The
transcript has one live row, so in a parallel round the next call's row
waits, with its latest progress, until the earlier call settles (results
settle in call order).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from pipy_harness.native.agent.content import ToolPartialResult
from pipy_harness.native.agent.events import (
    AgentEvent,
    AgentRunCompleted,
    AgentRunSettled,
    MessageCompleted,
    MessageStarted,
    NestedToolCallCompleted,
    NestedToolCallStarted,
    NestedToolCallUpdated,
    ToolCallCompleted,
    ToolCallStarted,
    ToolCallUpdated,
)
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.agent.results import AgentRunOutcome
from pipy_harness.native.durable.completed_projection import CompletedWatch
from pipy_harness.native.durable.completed_values import (
    CompletedDisplay,
    CompletedMessage,
    CompletedSnapshot,
)
from pipy_harness.native.durable.custom_messages import (
    CustomEntryRecord,
    CustomMessageRecord,
    custom_entry_record,
    shown_record,
)
from pipy_harness.native.durable.event_projection import CommittedEventProjection
from pipy_harness.native.extensions.contracts import (
    RegisteredEntryRenderer,
    RegisteredMessageRenderer,
)
from pipy_harness.native.local_shell_record import (
    bash_execution_record,
    shell_result_lines,
)
from pipy_harness.native.provider import StreamChunkSink
from pipy_harness.native.ui.components.session_history import (
    render_restored_messages,
)
from pipy_harness.native.ui.components.tool_loop_renderer import TuiToolLoopRenderer
from pipy_harness.native.ui.components.transcript import TranscriptComponent
from pipy_harness.native.ui.rendering import RenderingAgentEventAdapter
from pipy_harness.native.ui.screen import ScreenRenderInputs
from pipy_harness.native.ui.stopped_turn import stopped_assistant_marker

UNSUPPORTED_NOTICE = (
    "Durable transcript: later committed history has a shape this view cannot "
    "show yet; the store is unchanged."
)


class FeedSink(Protocol):
    """What a feed paints committed facts on: the terminal's
    :class:`DurableTranscriptSink` or the line mode's (DE44w)."""

    render_failed: bool

    def set_live(self, live: bool) -> None: ...

    def emit(self, event: AgentEvent) -> None: ...

    def display(self, display: CompletedDisplay) -> None: ...

    def history(
        self,
        messages: Sequence[CompletedMessage],
        displays: Sequence[CompletedDisplay],
    ) -> None: ...

    def imported(self, messages: Sequence[object]) -> None: ...

    @property
    def painted(self) -> int: ...

    def streamed(self, blocks: tuple[tuple[str, str], ...], painted: int) -> None: ...


class Notices(Protocol):
    def add_notice(self, text: str) -> None: ...


class _CommittedReplay:
    """The detached renderer, with the working row left to the sink.

    A stored assistant start is history: it settles the previous turn's
    text but starts no spinner, so a passive reopen never shows "Working".
    Every other verb is the renderer's own.
    """

    def __init__(self, renderer: TuiToolLoopRenderer) -> None:
        self._renderer = renderer
        self.render_buffered_assistant_text = renderer.render_buffered_assistant_text
        self.render_buffered_thinking = renderer.render_buffered_thinking
        self.complete_assistant_message = renderer.complete_assistant_message
        self.render_stopped_assistant = renderer.render_stopped_assistant
        self.fail_assistant_message = renderer.fail_assistant_message
        self.cancel_assistant_message = renderer.cancel_assistant_message
        self.render_tool_call = renderer.render_tool_call
        self.tool_output_sink = renderer.tool_output_sink
        self.render_tool_result = renderer.render_tool_result
        self.schedule_retry = renderer.schedule_retry
        self.finish_retry = renderer.finish_retry
        self.render_nested_tool_call = renderer.render_nested_tool_call

    @property
    def stream_sink(self) -> StreamChunkSink:
        return self._renderer.stream_sink

    @property
    def reasoning_sink(self) -> StreamChunkSink:
        return self._renderer.reasoning_sink

    def start_assistant_message(self) -> None:
        self._renderer.begin_provider_turn()


class DurableTranscriptSink:
    """Route projected events to the transcript and the ordinary reducer.

    Every committed row is history, also while its run is live: the events
    go to a replaying copy of the TUI renderer (``detached``), which draws
    tool calls as stored, without an edit preview read from today's files.
    Prompts use the ordinary user-message verb, so a skill block folds as
    in a restored session.

    While :meth:`set_live` says a run executes in this process, the working
    row is shown again after each fact, since committed facts arrive in
    bursts with no provider stream between them; a run's end stops it.
    """

    def __init__(
        self,
        renderer: TuiToolLoopRenderer,
        transcript: TranscriptComponent,
        messages: tuple[Mapping[str, RegisteredMessageRenderer], ScreenRenderInputs]
        | None = None,
        entries: Mapping[str, RegisteredEntryRenderer] | None = None,
    ) -> None:
        # The extensions' message renderers and the screen's width (DE44zf).
        self._messages = messages
        # Their entry renderers, for ``ctx.append_entry`` records (DE44zi).
        self._entries = entries
        self._renderer = renderer.detached(transcript)
        self._adapter = RenderingAgentEventAdapter(_CommittedReplay(self._renderer))
        self._transcript = transcript
        self._live = False
        # The call whose row is the transcript's live row, and the later
        # calls of a parallel round whose rows wait for it (their start,
        # nested events and latest progress, in call order).
        self._row: str | None = None
        self._waiting: dict[str, list[AgentEvent]] = {}
        # Set when the renderer raised, so the feed does not mistake a paint
        # failure for a projection refusal.
        self.render_failed = False
        # Committed facts painted so far: a streamed partial read before the
        # latest one may already be committed and is not shown (DE44s).
        self.painted = 0

    def set_live(self, live: bool) -> None:
        self._live = live
        if live:
            self._renderer.show_working()
        else:
            self._committed()
            self._renderer.stop_working()

    def streamed(self, blocks: tuple[tuple[str, str], ...], painted: int) -> None:
        """Show a run's streamed partial (DE44s) read when ``painted``
        facts were painted. An empty partial keeps the text shown until
        the committed fact that ends it is painted, so the answer is never
        missing between its outcome's commits."""
        if blocks and painted == self.painted:
            self._transcript.set_streamed(blocks)

    def _committed(self) -> None:
        """A committed fact replaces whatever was streamed before it."""
        self.painted += 1
        self._transcript.set_streamed(())

    def emit(self, event: AgentEvent) -> None:
        try:
            self._committed()
            self._emit(event)
        except BaseException:
            self.render_failed = True
            raise

    def display(self, display: CompletedDisplay) -> None:
        """Draw a committed ``bashExecution`` record as a restored ``!`` row,
        a displayed custom message (DE44zf) with its message renderer."""
        data = None if display.data is None else display.data.thaw()
        custom = shown_record(display.kind, data)
        if custom is not None:
            self._custom_message(custom)
            return
        entry = custom_entry_record(display.kind, data)
        if entry is not None:
            self._custom_entry(display.entry_id, entry)
            return
        record = bash_execution_record(display.kind, data)
        if record is None:
            return
        try:
            self._committed()
            self._transcript.add_tool_call(record.command)
            self._transcript.add_shell_result(
                collapsed=shell_result_lines(record, expanded=False),
                expanded=shell_result_lines(record, expanded=True),
            )
        except BaseException:
            self.render_failed = True
            raise
        if self._live:
            self._renderer.show_working()

    def _custom_entry(self, entry_id: int, entry: CustomEntryRecord) -> None:
        """As the ordinary terminal draws its tree's ``custom`` entry
        (``add_rendered_custom_entry_to_terminal``, DE44zi): the extension's
        entry renderer's component, nothing without one or when it draws
        nothing."""
        from pipy_harness.native.extensions.custom_payloads import (
            render_extension_entry,
        )

        if self._entries is None or self._messages is None:
            return
        renderers, inputs = self._entries, self._messages[1]
        payload: dict[str, object] = {
            "type": "custom",
            "id": str(entry_id),
            "parentId": None,
            "timestamp": "1970-01-01T00:00:00.000Z",
            "customType": entry.custom_type,
            "data": entry.data,
        }
        try:
            rendered = render_extension_entry(
                renderers,
                payload,
                width=inputs.width(),
                expanded=inputs.expanded(),
                theme=inputs.theme(),
            )
            if rendered is None:
                return
            self._committed()
            self._transcript.add_entry_renderer_component(
                rendered.lines,
                custom_type=entry.custom_type,
                entry=payload,
                renderers=renderers,
            )
        except BaseException:
            self.render_failed = True
            raise

    def _custom_message(self, custom: CustomMessageRecord) -> None:
        """As the ordinary terminal draws a custom message entry
        (``add_custom_message_entry_to_terminal``): its renderer's lines, or
        its content under its type's label."""
        from pipy_harness.native.extensions.custom_payloads import (
            render_extension_message,
        )

        if not custom.display or self._messages is None:
            return
        renderers, inputs = self._messages
        try:
            self._committed()
            if custom.custom_type not in renderers:
                self._transcript.add_custom_entry(
                    custom.custom_type, custom.content.splitlines() or [""]
                )
            else:
                rendered = render_extension_message(
                    renderers,
                    custom.custom_type,
                    custom.payload(),
                    width=inputs.width(),
                    expanded=inputs.expanded(),
                    theme=inputs.theme(),
                )
                if rendered.styled:
                    self._transcript.add_custom_entry_styled(
                        rendered.lines,
                        custom_type=custom.custom_type,
                        data=custom.payload(),
                        renderers=renderers,
                    )
                else:
                    self._transcript.add_custom_entry(
                        custom.custom_type, rendered.lines
                    )
        except BaseException:
            self.render_failed = True
            raise

    def history(
        self,
        messages: Sequence[CompletedMessage],
        displays: Sequence[CompletedDisplay],
    ) -> None:
        """Draw a fork's inherited messages as restored history, each
        display before the message it precedes (``after``)."""
        pending = list(displays)

        def before(index: int) -> None:
            while pending and pending[0].after <= index:
                self.display(pending.pop(0))

        decoded = [m.decode() for m in messages]
        try:
            self._committed()
            render_restored_messages(
                decoded,
                self._renderer,
                self._transcript,
                before=before,
            )
        except BaseException:
            self.render_failed = True
            raise
        before(len(messages))

    def imported(self, messages: Sequence[object]) -> None:
        """Draw a migrated session's imported branch (DE41) as restored
        history, as the ordinary TUI draws the reopened tree: a recorded
        ``!`` run there is a user message holding its shell record."""
        try:
            render_restored_messages(
                messages, self._renderer, self._transcript, shell_records=True
            )
        except BaseException:
            self.render_failed = True
            raise

    def _emit(self, event: AgentEvent) -> None:
        if isinstance(event, (MessageStarted, MessageCompleted)) and (
            type(event.message) is AgentUserMessage
        ):
            if isinstance(event, MessageCompleted):
                self._renderer.render_user_message(event.message.content.value)
            return
        if self._tool_event(event):
            return
        self._adapter.emit(event)
        if isinstance(event, (AgentRunCompleted, AgentRunSettled)):
            self._row = None
            self._waiting.clear()
            if isinstance(event, AgentRunCompleted):
                self._run_end(event)
            self._renderer.stop_working()
            return
        if self._live:
            self._renderer.show_working()

    def _tool_event(self, event: AgentEvent) -> bool:
        """Route a tool event to the live row or a waiting one; True when
        it is handled here (held, or drawn as replaced output)."""
        if isinstance(event, ToolCallStarted):
            return self._started(event)
        if isinstance(event, ToolCallUpdated):
            self._updated(event)
            return True
        if isinstance(
            event,
            (NestedToolCallStarted, NestedToolCallUpdated, NestedToolCallCompleted),
        ):
            top = event.parent_correlation_id.split("/", 1)[0]
            if top in self._waiting:
                self._waiting[top].append(event)
                return True
            # The reducer draws nested starts and ends; a nested call's
            # progress has no place in its caller's row.
            return isinstance(event, NestedToolCallUpdated)
        if isinstance(event, ToolCallCompleted):
            self._completed(event)
            return True
        return False

    def _started(self, event: ToolCallStarted) -> bool:
        call = event.call.provider_correlation_id
        if self._row is not None and self._row != call:
            self._waiting.setdefault(call, []).append(event)
            return True
        self._row = call
        return False

    def _updated(self, event: ToolCallUpdated) -> None:
        call = event.call.provider_correlation_id
        held = self._waiting.get(call)
        if held is not None:
            held[:] = [e for e in held if not isinstance(e, ToolCallUpdated)]
            held.append(event)
        elif call == self._row:
            self._transcript.replace_tool_output(_progress_text(event))

    def _completed(self, event: ToolCallCompleted) -> None:
        call = event.result.provider_correlation_id
        held = self._waiting.pop(call, None)
        if held is not None:
            # Settled before the live row (not expected: results settle in
            # call order): its row follows the live one as it stands.
            self._row = None
            self._replay(held)
        self._adapter.emit(event)
        if self._row == call or held is not None:
            self._row = None
            self._next_row()
        if self._live:
            self._renderer.show_working()

    def _next_row(self) -> None:
        """The first waiting call's row becomes live, with what it held."""
        if self._waiting:
            self._replay(self._waiting.pop(next(iter(self._waiting))))

    def _replay(self, held: list[AgentEvent]) -> None:
        for event in held:
            if not self._tool_event(event):
                self._adapter.emit(event)

    def _run_end(self, event: AgentRunCompleted) -> None:
        line = run_end_line(event)
        if line is not None:
            self._transcript.add_error(line)


def run_end_line(event: AgentRunCompleted) -> str | None:
    """A failed or aborted run's end, unless its stopped answer already
    shows one.

    The reducer draws a stopped assistant's own marker (``Error: ...``,
    ``Operation aborted``), as the ordinary loop does; a run that failed
    without one (a fault before any answer, a restart limit) gets its
    durable cause here, and a run aborted without one (an abort during
    the provider request or a tool round) Pi's ``Operation aborted``.
    """
    result = event.result
    if result.outcome is AgentRunOutcome.FAILED and result.failure is not None:
        line = "Error: " + result.failure.message.value
    elif result.outcome is AgentRunOutcome.CANCELLED:
        line = OPERATION_ABORTED
    else:
        return None
    last = result.messages[-1] if result.messages else None
    if (
        isinstance(last, AgentAssistantMessage)
        and stopped_assistant_marker(last) is not None
    ):
        return None
    return line


SUBAGENT_LINE = "Subagent conversation {}"
# Pi ``AssistantMessageComponent``'s line for an aborted turn.
OPERATION_ABORTED = "Operation aborted"


def _progress_text(event: ToolCallUpdated) -> str:
    """The running row's output: the call's committed output so far, and
    the child conversation a subagent call names in its details (Pi
    example 21: a UI finds the child through the running call's details)."""
    update = event.update
    if not isinstance(update, ToolPartialResult):
        return update.value
    text = update.content
    details = update.details
    child = details.get("conversationId") if isinstance(details, dict) else None
    if type(child) is int:
        if text and not text.endswith("\n"):
            text += "\n"
        text += SUBAGENT_LINE.format(child) + "\n"
    return text


@dataclass(slots=True)
class DurableTranscriptFeed:
    """One watch projected onto one transcript; ``stop`` detaches it.

    A feed without a watch (``viewer_feed``) is applied by its caller.
    """

    watch: CompletedWatch | None
    projection: CommittedEventProjection
    sink: FeedSink
    transcript: Notices
    unsupported: bool = False
    # Whether a fork's inherited history is drawn (it never changes).
    inherited: bool = False
    # The extensions' lifecycle observers of each event drawn after the
    # baseline (DE44z), as the ordinary emitter runs them after its sink.
    observe: Callable[[AgentEvent], None] | None = None

    def apply(self, snapshot: CompletedSnapshot) -> None:
        if self.unsupported:
            return
        try:
            projected = self.projection.apply(self._own(snapshot))
        except BaseException as error:
            # No later snapshot is drawn after either failure, so nothing
            # else would clear the working row.
            self.sink.set_live(False)
            if self.sink.render_failed or not isinstance(error, ValueError):
                # A paint failure is the listener's error, not a store shape.
                raise
            # A committed shape the projection refuses (for example entries a
            # boundary placed): say so once and stop drawing, rather than
            # guess an attribution. The store and the session stay usable.
            self.unsupported = True
            self.transcript.add_notice(UNSUPPORTED_NOTICE)
            return
        if self.observe is not None:
            for item in projected:
                self.observe(item.event)

    def _own(self, snapshot: CompletedSnapshot) -> CompletedSnapshot:
        """The fork's own part; its inherited part is drawn here, once.

        Inherited messages are the leading ones of other conversations
        (DE30f decision 27); one after an own message is refused. A display
        with fewer preceding messages than the inherited ones is inherited;
        one between the inherited and the own messages has the same place
        either way and goes to the projection.
        """
        cid = snapshot.conversation_id
        messages = snapshot.messages
        shift = 0
        while shift < len(messages) and messages[shift].conversation_id != cid:
            shift += 1
        if shift == 0:
            return snapshot
        if any(m.conversation_id != cid for m in messages[shift:]):
            raise ValueError("an inherited message after the fork's own")
        if not self.inherited:
            self.inherited = True
            self.sink.history(
                messages[:shift], [d for d in snapshot.displays if d.after < shift]
            )
        inherited = {m.entry_id for m in messages[:shift]}
        return replace(
            snapshot,
            messages=messages[shift:],
            rounds=tuple(r for r in snapshot.rounds if r.assistant_id not in inherited),
            displays=tuple(
                replace(d, after=d.after - shift)
                for d in snapshot.displays
                if d.after >= shift
            ),
        )

    def stop(self) -> None:
        """Detach: stop the watch and clear a working row this feed drew."""
        if self.watch is not None:
            self.watch.stop()
        self.sink.set_live(False)


def attach_transcript(
    watch: CompletedWatch,
    sink: FeedSink,
    transcript: Notices,
    *,
    live: bool = True,
    observe: Callable[[AgentEvent], None] | None = None,
) -> DurableTranscriptFeed:
    """Paint the watch's committed baseline now, then each later snapshot.

    Call on the watch's loop before anything else starts it. ``live``
    follows a running round (``CommittedEventProjection``); without it a
    call is painted when its result commits (the line mode, DE44w).
    ``observe`` sees each event painted after the baseline (DE44z), not the
    restored history.
    """

    snapshot = watch.snapshot
    feed = DurableTranscriptFeed(
        watch,
        CommittedEventProjection(
            snapshot.conversation_id, sink, on_display=sink.display, live=live
        ),
        sink,
        transcript,
    )
    try:
        feed.apply(snapshot)
    except BaseException:
        # The caller gets no feed to stop: release the watch here.
        watch.stop()
        raise
    feed.observe = observe

    async def listen(later: CompletedSnapshot) -> None:
        feed.apply(later)

    watch.start(listen)
    return feed


def viewer_feed(
    conversation_id: int, sink: DurableTranscriptSink, transcript: TranscriptComponent
) -> DurableTranscriptFeed:
    """A feed its caller applies to each snapshot it reads (DE43d2: the
    read-only TUI's polled viewer snapshots); ``stop`` only clears the
    working row."""

    return DurableTranscriptFeed(
        None,
        CommittedEventProjection(
            conversation_id, sink, on_display=sink.display, live=True
        ),
        sink,
        transcript,
    )


__all__ = [
    "DurableTranscriptFeed",
    "DurableTranscriptSink",
    "FeedSink",
    "Notices",
    "UNSUPPORTED_NOTICE",
    "attach_transcript",
    "run_end_line",
    "viewer_feed",
]
