"""``!`` and ``!!`` lines on the ordinary durable terminal (DE44zl).

The ordinary editor runs a ``!`` line in the workspace and appends Pi's
``bashExecutionToText`` of its result to the conversation as a user
message, which every later request carries; ``!!`` runs it and records
nothing for the model (``repl/local_shell.py``). Here the line runs the
same way (the ``user_bash`` hooks, ``run_local_command``: the same shell,
cwd, environment and output truncation, Escape or Ctrl+C killing its
process group in the editor, Ctrl+C or the ordinary no-terminal deadline in
line mode), and its result is committed to the store before it is shown
(``DurableProductSession.record_shell``): a ``!`` line as a
``pipy.bash-execution`` record whose model is that user message, a ``!!``
line as the display-only ``bashExecution`` record RPC ``bash`` writes.
While it runs, its output streams into the editor's live region (or onto
stderr in line mode) and nothing is in the store; the committed record is
drawn as the ordinary rows (``$ command``, output, ``(exit N)``,
``(cancelled)``). A process killed before the commit leaves no record and
the reopen shows none; after it the record is shown once.

A line typed while a run executes runs once the run ends (DE44s), so the
record lands between runs, where Pi's ``recordBashResult`` places a
result after a streaming run ends.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pipy_harness.native.durable.completed_projection import ProjectionClosed
from pipy_harness.native.local_shell_record import (
    BASH_EXECUTION_KIND,
    LocalShellRecord,
    execution_fields,
    shell_line_entry,
    shell_result_lines,
    shell_status_lines,
)
from pipy_harness.native.repl.local_shell import _LOCAL_SHELL_TIMEOUT_SECONDS
from pipy_harness.native.repl.turn_leaves import CANCEL_JOIN_TIMEOUT_SECONDS
from pipy_harness.native.tools.bash import LocalShellResult, run_local_command
from pipy_harness.sdk import DurableProductError

if TYPE_CHECKING:
    from pipy_harness.durable_tui import DurableTerminalSession

# The ordinary diagnostics (``repl/local_shell.py``).
EMPTY = "pipy: ! needs a command, e.g. !ls (use !! to skip recording)."
BLOCKED = "pipy: shell command blocked by extension: {}"
NOT_RECORDED = (
    "Error: the shell command ran, but its result was not recorded ({}); "
    "the model does not see it."
)
# How often line mode looks for Ctrl+C while a command runs.
POLL_SECONDS = 0.05


def before_commit() -> None:
    """Called once a line's command has ended, before its record commits
    (the SIGKILL cut between the two in the tests)."""


def run_shell_line(session: DurableTerminalSession, text: str) -> None:
    """Run the ``!`` or ``!!`` line ``text`` and commit its record."""
    if session._not_started():
        return
    if session._view_refused():
        session.notice(session._read_only_reason)
        return
    product = session._product
    if product is not None and product.imported_refusal is not None:
        from pipy_harness.durable_tui import MIGRATED_READ_ONLY

        # Known at the open: the record could not commit, so nothing runs.
        session.notice(MIGRATED_READ_ONLY.format(reason=product.imported_refusal))
        return
    line = text.strip()
    exclude = line.startswith("!!")
    command = (line[2:] if exclude else line[1:]).strip()
    if not command:
        session._transcript.add_error(EMPTY)
        return
    hooked = _hooked(session, command, exclude)
    if hooked is None:
        return
    command, exclude, preset = hooked
    surface = _surface(session)
    sink = surface.start(command)
    if preset is not None:
        sink(preset.output)
        result = preset
    else:
        result = _execute(command, sink, surface)
    if not result.started:
        surface.failed(command, result.output)
        return
    cancelled = result.cancelled or result.timed_out
    record = LocalShellRecord(
        command=command,
        output=result.output,
        exit_code=None if cancelled else result.exit_code,
        cancelled=cancelled,
        truncated=result.truncated,
        full_output_path=result.full_output_path,
    )
    draft: dict[str, Any] = (
        {"kind": BASH_EXECUTION_KIND, "data": execution_fields(record)}
        if exclude
        else shell_line_entry(record)
    )
    before_commit()
    surface.committing(True)
    try:
        session._worker.schedule(lambda: _commit(session, draft)).result()
    except DurableProductError as refused:
        surface.committing(False)
        surface.unrecorded(record)
        session._transcript.add_error(NOT_RECORDED.format(refused.code))
    except ProjectionClosed as closed:
        session._stopped_view(closed)


def _hooked(
    session: DurableTerminalSession, command: str, exclude: bool
) -> tuple[str, bool, LocalShellResult | None] | None:
    """The command, whether it is kept from the model and a hook's result
    after the ``user_bash`` hooks; ``None`` when one blocked it."""
    hooks = session._binding.hooks
    if hooks is None or not hooks.runtime.user_bash_hooks:
        return command, exclude, None
    decision = hooks.user_bash(command, exclude)
    if not decision.allowed:
        session._transcript.add_error(BLOCKED.format(decision.reason))
        return None
    preset = None
    if decision.result is not None:
        preset = LocalShellResult(
            output=decision.result,
            exit_code=decision.exit_code,
            truncated=False,
            timed_out=False,
            cancelled=False,
            started=True,
        )
    return decision.command, decision.exclude_from_context, preset


async def _commit(session: DurableTerminalSession, draft: dict[str, Any]) -> None:
    """Commit the record; return once the view has drawn it."""
    from pipy_harness.durable_tui import _settle_view

    product, feed = session._product, session._feed
    assert product is not None and feed is not None
    await product.record_shell(draft)
    await _settle_view(feed)


def _execute(
    command: str, sink: Callable[[str], None], surface: _Surface
) -> LocalShellResult:
    """Run ``command`` on a worker thread while ``surface`` watches for
    the cancel key (``repl/local_shell._execute_local_shell``)."""
    cancel, done = threading.Event(), threading.Event()
    holder: list[LocalShellResult] = []
    failed: list[BaseException] = []

    def worker() -> None:
        try:
            holder.append(
                run_local_command(
                    command,
                    workspace_root=surface.cwd,
                    output_sink=sink,
                    cancel_event=cancel,
                    timeout=surface.deadline,
                )
            )
        except Exception as error:  # noqa: BLE001 - shown as not started
            failed.append(error)
        finally:
            done.set()

    thread = threading.Thread(target=worker, name="pipy-durable-shell", daemon=True)
    thread.start()
    try:
        surface.wait(done, cancel)
    except KeyboardInterrupt:
        cancel.set()
    thread.join(timeout=CANCEL_JOIN_TIMEOUT_SECONDS)
    if holder:
        return holder[0]
    if failed:
        # Not a cancellation: no record (its effects are unknown).
        return LocalShellResult(
            output=f"bash: the command failed ({type(failed[0]).__name__})",
            exit_code=None,
            truncated=False,
            timed_out=False,
            cancelled=False,
            started=False,
        )
    return LocalShellResult(
        output="",
        exit_code=None,
        truncated=False,
        timed_out=False,
        cancelled=True,
        started=True,
    )


class _Surface:
    """Where a running line is shown and its cancel key read: the editor."""

    deadline: int | None = None

    def __init__(self, session: DurableTerminalSession) -> None:
        self.session = session
        self.cwd = session._workspace

    def start(self, command: str) -> Callable[[str], None]:
        """Show the running command; the sink of its output chunks."""
        transcript = self.session._ui.components.transcript
        # The live region only: the rows are drawn from the committed record.
        transcript.append_tool_output(f"$ {command}\n")
        return transcript.append_tool_output

    def wait(self, done: threading.Event, cancel: threading.Event) -> None:
        self.session._ui.wait_for_active_turn_interrupt(done, cancel)

    def committing(self, streamed: bool) -> None:
        del streamed

    def failed(self, command: str, output: str) -> None:
        transcript = self.session._ui.components.transcript
        transcript.add_tool_call(command)
        transcript.add_tool_result(lines=[output], is_error=True)

    def unrecorded(self, record: LocalShellRecord) -> None:
        """The rows of a result the store refused, drawn locally."""
        transcript = self.session._ui.components.transcript
        transcript.add_tool_call(record.command)
        transcript.add_shell_result(
            collapsed=shell_result_lines(record, expanded=False),
            expanded=shell_result_lines(record, expanded=True),
        )


class _LineSurface(_Surface):
    """Line mode: the ordinary no-terminal output on stderr, Ctrl+C (or
    the ordinary deadline) ends the command."""

    deadline = _LOCAL_SHELL_TIMEOUT_SECONDS

    def start(self, command: str) -> Callable[[str], None]:
        error = self._error()
        print(f"$ {command}", file=error, flush=True)

        def sink(chunk: str) -> None:
            print(chunk, end="", file=error, flush=True)

        return sink

    def _error(self) -> Any:
        return getattr(self.session, "_error")

    def wait(self, done: threading.Event, cancel: threading.Event) -> None:
        while not done.wait(POLL_SECONDS):
            pass

    def committing(self, streamed: bool) -> None:
        # The output already streamed: the committed record prints only
        # its status lines (the ordinary captured-stream path).
        getattr(self.session, "_line_sink").streamed_shell = streamed

    def failed(self, command: str, output: str) -> None:
        del command
        print(output, file=self._error(), flush=True)

    def unrecorded(self, record: LocalShellRecord) -> None:
        for row in shell_status_lines(record):
            print(row, file=self._error(), flush=True)


def _surface(session: DurableTerminalSession) -> _Surface:
    return _Surface(session) if session._editor() is not None else _LineSurface(session)


__all__ = ["BLOCKED", "EMPTY", "NOT_RECORDED", "before_commit", "run_shell_line"]
