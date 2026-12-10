"""Read-only ``pipy durable tui`` over the durable viewer (DE43d2, U56).

``pipy durable tui --read-only --store PATH --workspace DIR`` paints a store
another process drives (the TUI, ``pipy durable rpc``, an SDK or a headless
command) on the ordinary terminal UI. It opens the store through the SDK
viewer (``open_durable_viewer``, DE43d option A): no store lease, one
read-only SQLite connection, committed state only. It never writes,
recovers, resumes or runs anything (Pi ``HarnessOptions.readOnly``).

The transcript is drawn as the writer TUI draws it, from committed facts
through the committed event projection, the ordinary reducer and the
ordinary renderer: a migrated store's imported branch once (DE44j, as the
writer terminal paints it), the baseline at open, then each committed state a follow
thread polls (``ViewerFollow``). A store a killed writer left unfinished is
painted as committed (no working row, nothing resumed) until a writer
recovers it; that recovery is painted when it commits.

Every typed line other than ``/quit`` and ``/exit`` shows a notice and is not
sent; Ctrl+O expands tool output, other hotkeys show the notice. EOF,
``/quit``, ``/exit`` and Ctrl+C (exit code 130) stop the follow thread,
close the viewer and restore the terminal. If the view stops (a paint
failure or a store that cannot be read), an error says so and the terminal
stays open until disconnect.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from pipy_harness.durable_tui import HOTKEY_MARKER, QUIT_COMMANDS
from pipy_harness.durable_viewer import DurableViewer, ViewerFollow, open_durable_viewer
from pipy_harness.native.automation.durable_args import DurableCommand
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.tui import TerminalUi
from pipy_harness.native.ui.components.custom_editor import HOTKEY_TOGGLE_TOOLS
from pipy_harness.native.ui.components.tool_loop_renderer import TuiToolLoopRenderer
from pipy_harness.native.ui.durable_transcript import (
    DurableTranscriptFeed,
    DurableTranscriptSink,
    viewer_feed,
)

FOLLOW_THREAD_NAME = "pipy-durable-view-tui"
OPENED = (
    "Read-only view of {name}: typed lines are not sent, and nothing runs "
    "here. /quit or Ctrl+D disconnects."
)
NOT_SENT = (
    "Read-only view: this line was not sent; only the store's writer takes "
    "prompts and commands."
)
VIEW_ENDED = (
    "Error: the read-only view stopped ({code}); disconnect and reopen the "
    "viewer to see later commits."
)


class DurableViewerTerminal:
    """One read-only durable store shown on one terminal UI."""

    def __init__(self, command: DurableCommand, ui: TerminalUi) -> None:
        assert command.workspace is not None
        self._command = command
        self._workspace = command.workspace
        self._ui = ui
        components = ui.components
        self._transcript = components.transcript
        renderer = TuiToolLoopRenderer(
            transcript=components.transcript,
            chrome=components.chrome.record,
            render_inputs=components.screen.render_inputs,
            cwd=self._workspace,
        )
        self._sink = DurableTranscriptSink(renderer, components.transcript)
        self._viewer: DurableViewer | None = None
        self._feed: DurableTranscriptFeed | None = None
        self._follow: ViewerFollow | None = None
        self._lock = threading.Lock()

    def connect(self) -> None:
        self._transcript.add_notice(OPENED.format(name=self._command.store.name))
        viewer = open_durable_viewer(self._command.store, workspace=self._workspace)
        self._viewer = viewer
        feed = viewer_feed(viewer.conversation_id, self._sink, self._transcript)
        self._feed = feed
        # A migrated store's imported branch once, above the committed rows,
        # as the writer terminal paints it (DE44f, DE44j).
        history = viewer.imported_history()
        if history:
            self._sink.imported(history)
        with self._lock:
            feed.apply(viewer.completed())
        self._follow = ViewerFollow(
            viewer,
            feed.apply,
            lock=self._lock,
            on_end=self._ended,
            name=FOLLOW_THREAD_NAME,
        )
        self._follow.start()

    def _ended(self, code: str) -> None:
        self._transcript.add_error(VIEW_ENDED.format(code=code))

    def line(self, text: str) -> None:
        """A typed line or hotkey: never sent anywhere."""
        if HOTKEY_MARKER in text and text.strip() == HOTKEY_TOGGLE_TOOLS:
            self._transcript.set_tools_expanded(not self._transcript.tools_expanded)
        elif text.strip():
            self._transcript.add_notice(NOT_SENT)

    def disconnect(self) -> None:
        follow, viewer, feed = self._follow, self._viewer, self._feed
        self._follow = self._viewer = self._feed = None
        try:
            if follow is not None:
                follow.stop()
            if feed is not None:
                feed.stop()
        finally:
            if viewer is not None:
                viewer.close()


def _lines(ui: TerminalUi, session: DurableViewerTerminal) -> None:
    while True:
        line = ui.read_line("")
        if not line:
            return
        text = line.rstrip("\n")
        if text.strip() in QUIT_COMMANDS:
            return
        session.line(text)


def run_durable_tui_viewer(command: DurableCommand) -> int:
    """Paint one durable store read-only; 0 after a clean disconnect."""

    if not TerminalUi.is_supported(sys.stdin, sys.stderr):
        sys.stderr.write("Durable command unavailable: terminal_required\n")
        return 2
    assert command.workspace is not None and command.read_only
    ui = TerminalUi(
        input_stream=sys.stdin, terminal_stream=sys.stderr, cwd=Path(command.workspace)
    )
    session = DurableViewerTerminal(command, ui)
    code = 0
    failure: str | None = None
    try:
        ui.start(quiet=True)
        session.connect()
        _lines(ui, session)
    except KeyboardInterrupt:
        code = 130
    except DurableProductError as error:
        failure, code = error.code, 1
    except Exception:  # noqa: BLE001 - private backend payloads stay private
        failure, code = "unavailable", 1
    finally:
        try:
            session.disconnect()
        finally:
            ui.components.screen.close()
    if failure is not None:
        sys.stderr.write(f"Durable command unavailable: {failure}\n")
    return code


__all__ = ["DurableViewerTerminal", "run_durable_tui_viewer"]
