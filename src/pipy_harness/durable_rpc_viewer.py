"""Read-only ``pipy durable rpc`` over the durable viewer (DE43d2, U56).

``pipy durable rpc --read-only --store PATH --workspace DIR`` serves the
ordinary RPC framing from a store another process drives, through the SDK
viewer (``open_durable_viewer``, DE43d option A): no store lease, one
read-only SQLite connection, committed state only. It never writes,
recovers, resumes or runs anything (Pi ``HarnessOptions.readOnly``).

- Startup writes the events of every fact the store has committed, under the
  writer's ``durableKey`` (the writer mode's ``CommittedEventWriter``), before
  it reads a command; a follow thread then polls the viewer
  (``ViewerFollow``) and writes the events of each later commit. A poll sees
  the committed state at that moment, which the projection takes as the
  commits that led to it, so the records equal the writer's.
- ``get_state``, ``get_messages``, ``get_last_assistant_text``,
  ``get_session_stats`` and ``get_commands`` read one fresh committed view
  (a migrated store's imported branch leads ``get_messages`` as in the
  writer mode, DE44j);
  the events of anything it shows that was not written yet are written
  before the response. ``get_state.model`` is the store's committed
  selection, ``thinkingLevel`` is ``null`` (the store does not record it)
  and ``isStreaming`` says that the written events started a run they have
  not ended: the writer runs it, or a killed writer left it for the next.
- Every command the writer mode serves that writes or executes (``prompt``,
  ``bash``, ``abort_bash``, ``compact``, the busy controls and settings)
  answers the error ``read_only`` before anything is read or run; others
  answer ``unsupported``; framing errors are the ordinary ones.
- EOF stops the follow thread and closes the viewer (exit code 0); nothing
  waits, since nothing runs here.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, TextIO

from pipy_harness.durable_rpc import (
    _PRODUCT_CONTROLS,
    UNSUPPORTED,
    CommittedEventWriter,
    committed_messages,
    last_assistant_text,
    read_command,
    respond,
    respond_error,
    session_stats,
)
from pipy_harness.durable_rpc_settings import SETTINGS_COMMANDS
from pipy_harness.durable_viewer import (
    POLL_SECONDS,
    DurableViewer,
    ViewerFollow,
    open_durable_viewer,
)
from pipy_harness.native.agent.messages import AgentTranscriptMessage
from pipy_harness.native.automation.durable_args import DurableCommand
from pipy_harness.native.automation.jsonl import JsonlLineBuffer, JsonlWriter
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.inbox import DEFAULT_QUEUE_MODES
from pipy_harness.native.durable.product_values import DurableProductError

READ_ONLY = "read_only"
FOLLOW_THREAD_NAME = "pipy-durable-view-rpc"
# What the writer mode serves by writing or executing: refused here.
WRITE_COMMANDS = frozenset(
    {
        "prompt",
        "steer",
        "follow_up",
        "bash",
        "abort_bash",
        "abort",
        "compact",
        *_PRODUCT_CONTROLS,
        *SETTINGS_COMMANDS,
    }
)


class DurableRpcViewer:
    """One durable store served read-only over the ordinary RPC framing."""

    def __init__(
        self,
        store: Path,
        workspace: Path,
        *,
        stdin: TextIO,
        stdout_buffer: BinaryIO,
        error_stream: TextIO,
        poll_interval: float = POLL_SECONDS,
    ) -> None:
        self.store = store
        self._workspace = workspace
        self._stdin = stdin
        self._writer = JsonlWriter(stdout_buffer)
        self._error = error_stream
        self._poll = poll_interval
        # Held while a snapshot's events are written and while a read
        # answers: events precede the response that shows their facts.
        self._lock = threading.Lock()
        self._events = CommittedEventWriter(self._writer, self._notice)
        self._viewer: DurableViewer | None = None

    def run(self) -> int:
        """Serve until EOF; 0 after EOF, 1 when the store refused to open."""
        try:
            viewer = open_durable_viewer(self.store, workspace=self._workspace)
        except DurableProductError as error:
            self._diagnostic(error.code)
            return 1
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            self._diagnostic("unavailable")
            return 1
        self._viewer = viewer
        follow: ViewerFollow | None = None
        try:
            try:
                with self._lock:
                    self._events.bind(viewer.conversation_id)
                    self._events.apply(viewer.completed())
            except DurableProductError as error:
                self._diagnostic(error.code)
                return 1
            except Exception:  # noqa: BLE001 - private backend payloads stay private
                self._diagnostic("unavailable")
                return 1
            follow = ViewerFollow(
                viewer,
                self._events.apply,
                lock=self._lock,
                on_end=self._ended,
                interval=self._poll,
                name=FOLLOW_THREAD_NAME,
            )
            follow.start()
            self._read_loop()
        except KeyboardInterrupt:
            return 130
        finally:
            if follow is not None:
                follow.stop()
            viewer.close()
        return 0

    def _diagnostic(self, code: str) -> None:
        self._error.write(f"Durable command unavailable: {code}\n")
        self._error.flush()

    def _notice(self, text: str) -> None:
        self._error.write(f"pipy durable rpc: {text}\n")
        self._error.flush()

    def _ended(self, code: str) -> None:
        self._notice(
            f"the view stopped ({code}); no further events are written; "
            "reads still answer"
        )

    def _read_loop(self) -> None:
        buffer = JsonlLineBuffer()
        while True:
            chunk = self._stdin.readline()
            lines = buffer.flush() if chunk == "" else buffer.feed(chunk)
            for line in lines:
                self._handle_line(line)
            if chunk == "":
                return

    def _handle_line(self, line: str) -> None:
        known = read_command(self._writer, line)
        if known is None:
            return
        ctype, cid, _ = known
        if ctype in WRITE_COMMANDS:
            respond_error(self._writer, cid, ctype, READ_ONLY)
            return
        reader = self._READS.get(ctype)
        if reader is None:
            respond_error(self._writer, cid, ctype, UNSUPPORTED)
            return
        try:
            with self._lock:
                viewer = self._viewer
                assert viewer is not None
                # One committed state for the answer and for the events it
                # applies, so the follow thread misses no later commit.
                snapshot, compacting = viewer.completed_compacting()
                self._events.apply(snapshot)
                respond(self._writer, cid, ctype, reader(self, snapshot, compacting))
        except DurableProductError as error:
            respond_error(self._writer, cid, ctype, error.code)
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            respond_error(self._writer, cid, ctype, "unavailable")

    # -- reads (under ``_lock``, from one committed view) -------------------

    def _imported(self) -> tuple[AgentTranscriptMessage, ...]:
        """A migrated store's imported branch (DE44j); it leads the listed
        messages as in the writer mode."""
        viewer = self._viewer
        assert viewer is not None
        return viewer.imported_history()

    def _get_state(
        self, snapshot: CompletedSnapshot, compacting: bool
    ) -> dict[str, Any]:
        viewer = self._viewer
        assert viewer is not None
        steering, follow_up = DEFAULT_QUEUE_MODES
        provider, model = viewer.model
        return {
            "model": {"provider": provider, "id": model},
            "thinkingLevel": None,
            "isStreaming": self._events.run_open,
            "isCompacting": compacting,
            "steeringMode": steering,
            "followUpMode": follow_up,
            "sessionFile": str(self.store),
            "sessionId": str(snapshot.conversation_id),
            "sessionName": None,
            "autoCompactionEnabled": False,
            "messageCount": len(committed_messages(snapshot, self._imported())),
            "pendingMessageCount": snapshot.pending_input_count,
        }

    def _get_messages(
        self, snapshot: CompletedSnapshot, compacting: bool
    ) -> dict[str, Any]:
        return {"messages": committed_messages(snapshot, self._imported())}

    def _get_last_assistant_text(
        self, snapshot: CompletedSnapshot, compacting: bool
    ) -> dict[str, Any]:
        return last_assistant_text(snapshot, self._imported())

    def _get_session_stats(
        self, snapshot: CompletedSnapshot, compacting: bool
    ) -> dict[str, Any]:
        return session_stats(snapshot, self.store)

    def _get_commands(
        self, snapshot: CompletedSnapshot, compacting: bool
    ) -> dict[str, Any]:
        return {"commands": []}

    _READS: dict[
        str, Callable[[DurableRpcViewer, CompletedSnapshot, bool], dict[str, Any]]
    ] = {
        "get_state": _get_state,
        "get_messages": _get_messages,
        "get_last_assistant_text": _get_last_assistant_text,
        "get_session_stats": _get_session_stats,
        "get_commands": _get_commands,
    }


def run_durable_rpc_viewer(
    command: DurableCommand,
    *,
    stdin: TextIO | None = None,
    stdout_buffer: BinaryIO | None = None,
    error_stream: TextIO | None = None,
) -> int:
    """Serve one durable store read-only over the ordinary RPC framing."""
    assert command.workspace is not None and command.read_only
    server = DurableRpcViewer(
        command.store,
        command.workspace,
        stdin=sys.stdin if stdin is None else stdin,
        stdout_buffer=sys.stdout.buffer if stdout_buffer is None else stdout_buffer,
        error_stream=sys.stderr if error_stream is None else error_stream,
    )
    return server.run()


__all__ = ["DurableRpcViewer", "run_durable_rpc_viewer"]
