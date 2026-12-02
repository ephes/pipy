"""Opt-in terminal UI over one durable product store (DE42, in progress).

``pipy durable tui --store PATH --workspace DIR --provider P --model M``
opens (or, when the path does not exist, creates) a durable SQLite product
session and drives it from the ordinary terminal UI. The default ``pipy``
command is unchanged; it keeps the JSONL session tree.

Ownership: one asyncio loop on a private thread owns the product session,
its ``observe_completed`` watch and every product call, as the session is
loop-affiliated. The main thread owns the terminal (``TerminalUi``), reads
prompts and watches for interrupt keys while a run executes. The transcript
is painted only from committed facts (``native/ui/durable_transcript.py``);
nothing typed is shown as sent before its admission commits.

Reopen drives the supported resume action once: ``resume()`` dispatches
whatever the store holds for the selected run (an interrupted unsafe tool
settles as one uncertain error result) and returns at once for a run that
already ended. A held run stays held and is reported; operator decisions
remain the headless ``authorize-retry`` and ``adjudicate-interrupted``.
An authorized retry runs only under its explicit selection (headless
``resume --task --resolution-nonce``); a reopen that finds one waiting names
it and takes no input.

Not yet: aborting a running run (the product has no abort), queued or
steering input while a run executes (busy admission), compaction, tree and
fork, streamed partials and tool progress (committed rows only), and input
on a migrated store (its imported history is not a model context yet).
Disconnect (EOF, ``/quit``, Ctrl+C) stops the watch, closes the product
session, which releases the store, and restores the terminal.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import sys
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeVar

from pipy_harness.native.automation.durable_args import DurableCLIError, DurableCommand
from pipy_harness.native.durable.completed_projection import ProjectionClosed
from pipy_harness.native.durable.inspection_values import InspectionPage
from pipy_harness.native.durable.product_values import DurableRunResult
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.tui import TURN_ABORTED, TerminalUi
from pipy_harness.native.ui.components.custom_editor import HOTKEY_TOGGLE_TOOLS
from pipy_harness.native.ui.components.tool_loop_renderer import TuiToolLoopRenderer
from pipy_harness.native.ui.durable_transcript import (
    DurableTranscriptFeed,
    DurableTranscriptSink,
    attach_transcript,
)
from pipy_harness.sdk import (
    DurableProductError,
    DurableProductSession,
    create_durable_product_session,
    open_durable_product_session,
)

T = TypeVar("T")

QUIT_COMMANDS = frozenset({"/quit", "/exit"})
ABORT_UNAVAILABLE = (
    "Abort is not available for a durable run yet. Ctrl+C disconnects; "
    "reopening the store resumes the run."
)
# Every editor hotkey sentinel starts with NUL (custom_editor.HOTKEY_*).
HOTKEY_MARKER = "\x00"
COMMANDS_UNAVAILABLE = (
    "Commands and shell lines are not available in the durable TUI yet; "
    "/quit or Ctrl+D disconnects."
)
HOTKEY_UNAVAILABLE = (
    "Model and thinking changes are not available in the durable TUI; the "
    "store keeps the profile it was started with."
)
VIEW_REFUSED = (
    "This store's committed history has a shape the durable TUI cannot show "
    "yet, so it takes no input here; use the headless `pipy durable` commands."
)
VIEW_STOPPED = (
    "The transcript view stopped; disconnect and reopen the store to continue."
)
RETRY_WAITING = (
    "An authorized retry waits for its explicit selection, which the durable "
    "TUI does not take: run `pipy durable resume --store {store} --workspace "
    "{workspace} --task {task} --resolution-nonce <nonce>` with the nonce "
    "given to authorize-retry, then reopen. Until then this store takes no "
    "input here."
)
MIGRATED_READ_ONLY = (
    "This store holds a migrated native session. Its imported history is not "
    "a model context yet, so it accepts no input here."
)


class _LoopThread:
    """A private event loop on its own thread; ``call`` blocks for a result."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run, name="pipy-durable-tui-loop", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, body: Callable[[], Awaitable[T]]) -> concurrent.futures.Future[T]:
        async def run() -> T:
            return await body()

        return asyncio.run_coroutine_threadsafe(run(), self.loop)

    def call(self, body: Callable[[], Awaitable[T]]) -> T:
        return self.submit(body).result()

    def close(self) -> None:
        if not self.loop.is_running():
            self.loop.close()
            return

        async def drain() -> None:
            current = asyncio.current_task()
            pending = [t for t in asyncio.all_tasks() if t is not current]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            await self.loop.shutdown_asyncgens()

        asyncio.run_coroutine_threadsafe(drain(), self.loop).result()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join()
        self.loop.close()


class DurableTerminalSession:
    """One durable product session shown on one terminal UI."""

    def __init__(
        self,
        command: DurableCommand,
        ui: TerminalUi,
        worker: _LoopThread,
    ) -> None:
        assert command.workspace is not None
        self._command = command
        self._workspace = command.workspace
        self._ui = ui
        self._worker = worker
        components = ui.components
        self._transcript = components.transcript
        renderer = TuiToolLoopRenderer(
            transcript=components.transcript,
            chrome=components.chrome.record,
            render_inputs=components.screen.render_inputs,
            cwd=self._workspace,
        )
        self._sink = DurableTranscriptSink(renderer, components.transcript)
        self._product: DurableProductSession | None = None
        self._feed: DurableTranscriptFeed | None = None
        self.read_only = False
        self._read_only_reason = VIEW_STOPPED
        self._live: tuple[int, ...] = ()

    # -- loop-thread bodies ---------------------------------------------------

    async def _connect(self, created: bool) -> None:
        # Imported lazily: the provider catalog is only built for a run.
        from pipy_harness import durable_cli

        command = self._command
        profile = durable_cli.build_profile(command)
        tools: dict[str, ToolRegistration] | None = {} if command.no_tools else None
        factory = (
            create_durable_product_session if created else open_durable_product_session
        )
        self._product = await factory(
            command.store,
            workspace=self._workspace,
            profile=profile,
            tools=tools,
            restart_limit=command.restart_limit,
        )
        watch = await self._product.observe_completed()
        self._feed = attach_transcript(watch, self._sink, self._transcript)

    async def _live_work(self) -> tuple[int, ...] | None:
        """The live generation IDs when a task is not terminal yet, else None."""
        product = self._product
        assert product is not None
        cursor = None
        live: list[int] = []
        found = False
        while True:
            page = await product.inspect(cursor=cursor)
            assert isinstance(page, InspectionPage)
            found = found or bool(page.tasks)
            live.extend(row.task_id for row in page.tasks if row.family == "generation")
            cursor = page.next
            if cursor is None:
                return tuple(live) if found else None

    async def _resume(self) -> DurableRunResult:
        product, feed = self._product, self._feed
        assert product is not None and feed is not None
        self._sink.set_live(True)
        try:
            result = await product.resume()
        except DurableProductError:
            # A watch that ended meanwhile is the failure to report: input
            # must stop even when the run itself was refused.
            await _settle_view(feed)
            raise
        finally:
            self._sink.set_live(False)
        # The run's final committed view is painted through the watch before
        # the next prompt; a watch that ended (a paint failure) is reported.
        await _settle_view(feed)
        return result

    async def _turn(self, text: str) -> DurableRunResult:
        product, feed = self._product, self._feed
        assert product is not None and feed is not None
        # Never admit a prompt the view could no longer show.
        await _settle_view(feed)
        await product.submit(text)
        return await self._resume()

    async def _disconnect(self) -> None:
        feed, product = self._feed, self._product
        self._feed = self._product = None
        if feed is not None:
            feed.stop()
        if product is not None:
            await product.close()

    # -- main-thread driver ---------------------------------------------------

    def connect(self) -> None:
        created = not self._command.store.exists()
        name = self._command.store.name
        self._transcript.add_notice(
            f"Durable session {name} ({'new store' if created else 'reopened'})."
        )
        self._worker.call(lambda: self._connect(created))
        # Resume only what the store left unfinished: an ended run needs no
        # dispatch, and the editor is ready at once.
        if self._view_refused():
            return
        live = None if created else self._worker.call(self._live_work)
        if live is not None:
            self._live = live
            self._transcript.add_notice("Resuming the unfinished run.")
            self._run(self._resume, startup=True)

    def _wait(self, future: concurrent.futures.Future[T]) -> T:
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        abort = threading.Event()
        while not done.is_set():
            outcome = self._ui.wait_for_active_turn_interrupt(done, abort)
            if outcome == TURN_ABORTED and not done.is_set():
                abort.clear()
                self._transcript.add_notice(ABORT_UNAVAILABLE)
        return future.result()

    def _run(
        self, body: Callable[[], Awaitable[DurableRunResult]], *, startup: bool = False
    ) -> None:
        try:
            result = self._wait(self._worker.submit(body))
        except DurableProductError as error:
            self._refused(error, startup=startup)
            return
        except ProjectionClosed as closed:
            self.read_only = True
            self._transcript.add_error(
                f"Error: the transcript view stopped ({closed.reason}). The "
                "prompt may already be committed and its run may have acted: "
                "reopen the store and check its committed state before retrying."
            )
            return
        if result.status == "held":
            self._transcript.add_notice(
                f"Run {result.task_id} is held for an operator decision; see "
                "`pipy durable inspect` and `pipy durable adjudicate-interrupted`."
            )

    def _refused(self, error: DurableProductError, *, startup: bool) -> None:
        if error.code == "no_input" and startup:
            return
        if error.code == "selection_required" and startup:
            # A retry authorized headless (DE19c) runs only under its explicit
            # selection; any prompt would be refused behind it.
            self.read_only = True
            self._read_only_reason = RETRY_WAITING.format(
                store=self._command.store,
                workspace=self._workspace,
                task=" or ".join(str(task) for task in self._live) or "<task>",
            )
            self._transcript.add_notice(self._read_only_reason)
            return
        if error.code == "imported_history":
            self.read_only = True
            self._read_only_reason = MIGRATED_READ_ONLY
            self._transcript.add_notice(MIGRATED_READ_ONLY)
            return
        self._transcript.add_error(f"Error: durable session refused ({error.code})")

    def _view_refused(self) -> bool:
        """A store whose committed history the view refuses takes no input:
        rows it commits could not be shown."""
        feed = self._feed
        if feed is not None and feed.unsupported and not self.read_only:
            self.read_only = True
            self._read_only_reason = VIEW_REFUSED
        return self.read_only

    def prompt(self, text: str) -> None:
        self._view_refused()
        if self.read_only:
            self._transcript.add_notice(self._read_only_reason)
            return
        self._run(lambda: self._turn(text))

    def hotkey(self, marker: str) -> None:
        """Ctrl+O expands tool output as in the ordinary TUI; other hotkeys
        (model, thinking) change settings the durable run does not take."""
        if marker.strip() == HOTKEY_TOGGLE_TOOLS:
            self._transcript.set_tools_expanded(not self._transcript.tools_expanded)
        else:
            self._transcript.add_notice(HOTKEY_UNAVAILABLE)

    def notice(self, text: str) -> None:
        self._transcript.add_notice(text)

    def disconnect(self) -> None:
        self._worker.call(self._disconnect)


def _prompts(ui: TerminalUi, session: DurableTerminalSession) -> None:
    """Read and run prompts until EOF or a quit command."""

    while True:
        line = ui.read_line("")
        if not line:
            return
        text = line.rstrip("\n")
        if text.strip() in QUIT_COMMANDS:
            return
        if HOTKEY_MARKER in text:
            # An application hotkey (Ctrl+P, Ctrl+O, ...) reaches the editor
            # result as an internal marker: never a prompt.
            session.hotkey(text)
        elif text.lstrip().startswith(("/", "!")):
            # Commands and shell lines mean something else in the ordinary
            # TUI; never send them to the model as a prompt.
            session.notice(COMMANDS_UNAVAILABLE)
        elif text.strip():
            session.prompt(text)


def _release(
    session: DurableTerminalSession, worker: _LoopThread, ui: TerminalUi
) -> str | None:
    """Close the product session and loop, then restore the terminal."""

    try:
        session.disconnect()
    except DurableProductError as error:
        return error.code
    except Exception:  # noqa: BLE001 - private provider/backend payloads stay private
        return "unavailable"
    finally:
        try:
            worker.close()
        finally:
            ui.components.screen.close()
    return None


def run_durable_tui(command: DurableCommand) -> int:
    """Drive one durable store from the terminal; 0 after a clean disconnect."""

    if not TerminalUi.is_supported(sys.stdin, sys.stderr):
        sys.stderr.write("Durable command unavailable: terminal_required\n")
        return 2
    assert command.workspace is not None
    ui = TerminalUi(
        input_stream=sys.stdin, terminal_stream=sys.stderr, cwd=Path(command.workspace)
    )
    worker = _LoopThread()
    session = DurableTerminalSession(command, ui, worker)
    code = 0
    failure: str | None = None
    try:
        ui.start(quiet=True)
        session.connect()
        _prompts(ui, session)
    except KeyboardInterrupt:
        code = 130
    except (DurableProductError, DurableCLIError) as error:
        failure, code = error.code, 1
    except Exception:  # noqa: BLE001 - private provider/backend payloads stay private
        failure, code = "unavailable", 1
    finally:
        released = _release(session, worker, ui)
    if released is not None:
        failure, code = failure or released, 1
    if failure is not None:
        sys.stderr.write(f"Durable command unavailable: {failure}\n")
    return code


__all__ = ["DurableTerminalSession", "run_durable_tui"]


async def _settle_view(feed: DurableTranscriptFeed) -> None:
    """Wait until the watch has painted every committed fact (or report its end)."""
    await feed.watch.drain()
