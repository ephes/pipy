"""The line-mode REPL of a durable ordinary session (DE44w).

The ordinary interactive ``pipy`` reads its prompts with a line-mode input
adapter instead of the terminal editor when ``--input-runtime`` is not
``auto`` or when stdin and stderr are not both a terminal
(``CodingSession._build_terminal_ui``, ``native_repl_input_for``). Under the
durable session policy the same rule selects this loop over the same
durable product session the terminal editor drives
(:class:`~pipy_harness.durable_tui.DurableTerminalSession`, with its
commands, refusals, resume of an unfinished run and session transitions):

* each line is read by the ordinary input adapter the flag names (``plain``,
  ``readline``, ``slash-menu``, ``prompt-toolkit``; ``auto`` picks as the
  ordinary route does) after the ordinary input separator;
* committed facts are printed by the ordinary line-mode renderer (answers
  on stdout, prompts, tool rows, notices and errors on stderr); a call is
  printed with its result, an answer when it commits;
* Ctrl+C while a run or ``/compact`` executes aborts it through the
  product (its committed end prints ``Operation aborted``); a second one
  while that abort is pending disconnects (status 130), at the latest
  after ``INTERRUPT_GRACE_SECONDS`` when the code of a tool or a hook
  blocks;
* Ctrl+C at the prompt, EOF, ``/quit`` and ``/exit`` end the session
  (status 0), releasing the store.

As in the ordinary line mode, a reopened session prints no restored
history (only what commits from now on, starting with a resumed run), bare
``/fork`` forks at the newest entry and ``/trust`` needs the editor. The
differences from the ordinary line-mode REPL are listed in the DE44w work
order (``docs/specs/2026-12-09-durable-de44-slices.md``).
"""

from __future__ import annotations

import concurrent.futures
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, TextIO, TypeVar

from pipy_harness.durable_product_store import open_refusal
from pipy_harness.durable_sync_api import _LoopOwner
from pipy_harness.durable_tui import (
    HOTKEY_UNAVAILABLE,
    LOOP_THREAD_NAME,
    QUIT_COMMANDS,
    UNAVAILABLE,
    DurableTerminalSession,
    TerminalBinding,
    _dispatch,
)
from pipy_harness.exit_signals import Interrupts, watch_interrupts
from pipy_harness.native.agent.events import (
    AgentEvent,
    AgentRunCompleted,
    MessageCompleted,
    MessageStarted,
)
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.automation.durable_args import DurableCLIError
from pipy_harness.native.chrome import print_input_separator
from pipy_harness.native.durable.completed_values import (
    CompletedDisplay,
    CompletedMessage,
)
from pipy_harness.native.local_shell_record import (
    bash_execution_record,
    shell_result_lines,
    shell_status_lines,
)
from pipy_harness.native.session_tree_commands import sanitize_label_text
from pipy_harness.native.tool_renderers import _ToolLoopRenderer
from pipy_harness.native.ui.durable_transcript import attach_transcript, run_end_line
from pipy_harness.native.ui.rendering import RenderingAgentEventAdapter
from pipy_harness.sdk import DurableProductError

if TYPE_CHECKING:
    from pipy_harness.native.repl_input import NativeReplInput

T = TypeVar("T")

# How often a wait for a run looks for Ctrl+C.
INTERRUPT_POLL_SECONDS = 0.05


class _StreamLines:
    """Notices and errors on stderr, where the ordinary line mode prints
    its diagnostics; without control characters, as the editor shows them."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def add_notice(self, text: str) -> None:
        lines = "\n".join(map(sanitize_label_text, str(text).splitlines()))
        print(lines, file=self._stream, flush=True)

    def add_error(self, text: str) -> None:
        self.add_notice(text)


class _CommittedLineRenderer(_ToolLoopRenderer):
    """The ordinary line-mode renderer over committed answers: a stored
    answer's start is history and starts no ``Working...`` line, and its
    text is printed whole when it commits."""

    def start_assistant_message(self) -> None:
        self.begin_provider_turn()

    def render_buffered_assistant_text(
        self, text: str, *, has_tool_calls: bool
    ) -> None:
        # The ordinary line mode shows the text before a tool call as it
        # streams; here it is only ever committed, so it is printed then.
        del has_tool_calls
        print(text, file=self._output_stream, flush=True)

    @property
    def redraws(self) -> bool:
        """Whether a prompt's rows replace its echo (cursor control)."""
        return self._cursor_control_enabled

    def render_committed_user(self, text: str, *, typed: bool) -> None:
        """The prompt's user-message rows. Only a line the input adapter
        just echoed as ``text`` is redrawn over its echo and separator;
        another text (a skill or template expansion) is printed below."""
        cursor = self._cursor_control_enabled
        self._cursor_control_enabled = cursor and typed
        try:
            self.render_user_message(text)
        finally:
            self._cursor_control_enabled = cursor


class LineSink:
    """Committed facts on the ordinary line-mode renderer.

    The feed's baseline (the history committed before this lifetime, a
    fork's inherited messages, a migrated session's imported branch) is not
    printed, as the ordinary line mode prints no restored history; every
    fact committed after it is printed once.
    """

    def __init__(self, renderer: _CommittedLineRenderer, lines: _StreamLines) -> None:
        self._renderer = renderer
        self._adapter = RenderingAgentEventAdapter(renderer)
        self._lines = lines
        self.quiet = True
        self.render_failed = False
        self.painted = 0
        # The line the input adapter echoed last, until a prompt is printed.
        self.typed: str | None = None
        # A shell line's output streamed before its record commits (DE44zl):
        # the record then prints only its status lines.
        self.streamed_shell = False

    def set_live(self, live: bool) -> None:
        del live  # no working row: answers print when they commit

    def streamed(self, blocks: tuple[tuple[str, str], ...], painted: int) -> None:
        del blocks, painted  # never followed (``DurableLineSession._follow``)

    def history(
        self,
        messages: Sequence[CompletedMessage],
        displays: Sequence[CompletedDisplay],
    ) -> None:
        del messages, displays

    def imported(self, messages: Sequence[object]) -> None:
        del messages

    def emit(self, event: AgentEvent) -> None:
        self.painted += 1
        if self.quiet:
            return
        try:
            self._emit(event)
        except BaseException:
            self.render_failed = True
            raise

    def _emit(self, event: AgentEvent) -> None:
        if isinstance(event, (MessageStarted, MessageCompleted)) and (
            type(event.message) is AgentUserMessage
        ):
            if isinstance(event, MessageCompleted):
                text = event.message.content.value
                typed, self.typed = self.typed, None
                self._renderer.render_committed_user(text, typed=text == typed)
            return
        self._adapter.emit(event)
        if isinstance(event, AgentRunCompleted):
            line = run_end_line(event)
            if line is not None:
                self._lines.add_error(line)

    def display(self, display: CompletedDisplay) -> None:
        """A recorded ``bashExecution`` (an RPC ``bash``, a ``!!`` line) or
        ``!`` line (DE44zl): its command and output rows; only its status
        lines when this lifetime streamed its output."""
        self.painted += 1
        if self.quiet:
            return
        data = None if display.data is None else display.data.thaw()
        record = bash_execution_record(display.kind, data)
        if record is None:
            return
        if self.streamed_shell:
            self.streamed_shell = False
            for row in shell_status_lines(record):
                self._lines.add_notice(row)
            return
        self._lines.add_notice(f"$ {record.command}")
        for row in shell_result_lines(record, expanded=False):
            self._lines.add_notice(row)


class DurableLineSession(DurableTerminalSession):
    """The durable terminal session's product side, read and printed in
    line mode: no editor, no busy input (the ordinary line mode reads the
    next line when the turn ended), Ctrl+C aborts."""

    _LIVE_ROUNDS = False
    _WAITING = (
        "A queued message is still waiting in this session. Send a prompt to "
        "run it first."
    )

    def _mcp_ui(self) -> None:
        """The ordinary line mode's ``/mcp`` has no UI: no manager view,
        nothing to choose from, no browser (DE44za, DE44zh)."""
        return None

    def __init__(
        self,
        binding: TerminalBinding,
        worker: _LoopOwner,
        *,
        output: TextIO,
        error: TextIO,
    ) -> None:
        self._error = error
        self.interrupts = Interrupts(leaving=False)
        self._line_renderer = _CommittedLineRenderer(
            output_stream=output,
            error_stream=error,
            cwd=binding.workspace,
            tool_renderers=binding.renderers,
        )
        lines = _StreamLines(error)
        self._lines = lines
        self._line_sink = LineSink(self._line_renderer, lines)
        self._setup(binding, worker, lines, self._line_sink)

    def typed(self, text: str) -> None:
        """``text`` was just echoed by the input adapter."""
        self._line_sink.typed = text

    @property
    def redraws(self) -> bool:
        return self._line_renderer.redraws

    async def _attach(self) -> None:
        """Attach a watch whose baseline is not printed."""
        product = self._product
        assert product is not None
        watch = await product.observe_completed()
        sink = LineSink(self._line_renderer, self._lines)
        self._sink = self._line_sink = sink
        self._feed = attach_transcript(
            watch, sink, self._lines, live=False, observe=self._observe()
        )
        # The watch's listener runs on this loop, so nothing committed after
        # the baseline is missed.
        sink.quiet = False

    async def _show_queued(self) -> None:
        return None  # no queue: the line mode admits no busy input

    async def _follow(self) -> None:
        return None  # an answer prints when it commits

    async def _show_fork(self) -> None:
        feed = self._feed
        self._feed = None
        if feed is not None:
            feed.stop()
        await self._attach()

    def select_fork(self) -> None:
        # The ordinary line mode's bare ``/fork`` forks at the leaf.
        self.fork(None)

    def hotkey(self, marker: str) -> None:
        del marker
        self.notice(HOTKEY_UNAVAILABLE)

    def _editor(self) -> None:
        """No editor: the ordinary commands print as the line REPL's."""
        return None

    def _trust(self) -> None:
        from pipy_harness.native.repl.selector_actions import handle_trust_command

        assert self._binding.settings is not None
        handle_trust_command(
            terminal_ui=None,
            error_stream=self._error,
            cwd=self._binding.workspace,
            settings=self._binding.settings,
        )

    def _wait(self, future: concurrent.futures.Future[T], *, busy: bool = False) -> T:
        """Wait for ``future``; Ctrl+C aborts the executing work through the
        product, one abort at a time (a Ctrl+C before the run started can
        be repeated once that abort returned); Ctrl+C while an abort is
        pending, or a third one, raises (disconnect). The third is for a hook
        that blocks before the run started, which no abort reaches."""
        del busy
        pressed = 0
        aborting: concurrent.futures.Future[None] | None = None
        while not future.done():
            waited: list[concurrent.futures.Future[Any]] = [future]
            if aborting is not None:
                waited.append(aborting)
            try:
                # Bounded: a lock wait without a timeout is not interrupted
                # by SIGINT on every platform, so Ctrl+C is seen here.
                concurrent.futures.wait(
                    waited,
                    timeout=INTERRUPT_POLL_SECONDS,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
            except KeyboardInterrupt:
                pressed += 1
                if pressed > 2 or (aborting is not None and not aborting.done()):
                    self.interrupts.force()
                    raise
                if aborting is not None:
                    self._abort_ended(aborting)
                aborting = self._worker.schedule(lambda: self._abort(False))
                continue
            if aborting is not None and aborting.done() and not future.done():
                self._abort_ended(aborting)
                aborting = None
        if aborting is not None:
            # The product's abort returns once the work it marked ended.
            while not aborting.done():
                concurrent.futures.wait((aborting,), timeout=INTERRUPT_POLL_SECONDS)
            self._abort_ended(aborting)
        return future.result()


def _read_lines(
    reader: NativeReplInput,
    session: DurableLineSession,
    output: TextIO,
    error: TextIO,
) -> None:
    """Read and run lines until EOF, Ctrl+C at the prompt or a quit
    command."""
    # The terminal echoes a typed line only when stdin is one.
    echoed = _isatty(sys.stdin)
    while True:
        # A reader on a pipe sees each answer before the next line is read.
        output.flush()
        print_input_separator(error)
        try:
            line = reader.read_line("")
        except KeyboardInterrupt:
            # The ordinary line mode: a newline, then the session ends.
            print(file=error)
            return
        if not line:
            return
        text = line.rstrip("\n")
        if text.strip() in QUIT_COMMANDS:
            return
        if echoed:
            session.typed(text)
        _dispatch(session, text)


def _show_typed(session: DurableLineSession, text: str, error: TextIO) -> None:
    """The positional prompt as a typed line shows: the input separator
    and, on a terminal, the echoed line (the user-message renderer
    replaces both rows, as after a typed line)."""
    print_input_separator(error)
    if session.redraws:
        print(f" {text}", file=error, flush=True)
        session.typed(text)


def _isatty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def run_line(
    binding: TerminalBinding,
    *,
    input_runtime: str,
    initial: str | None = None,
    failure: str = UNAVAILABLE,
) -> int:
    """Drive one binding in line mode; 0 after a clean disconnect.

    ``initial`` runs as the first line; ``failure`` formats the stderr line
    of a refused or failed lifetime.
    """
    from pipy_harness.native.repl_input import native_repl_input_for

    reader = native_repl_input_for(
        input_stream=sys.stdin,
        error_stream=sys.stderr,
        input_runtime=input_runtime,
        workspace=binding.workspace,
    )
    worker = _LoopOwner(name=LOOP_THREAD_NAME)
    session = DurableLineSession(binding, worker, output=sys.stdout, error=sys.stderr)
    code = 0
    failed: str | None = None
    with watch_interrupts(leaving=False) as session.interrupts:
        try:
            session.connect()
            if initial is not None:
                _show_typed(session, initial, sys.stderr)
                _dispatch(session, initial)
            _read_lines(reader, session, sys.stdout, sys.stderr)
        except KeyboardInterrupt:
            code = 130
        except (DurableProductError, DurableCLIError) as error:
            failed, code = open_refusal(error), 1
        except Exception:  # noqa: BLE001 - private provider/backend payloads stay private
            failed, code = "unavailable", 1
        finally:
            session.interrupts.leaving(interrupted=code == 130)
            released = _release(session, worker, reader)
    if released is not None:
        failed, code = failed or released, 1
    if failed is not None:
        sys.stderr.write(failure.format(failed))
    return code


def _release(
    session: DurableLineSession, worker: _LoopOwner, reader: NativeReplInput
) -> str | None:
    """Close the product session, the loop and the input adapter."""
    try:
        session.disconnect()
    except DurableProductError as error:
        return error.code
    except Exception:  # noqa: BLE001 - private provider/backend payloads stay private
        return "unavailable"
    finally:
        try:
            worker.stop()
        finally:
            reader.close()
    return None


__all__ = ["DurableLineSession", "LineSink", "run_line"]
