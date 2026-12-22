"""Opt-in ordinary JSON/RPC framing over one durable product store (DE43b).

``pipy durable rpc --store PATH --workspace DIR --provider P --model M``
opens (or, when the path does not exist, creates) a durable SQLite product
session and serves the ordinary ``pipy repl --mode rpc`` framing over it: one
JSON command per LF-delimited line on stdin, responses (with the request
``id`` echoed) and agent events on stdout. ``pipy repl --mode rpc`` is
unchanged; it keeps the JSONL session tree until DE44.

Ownership: one private event loop on its own thread (the sync SDK's loop
owner) owns the product session, its completed watch and every product
call. The main thread reads stdin and dispatches one command at a time.

- ``prompt`` queues on the active run or starts an idle one. Its response
  carries the committed placement (``queued`` or ``started``). A string
  request ``id`` identifies the same submission after a lost response.
- Agent events come only from committed facts: the completed watch's
  snapshots go through ``CommittedEventProjection`` and the ordinary
  automation event serializer. Each event carries ``durableKey``, the stable
  key of the committed fact it projects (``entry:<id>``, ``round:<id>``,
  ``outcome:<task id>``, ``attempt:<task id>``). A new process first replays
  the store's committed facts under the same keys, so a reconnecting client
  skips the keys it already has. Streamed partials (``message_update``)
  wait for DE26. The running tool round (DE43f2) is written as it commits:
  a call's start under ``tool:<task id>``, ``tool_execution_update`` for
  each committed progress (no ``durableKey``: the current progress, not a
  fact) and a nested call's events with ``parentToolCallId`` while its
  caller runs (``nested:<task id>``, ``nested-end:<task id>``).
- ``get_state``, ``get_messages``, ``get_last_assistant_text``,
  ``get_session_stats`` (committed usage settlements) and ``get_commands``
  (empty) read the completed view. A migrated store's imported branch
  (DE44j, ``imported_history()``) leads ``get_messages`` and counts in
  ``get_state.messageCount`` and ``get_last_assistant_text``; the session
  statistics count the committed rows only.
- ``bash`` runs the command as the ordinary RPC does (the allowlisted
  command sandbox in the workspace, ``bash_execution_update`` deltas, the
  same response) and, before answering, records the execution as a
  ``bashExecution`` display-only entry through the host commit (DE43f), so
  every mode that reopens the store shows it; ``abort_bash`` cancels it.
  The record is display-only: the model does not see it. A process killed
  before the record commits leaves no record; the command is not durable
  work and is not run again.
- ``get_messages`` lists those records as ``bashExecution`` messages at
  their committed place, as Pi lists its bash executions.
- ``compact`` (DE29h) runs the product's ``compact(customInstructions)``
  on the loop and answers once the compaction is terminal, with Pi's
  ``CompactionResult`` (``submissionId`` of the placed or queued summary,
  ``{}`` when there was nothing to compact) or the error ``compaction
  <status>`` with its reason. ``get_state.isCompacting`` reads the
  committed ``pipy.live`` compaction status.
- ``steer`` and ``follow_up`` admit keyed input at a busy boundary (DE43c2).
- ``abort`` (DE43c4) runs the product's ``abort()``: one commit marks the
  conversation's live work and withdraws its queued inputs, the run ends
  ``aborted``; the response follows once its cleanup has retired and its
  committed events are written.
- The configuration commands (``set_model``, ``cycle_model``, the
  thinking, queue-mode, auto-compaction and auto-retry commands, DE43c5)
  call the product's ``configure`` (``durable_rpc_settings.py``);
  ``get_state`` reports the effective configuration.
- ``abort_retry`` reports the product's refusal (DE43c4: ``incompatible``).
  Every other command answers the error ``unsupported``. Product refusals
  are reported with their ``DurableProductError`` code as the response's
  ``error``.
- Startup resumes an unfinished run once. EOF waits for the active run (at
  most ``drain_timeout`` seconds; a run cut there resumes on the next open),
  closes the product session, which releases the store, and joins the loop.

``--read-only`` serves the same framing through the viewer instead
(``durable_rpc_viewer``, DE43d2), sharing ``CommittedEventWriter`` and the
committed-view reads defined here.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import sys
import threading
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, BinaryIO, TextIO, TypeVar

from pipy_harness.durable_host_agent import HostAgent
from pipy_harness.durable_product_api import (
    DurableProductSession,
    create_durable_product_session,
    open_durable_product_session,
)
from pipy_harness.durable_product_host import DurableHostTransaction
from pipy_harness.durable_product_store import open_refusal
from pipy_harness.durable_rpc_settings import (
    SETTINGS_COMMANDS,
    CatalogModels,
    ModelSource,
    argument_error,
    model,
    next_level,
    next_model,
    setting,
    switched,
)
from pipy_harness.durable_sync_api import _LoopOwner
from pipy_harness.exit_signals import watch_interrupts
from pipy_harness.native.agent.content import ImageContent, ProductContent
from pipy_harness.native.agent.events import AgentEvent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
)
from pipy_harness.native.automation.agent_events import AutomationAgentEventAdapter
from pipy_harness.native.automation.durable_args import (
    DurableCLIError,
    DurableCommand,
)
from pipy_harness.native.automation.jsonl import (
    JsonlLineBuffer,
    JsonlWriter,
    loads_strict,
)
from pipy_harness.native.automation.rpc import _KNOWN_COMMANDS, _BashUpdateRelay
from pipy_harness.native.automation.rpc_ui import RpcUi
from pipy_harness.native.automation.serialize import serialize_message
from pipy_harness.native.command_sandbox import (
    CommandPolicy,
    CommandStatus,
    run_command,
)
from pipy_harness.native.durable.completed_projection import (
    CompletedWatch,
    ProjectionClosed,
)
from pipy_harness.native.durable.completed_values import (
    CompletedDisplay,
    CompletedSnapshot,
)
from pipy_harness.native.durable.custom_messages import (
    CustomEntryRecord,
    CustomMessageRecord,
    custom_entry_record,
    shown_record,
)
from pipy_harness.native.durable.event_projection import CommittedEventProjection
from pipy_harness.native.durable.inspection_values import InspectionPage
from pipy_harness.native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
)
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.image_attachment import (
    ImageBlocksRefused,
    checked_image_blocks,
)
from pipy_harness.native.local_shell_record import (
    BASH_EXECUTION_KIND,
    SHELL_LINE_KIND,
    bash_execution_fields,
    bash_execution_record,
    format_local_shell_record,
)
from pipy_harness.ordinary_start import OrdinaryInput

T = TypeVar("T")

LOOP_THREAD_NAME = "pipy-durable-rpc-loop"
_BASH_THREAD_NAME = "pipy-durable-rpc-bash"
UNSUPPORTED = "unsupported"
# An input while a ``/mcp`` form that changes a server runs (DE44zh review
# round 2).
MCP_RUNNING = (
    "An /mcp command that changes MCP servers is running; send the input after it ends"
)
# The ordinary EOF drain bound (``NativeRpcServer._await_drain``).
DRAIN_TIMEOUT = 120.0


# Remaining DE43c refusals. Explicit inputs, abort, compaction and the
# configuration commands (DE43c5) have handlers.
_PRODUCT_CONTROLS: dict[str, str] = {
    "abort_retry": "abort_retry",
}


class _Collect:
    """The automation adapter's sink: one projected record at a time."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def emit(self, event: dict[str, Any]) -> None:
        self.records.append(event)


class _Discard:
    def emit(self, event: AgentEvent) -> None:
        return None


class _BashRun:
    """One RPC ``bash`` lifetime: its cancel event and abort mark."""

    __slots__ = ("abort_requested", "cancel_event")

    def __init__(self) -> None:
        self.cancel_event = threading.Event()
        self.abort_requested = False


def display_message(display: CompletedDisplay) -> dict[str, Any] | None:
    """A committed ``bashExecution`` record as Pi's message, a custom
    message (DE44zf) and a terminal ``!`` line (DE44zl) as the user message
    the ordinary ``get_messages`` lists for it (the tree's context), else
    ``None``."""
    data = None if display.data is None else display.data.thaw()
    custom = shown_record(display.kind, data)
    if custom is not None:
        return serialize_message(AgentUserMessage(ProductContent(custom.content)))
    if display.kind == SHELL_LINE_KIND:
        shell = bash_execution_record(display.kind, data)
        assert shell is not None
        text = format_local_shell_record(shell)
        return serialize_message(AgentUserMessage(ProductContent(text)))
    fields = bash_execution_fields(display.kind, data)
    return None if fields is None else {"role": BASH_EXECUTION_KIND, **fields}


class CommittedEventWriter:
    """Write the ordinary RPC events of each committed fact once.

    Each snapshot goes through ``CommittedEventProjection`` and the ordinary
    automation event serializer; every record carries ``durableKey``, the
    stable key of the fact it projects, except a live progress update
    (``tool_execution_update``, DE43f2), which is the current committed
    progress and not a fact. Shared by the writer and the
    read-only server (DE43d2), so both write the same records under the
    same keys. ``run_open`` says whether the last run the written events
    started has not ended; ``refused`` that the projection refused a
    committed shape, after which nothing more is written.
    """

    def __init__(self, writer: JsonlWriter, notice: Callable[[str], None]) -> None:
        self._writer = writer
        self._notice = notice
        self._projection: CommittedEventProjection | None = None
        self._collect = _Collect()
        self._adapter = AutomationAgentEventAdapter(self._collect)
        self.run_open = False
        self.refused = False
        # The extensions' lifecycle observers of each written event (DE44z,
        # the ordinary RPC route; never the read-only server).
        self.observe: Callable[[Any], None] | None = None

    def bind(self, conversation_id: int) -> None:
        self._projection = CommittedEventProjection(
            conversation_id, _Discard(), live=True
        )

    def skip(self, snapshot: CompletedSnapshot) -> None:
        """Take the snapshot's committed facts as written without writing
        them: a session transition's baseline (DE44a2)."""
        assert self._projection is not None
        if self.refused:
            return
        try:
            self._projection.apply(snapshot)
        except ValueError:
            self.refused = True
            self._notice(
                "later committed history has a shape the event projection "
                "cannot show yet; no further events are written"
            )

    def apply(self, snapshot: CompletedSnapshot) -> None:
        """Write the events of every committed fact not written yet."""
        if self.refused:
            return
        assert self._projection is not None
        try:
            projected = self._projection.apply(snapshot)
        except ValueError:
            # A committed shape the projection refuses (for example entries a
            # boundary placed): no event is guessed. Reads keep working.
            self.refused = True
            self._notice(
                "later committed history has a shape the event projection "
                "cannot show yet; no further events are written"
            )
            return
        for item in projected:
            self._adapter.emit(item.event)
            records, self._collect.records = self._collect.records, []
            for record in records:
                if record["type"] == "agent_start":
                    self.run_open = True
                elif record["type"] == "agent_end" and not record["willRetry"]:
                    self.run_open = False
                if item.fact:
                    # A live progress update shows the current committed
                    # progress and has no fact key (DE43f2).
                    record["durableKey"] = item.key
                self._writer.write_line(record)
            if self.observe is not None:
                self.observe(item.event)


def respond(writer: JsonlWriter, cid: Any, command: str, data: Any) -> None:
    """The ordinary success response (``id`` echoed when given)."""
    record: dict[str, Any] = {"type": "response", "command": command}
    if cid is not None:
        record = {"id": cid, **record}
    record["success"] = True
    if data is not None:
        record["data"] = data
    writer.write_line(record)


def respond_error(writer: JsonlWriter, cid: Any, command: str, message: str) -> None:
    """The ordinary error response (``id`` echoed when given)."""
    record: dict[str, Any] = {
        "type": "response",
        "command": command,
        "success": False,
        "error": message,
    }
    if cid is not None:
        record = {"id": cid, **record}
    writer.write_line(record)


def read_command(
    writer: JsonlWriter, line: str
) -> tuple[str, Any, dict[str, Any]] | None:
    """One known command of a line, or ``None`` after answering a framing
    error exactly as ``--mode rpc`` does (blank lines answer nothing)."""
    if line.strip() == "":
        return None
    try:
        command = loads_strict(line)
    except (ValueError, TypeError) as exc:
        respond_error(writer, None, "parse", f"Failed to parse command: {exc}")
        return None
    if not isinstance(command, dict):
        respond_error(writer, None, "parse", "Failed to parse command: not an object")
        return None
    ctype = command.get("type")
    if not isinstance(ctype, str) or ctype not in _KNOWN_COMMANDS:
        # The ordinary protocol drops the id for unknown commands.
        respond_error(writer, None, str(ctype), f"Unknown command: {ctype}")
        return None
    return ctype, command.get("id"), command


# The text a resend of a committed request is submitted with: the product
# answers it with the committed submission and never reads the text.
_RESENT = "(resent)"


class _Withdrawn(Exception):
    """An input an ``abort`` or the close took back before its admission."""


class DurableRpcServer:
    """One durable product store served over the ordinary RPC framing."""

    # A route's refusal of a model ``set_model``/``cycle_model`` found
    # (DE44zc): raises ``ValueError`` naming it, before anything changes.
    refuse_model: Callable[[DurableProviderProfile], None] | None = None
    # DE44zh: the route's ``/mcp`` (``OrdinaryCatalog.run_mcp``): given
    # ``None`` whether it runs the text, given the notices and the UI it
    # runs it; ``None`` on the explicit host.
    mcp: Callable[[str, Any], bool] | None = None
    # How many ``/mcp`` forms that change a server run on their threads now
    # (``_bash_lock``, review round 2).
    _mcp_changing = 0

    def __init__(
        self,
        open_product: Callable[[], Awaitable[DurableProductSession]],
        *,
        store: Path | None,
        workspace: Path,
        stdin: TextIO,
        stdout_buffer: BinaryIO,
        error_stream: TextIO,
        drain_timeout: float = DRAIN_TIMEOUT,
        models: ModelSource | None = None,
        session_id: str | None = None,
        admit: Callable[[str], str | None] | None = None,
        expand: Callable[[str], tuple[OrdinaryInput | None, str | None]] | None = None,
        commands: Any = None,
    ) -> None:
        self._open_product = open_product
        # DE44e: the ordinary route's outer session ID (``get_state``,
        # ``get_session_stats``; else the conversation ID) and its check of
        # an input's text (an error string refuses it before admission).
        self._session_id = session_id
        self._admit = admit
        # DE44m: the input a text admits and an error string that refuses
        # it (the ordinary route expands skills, templates and commands and,
        # DE44t, resolves file references).
        self._expand = expand
        # DE44v: the extension commands a ``prompt`` runs at once
        # (``ordinary_hooks.OrdinaryHooks``); ``None`` on the explicit host.
        self._commands = commands
        # Where ``set_model``/``cycle_model`` find models (DE43c5).
        self._models = models
        self.store = store
        self._workspace = workspace
        self._stdin = stdin
        self._writer = JsonlWriter(stdout_buffer)
        # DE44zh: the ordinary RPC's dialogs (``extension_ui_request``), for
        # ``/mcp``; answers arrive on the main thread as they are read.
        self._ui = RpcUi(self._writer)
        self._error = error_stream
        self._drain_timeout = drain_timeout
        self._owner: _LoopOwner | None = None
        # Confined to the loop thread.
        self._product: DurableProductSession | None = None
        self._watch: CompletedWatch | None = None
        self._events = CommittedEventWriter(self._writer, self._notice)
        # Held while a prompt admits and answers, and while a snapshot's
        # events are written: a prompt's response precedes its events.
        self._gate: asyncio.Lock | None = None
        self._active: asyncio.Task[None] | None = None
        # Running ``compact`` commands (DE29h), joined at close.
        self._compactions: set[asyncio.Task[None]] = set()
        # Compactions admitted during a resume: they drive nothing until one.
        self._awaiting_resume: set[asyncio.Task[None]] = set()
        # The inputs and ``compact``s not admitted yet, in the order read,
        # each with the future that withdraws it (its result: the refusal).
        self._inputs: dict[asyncio.Task[None], asyncio.Future[str]] = {}
        # How many of them are a ``compact`` that waits for another.
        self._compacts_waiting = 0
        # Set while the first of them waits for a ``compact`` here.
        self._input_waits = asyncio.Event()
        # The last refusal of a resume here (for the RPC ``abort``).
        self._refusal: str | None = None
        # A prompt admitted while an idle compaction here owned execution.
        self._resume_after_compaction = False
        # A ``product.resume()`` of this server is running (``isStreaming``):
        # after it returns, a run a compaction handoff starts is not ours.
        self._product_resuming = False
        # ``self._events.run_open``: whether the last run the written events
        # started has not ended (``isStreaming`` follows the stream the
        # client has seen); ``self._events.refused``: the projection refused.
        self._closing = False
        self._conversation_id = 0
        self._imported: tuple[AgentTranscriptMessage, ...] = ()
        # Main-thread registry of running ``bash`` commands (``_bash_lock``).
        self._bash_lock = threading.Lock()
        self._bash_runs: dict[object, _BashRun] = {}
        self._bash_threads: list[threading.Thread] = []
        # The admissions of what commands queued (DE44zg), awaited at EOF,
        # and the command threads that ran their command (only answering and
        # scheduling that admission is left).
        self._admitting: list[concurrent.futures.Future[None]] = []
        self._answered: set[threading.Thread] = set()
        # Set when a signal ends the server without waiting for the command
        # threads: what they queue afterwards is not admitted.
        self._detached = False

    # -- main thread ----------------------------------------------------------

    def run(self) -> int:
        """Serve until EOF; 0 after a clean close, 1 when the store refused.

        Ctrl+C (130) and SIGTERM or SIGHUP (the ``SystemExit`` of
        ``exit_signals``) abort the run in flight instead of draining it,
        also while EOF already drains; a second Ctrl+C no longer waits for
        code that blocks."""
        with watch_interrupts(leaving=True):
            return self._run()

    def _run(self) -> int:
        owner = _LoopOwner(name=LOOP_THREAD_NAME)
        self._owner = owner
        code = 0
        interrupted = False
        try:
            try:
                live = self._call(self._connect)
            except DurableProductError as error:
                self._diagnostic(open_refusal(error))
                return 1
            except DurableCLIError as error:
                # The profile refused (``build_profile``), as `start` reports.
                self._diagnostic(error.code)
                return error.exit_code
            except Exception:  # noqa: BLE001 - private backend payloads stay private
                self._diagnostic("unavailable")
                return 1
            if live:
                self._call(self._start_startup_resume)
            self._read_loop()
        except (KeyboardInterrupt, SystemExit) as ended:
            interrupted, code = True, _ended_code(ended)
        finally:
            try:
                try:
                    failure = self._shutdown(drain=not interrupted)
                except (KeyboardInterrupt, SystemExit) as ended:
                    code = _ended_code(ended)
                    failure = self._shutdown(drain=False)
            finally:
                owner.stop()
        if failure is not None:
            self._diagnostic(failure)
            code = code or 1
        return code

    def _call(self, body: Callable[[], Awaitable[T]]) -> T:
        assert self._owner is not None
        return self._owner.schedule(body).result()

    def _diagnostic(self, code: str) -> None:
        self._error.write(f"Durable command unavailable: {code}\n")
        self._error.flush()

    def _notice(self, text: str) -> None:
        self._error.write(f"pipy durable rpc: {text}\n")
        self._error.flush()

    def _shutdown(self, *, drain: bool) -> str | None:
        owner = self._owner
        assert owner is not None
        failure: str | None = None
        if not drain:
            self._abort_bash()
        # As the ordinary EOF: every accepted ``bash`` records and answers
        # before the store closes. EOF also waits for the extension commands
        # and what they queued; without draining they must not hold the run
        # in flight, which only the close ends.
        with self._bash_lock:
            self._detached = not drain
            threads = [
                thread
                for thread in self._bash_threads
                if drain or thread.name == _BASH_THREAD_NAME
            ]
        for thread in threads:
            thread.join()
        if drain:
            with self._bash_lock:
                admitting, self._admitting = self._admitting, []
            concurrent.futures.wait(admitting)
        try:
            owner.schedule(lambda: self._close(drain=drain)).result()
        except DurableProductError as error:
            failure = error.code
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            failure = "unavailable"
        return failure

    def _read_loop(self) -> None:
        buffer = JsonlLineBuffer()
        try:
            while True:
                chunk = self._stdin.readline()
                # At EOF a partial last line still counts.
                lines = buffer.flush() if chunk == "" else buffer.feed(chunk)
                for line in lines:
                    if not self._answer_ui(line):
                        self._handle_line(line)
                if chunk == "":
                    return
        finally:
            # Every waiting dialog ends unanswered, as in the ordinary RPC.
            self._ui.close()

    def _answer_ui(self, line: str) -> bool:
        """An ``extension_ui_response`` line, delivered to its dialog
        (DE44zh; one that answers none is ignored, as in Pi)."""
        try:
            command = loads_strict(line)
        except (ValueError, TypeError):
            return False
        if not isinstance(command, dict) or command.get("type") != (
            "extension_ui_response"
        ):
            return False
        self._ui.respond(command)
        return True

    def _handle_line(self, line: str) -> None:
        known = read_command(self._writer, line)
        if known is None:
            return
        ctype, cid, command = known
        try:
            self._dispatch(ctype, cid, command)
        except DurableProductError as error:
            self._respond_error(cid, ctype, open_refusal(error))
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            self._respond_error(cid, ctype, "unavailable")

    def _dispatch(self, ctype: str, cid: Any, command: dict[str, Any]) -> None:
        if ctype in ("prompt", "steer", "follow_up"):
            self._input_command(ctype, cid, command)
            return
        if ctype == "bash":
            self._bash(cid, command.get("command"))
            return
        if ctype == "compact":
            self._compact_command(cid, command.get("customInstructions"))
            return
        if ctype == "abort_bash":
            self._abort_bash()
            self._respond(cid, "abort_bash", None)
            return
        if ctype == "abort":
            self._call(lambda: self._abort_run(cid))
            return
        reader = self._READS.get(ctype)
        if reader is not None:
            data = self._call(lambda: reader(self))
            self._respond(cid, ctype, data)
            return
        if ctype in SETTINGS_COMMANDS:
            error = argument_error(ctype, command)
            if error is not None:
                self._respond_error(cid, ctype, error)
                return
            self._call(lambda: self._configure(cid, ctype, command))
            return
        if ctype in _PRODUCT_CONTROLS:
            self._call(lambda: self._control(_PRODUCT_CONTROLS[ctype]))
            raise AssertionError("busy control dispatch needs its response")
        self._respond_error(cid, ctype, UNSUPPORTED)

    def _input_command(self, command: str, cid: Any, fields: dict[str, Any]) -> None:
        message = fields.get("message")
        if not isinstance(message, str) or not message:
            reason = (
                "prompt requires a non-empty message"
                if command == "prompt"
                else "invalid_request"
            )
            self._respond_error(cid, command, reason)
        elif (images := self._images(cid, command, fields.get("images"))) is None:
            return
        elif self._mcp_changing and not self._request_known(cid):
            # Review round 2: no run starts with the catalog a running
            # ``/mcp`` form changes (its dialogs wait for this client).
            self._respond_error(cid, command, MCP_RUNNING)
        elif (
            self._admit is not None
            and (refused := self._admit(message))
            and not self._request_known(cid)
        ):
            self._respond_error(cid, command, refused)
        elif (
            self._commands is not None or self._expand is not None
        ) and self._request_known(cid):
            # DE44v: a resend of a committed request is answered with its
            # submission; no extension code runs for it again and no file
            # reference is read again (DE44t). The product replays a known
            # key whatever the text, and the text sent may not be admissible
            # as it stands (an ``input`` hook changed it).
            self._dispatch_input(cid, command, fields, OrdinaryInput(_RESENT), ())
        elif self._extension_command(cid, command, message):
            return
        elif self._mcp_command(cid, command, message):
            return
        elif (admitted := self._expanded(cid, command, message)) is None:
            # What an ``input`` hook that handled it queued (DE44zg).
            self._call(self._admit_held)
        else:
            self._dispatch_input(cid, command, fields, admitted, images)

    def _dispatch_input(
        self,
        cid: Any,
        command: str,
        fields: dict[str, Any],
        admitted: OrdinaryInput,
        images: tuple[ImageContent, ...],
    ) -> None:
        # DE44n: Pi's ``content: [text, ...images]``; DE44t: the
        # ``@image:`` images after the listed ones, under the same limits.
        images = (*images, *admitted.images)
        content: str | AgentUserMessage = admitted.text
        if images:
            blocks = [
                {"type": "image", "data": i.data, "mimeType": i.mime_type}
                for i in images
            ]
            if (checked := self._images(cid, command, blocks)) is None:
                return
            try:
                if checked:
                    content = AgentUserMessage(ProductContent(admitted.text), images)
            except (TypeError, ValueError):
                # As the product refuses the same text without images.
                self._respond_error(cid, command, "invalid_request")
                return
        provider_text = admitted.provider_text

        async def admit() -> None:
            if command == "prompt":
                await self._prompt(
                    cid,
                    content,
                    fields.get("streamingBehavior") == "steer",
                    provider_text,
                    admitted.mark,
                )
            else:
                await self._busy_input(cid, command, content, provider_text)
            # What its ``input`` and ``before_agent_start`` hooks queued
            # (DE44zg).
            await self._admit_held()

        self._call(lambda: self._in_order(cid, command, admit))

    def _threads_busy(self) -> bool:
        """Whether a ``bash``, extension command or ``/mcp`` thread still
        works; one that only answers (and schedules the admission of what
        the command queued, DE44zg) is joined, so a transition the client
        sends after the answer meets no ``busy``."""
        with self._bash_lock:
            answered = [t for t in self._bash_threads if t in self._answered]
        for thread in answered:
            thread.join()
        return any(thread.is_alive() for thread in self._bash_threads)

    def _answering(self) -> None:
        """On a side thread, before its answer: its work is done."""
        with self._bash_lock:
            self._answered.add(threading.current_thread())

    async def _admit_held(self) -> None:
        """Admit the inputs the extensions queued (DE44zg,
        ``admit_held_inputs``) and drive the run one started, as ``_prompt``
        drives its input's. A prompt waiting for the idle conversation is
        admitted when a resume here ends; a refusal is one notice."""
        product, gate = self._product, self._gate
        if product is None or gate is None or self._closing:
            return
        try:
            await self._view()
        except DurableProductError:
            return
        async with gate:
            if self._events.refused:
                return
            active = self._active
            running = active is not None and not active.done()
            admitted = await self._held_admitted(product)
        if admitted and (not running or not self._product_resuming):
            self._drive_after_compactions()

    async def _held_admitted(self, product: DurableProductSession) -> bool:
        """Whether ``admit_held_inputs`` admitted any; a refusal is one
        notice."""
        try:
            return bool(await product.admit_held_inputs())
        except DurableProductError as error:
            if not self._closing:
                self._notice(f"queued extension input refused ({error.code})")
            return False

    def _images(
        self, cid: Any, command: str, value: object
    ) -> tuple[ImageContent, ...] | None:
        """``images`` under the ordinary limits (DE44n), or ``None`` once a
        refusal is answered; a resend of a committed request is answered
        with its submission whatever its images."""
        try:
            return checked_image_blocks(value)
        except ImageBlocksRefused as refused:
            if self._request_known(cid):
                return ()
            reason = refused.reason
            self._respond_error(
                cid,
                command,
                "invalid_request" if reason is None else f"images: {reason}",
            )
            return None

    def _extension_command(self, cid: Any, command: str, message: str) -> bool:
        """Whether ``message`` names an extension command, answered here
        (DE44v): ``prompt`` runs it at once on a thread of its own and is
        answered ``handled`` when it returns (a failed command is Pi's
        ``extension_error`` first), ``steer`` and ``follow_up`` refuse it as
        Pi ``_throwIfExtensionCommand`` does."""
        commands = self._commands
        name = None if commands is None else commands.command(message)
        if name is None:
            return False
        if command != "prompt":
            self._respond_error(
                cid,
                command,
                f'Extension command "/{name}" cannot be queued. Use prompt() '
                "or execute the command when not streaming.",
            )
            return True

        def run() -> None:
            outcome = commands.run_command(message)
            self._answering()
            if outcome.error is not None:
                self._writer.write_line(
                    {
                        "type": "extension_error",
                        "extensionPath": f"command:{outcome.name}",
                        "event": "command",
                        "error": outcome.error,
                    }
                )
            self._respond(cid, "prompt", {"disposition": "handled"})
            # What the command queued runs as the ordinary loop runs it; on
            # the loop, after this thread ends (a transition refuses while
            # a command's thread is alive).
            with self._bash_lock:
                if self._detached:
                    return  # A signal ended the server; its loop may be gone.
                assert self._owner is not None
                admitting = self._owner.schedule(self._admit_held)
                self._admitting = [f for f in self._admitting if not f.done()]
                self._admitting.append(admitting)

        thread = threading.Thread(
            target=run, name="pipy-durable-rpc-command", daemon=True
        )
        # Joined with the ``bash`` threads: a command answers before EOF
        # closes the store.
        with self._bash_lock:
            self._bash_threads = [t for t in self._bash_threads if t.is_alive()]
            self._answered &= set(self._bash_threads)
            self._bash_threads.append(thread)
        thread.start()
        return True

    def _mcp_command(self, cid: Any, command: str, message: str) -> bool:
        """Whether ``message`` is ``/mcp``, answered here (DE44zh) as the
        ordinary RPC answers its session command, after the extension
        commands: ``prompt`` runs it at once on a thread of its own, its
        notices and the server choice and the redirect URL of a sign-in as
        ``extension_ui_request`` dialogs, and is answered ``handled`` when
        it returns; ``steer`` and ``follow_up`` refuse it. A form that
        changes a server takes effect at the next idle admission; it refuses
        while a run or compaction is live or queued, and an input refuses
        while it runs (review round 2)."""
        run = self.mcp
        if run is None or message.partition(" ")[0] != "/mcp":
            return False
        if not run(message, None):
            return False
        if command != "prompt":
            self._respond_error(
                cid,
                command,
                'Extension command "/mcp" cannot be queued. Use prompt() '
                "or execute the command when not streaming.",
            )
            return True
        from pipy_harness.ordinary_catalog import busy_mcp, mcp_changes_servers

        changing = mcp_changes_servers(message.partition(" ")[2])
        product = self._product
        if changing and product is not None:
            if self._inputs or not self._call(product._catalog_settled):
                # Review round 2: a change waits for no run; while one is
                # live or queued in the store it refuses.
                self._respond_error(cid, command, busy_mcp(message))
                return True
        if changing:
            with self._bash_lock:
                self._mcp_changing += 1
        body = functools.partial(self._run_mcp, run, cid, message, changing)
        thread = threading.Thread(target=body, name="pipy-durable-rpc-mcp", daemon=True)
        # Joined with the ``bash`` threads: it answers before EOF closes the
        # store.
        with self._bash_lock:
            self._bash_threads = [t for t in self._bash_threads if t.is_alive()]
            self._bash_threads.append(thread)
        thread.start()
        return True

    def _run_mcp(
        self, run: Callable[[str, Any], bool], cid: Any, message: str, changing: bool
    ) -> None:
        """On its thread: ``/mcp`` with the client's dialogs, then the
        ``prompt``'s response."""
        from pipy_harness.native.mcp.sign_in import open_browser
        from pipy_harness.ordinary_catalog import McpUiPorts

        ui = McpUiPorts(
            select=self._ui.select, open_url=open_browser, ask_input=self._ui.input
        )

        def notify(kind: str, text: str) -> None:
            self._ui.notify(str(text), kind)

        failed: str | None = None
        try:
            run(message, (notify, ui))
        except Exception as error:  # noqa: BLE001 - becomes the prompt's error
            failed = f"{type(error).__name__}: {error}"
        finally:
            if changing:
                with self._bash_lock:
                    self._mcp_changing -= 1
        self._answering()
        if failed is None:
            self._respond(cid, "prompt", {"disposition": "handled"})
        else:
            self._respond_error(cid, "prompt", failed)

    def _expanded(self, cid: Any, command: str, message: str) -> OrdinaryInput | None:
        """The input ``message`` admits (DE44m, DE44t), or ``None`` once a
        refusal or an ``input`` hook's handling (DE44v) is answered; a
        resend of a committed request is answered with its submission
        whatever its text."""
        if self._expand is None:
            return OrdinaryInput(message)
        admitted, refused = self._expand(message)
        if refused is None and admitted is not None:
            return admitted
        if self._request_known(cid):
            return OrdinaryInput(message)
        if refused is None:
            self._respond(cid, command, {"disposition": "handled"})
        else:
            self._respond_error(cid, command, refused)
        return None

    def _request_known(self, cid: Any) -> bool:
        """A string ``id`` a committed submission already holds: its resend
        is answered with that submission, so the input check (``admit``)
        does not apply to it."""
        if not isinstance(cid, str):
            return False

        async def known() -> bool:
            assert self._product is not None
            return await self._product._request_known(cid)

        return self._call(known)

    def _compact_command(self, cid: Any, instructions: object) -> None:
        if instructions is not None and not isinstance(instructions, str):
            self._respond_error(cid, "compact", "customInstructions must be a string")
            return
        if self._mcp_changing:
            # Review round 3: no compaction admitted while a ``/mcp`` form
            # changes the servers (its dialogs wait for this client).
            self._respond_error(cid, "compact", MCP_RUNNING)
            return
        self._call(
            lambda: self._in_order(
                cid, "compact", lambda: self._start_compact(cid, instructions)
            )
        )

    # -- bash -----------------------------------------------------------------

    def _bash(self, cid: Any, cmd: object) -> None:
        """Run one command on its own thread; record, then answer it."""
        if not isinstance(cmd, str) or not cmd:
            self._respond_error(cid, "bash", "bash requires a non-empty command")
            return
        identity = object()
        run = _BashRun()
        thread = threading.Thread(
            target=self._run_bash,
            args=(cid, cmd, identity, run),
            name=_BASH_THREAD_NAME,
            daemon=True,
        )
        with self._bash_lock:
            self._bash_runs[identity] = run
            self._bash_threads = [t for t in self._bash_threads if t.is_alive()]
            self._bash_threads.append(thread)
        thread.start()

    def _run_bash(self, cid: Any, cmd: str, identity: object, run: _BashRun) -> None:
        """On its thread: the command, its record, then the response."""
        data, refused = self._recorded_bash(cid, cmd, identity, run)
        self._answering()
        if refused is None:
            self._respond(cid, "bash", data)
        else:
            self._respond_error(cid, "bash", refused)

    def _recorded_bash(
        self, cid: Any, cmd: str, identity: object, run: _BashRun
    ) -> tuple[dict[str, Any], str | None]:
        """The response's data of the command run and recorded here, and the
        error it is answered with instead."""
        relay = _BashUpdateRelay()

        def emit_updates() -> None:
            while (delta := relay.take()) is not None:
                update: dict[str, Any] = {
                    "type": "bash_execution_update",
                    "delta": delta,
                }
                if cid is not None:
                    update = {"id": cid, **update}
                self._writer.write_line(update)

        emitter = threading.Thread(
            target=emit_updates, name="pipy-durable-rpc-bash-output", daemon=True
        )
        emitter.start()
        result = None
        error: Exception | None = None
        try:
            result = run_command(
                cmd,
                CommandPolicy(workspace_root=self._workspace),
                cancel_event=run.cancel_event,
                output_callback=relay.admit,
            )
        except Exception as exc:  # noqa: BLE001 - becomes one RPC error response
            error = exc
        finally:
            relay.close()
            emitter.join()
        # The ordinary terminal fixation: an abort mark seen here wins.
        with self._bash_lock:
            aborted = run.abort_requested
            self._bash_runs.pop(identity, None)
        data: dict[str, Any]
        if aborted:
            data = {
                "output": "" if result is None else result.stdout + result.stderr,
                "exitCode": None,
                "cancelled": True,
                "truncated": False if result is None else result.truncated,
            }
        elif error is not None or result is None:
            return {}, f"{type(error).__name__}: {error}"
        else:
            data = {
                "output": result.stdout + result.stderr,
                "exitCode": result.exit_code,
                "cancelled": result.status is CommandStatus.CANCELLED,
                "truncated": result.truncated,
            }
        record = {"command": cmd, **data}
        try:
            self._call(lambda: self._record_bash(record))
        except DurableProductError as refused:
            return {}, refused.code
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            return {}, "unavailable"
        return data, None

    async def _record_bash(self, record: dict[str, Any]) -> None:
        product = self._product
        if product is None:
            raise DurableProductError("closed")

        def append(tx: DurableHostTransaction) -> Awaitable[int]:
            return tx.append_entry(BASH_EXECUTION_KIND, record)

        # Annotated: the callback's value type is not inferred through the
        # ``T | Awaitable[T]`` union.
        recorded: int = await product.commit(append)
        assert type(recorded) is int

    def _abort_bash(self) -> None:
        with self._bash_lock:
            runs = list(self._bash_runs.values())
            for run in runs:
                run.abort_requested = True
        for run in runs:
            run.cancel_event.set()

    # -- responses ------------------------------------------------------------

    def _respond(self, cid: Any, command: str, data: Any) -> None:
        respond(self._writer, cid, command, data)

    def _respond_error(self, cid: Any, command: str, message: str) -> None:
        respond_error(self._writer, cid, command, message)

    # -- loop thread: connection and events ------------------------------------

    async def _connect(self) -> bool:
        """Open the store, replay its committed facts; True when a task is
        not terminal yet (the unfinished run to resume once)."""
        self._gate = asyncio.Lock()
        self._product = await self._open_product()
        return await self._attach()

    async def _attach(self) -> bool:
        assert self._product is not None and self._gate is not None
        # A migrated store's imported branch leads the listed messages
        # (DE44j); it cannot change while this server binds the store.
        self._imported = await self._product.imported_history()
        watch = await self._product.observe_completed()
        self._watch = watch
        snapshot = watch.snapshot
        self._conversation_id = snapshot.conversation_id
        self._events.bind(snapshot.conversation_id)
        try:
            self._project(snapshot)
        except BaseException:
            watch.stop()
            raise
        gate = self._gate

        async def listen(later: CompletedSnapshot) -> None:
            async with gate:
                self._project(later)

        watch.start(listen)
        return await self._live_work()

    def _project(self, snapshot: CompletedSnapshot) -> None:
        """Write the events of every committed fact not written yet."""
        self._events.apply(snapshot)

    async def _live_work(self) -> bool:
        product = self._product
        assert product is not None
        cursor = None
        while True:
            page = await product.inspect(cursor=cursor)
            assert isinstance(page, InspectionPage)
            if page.tasks:
                return True
            cursor = page.next
            if cursor is None:
                return False

    # -- loop thread: commands ------------------------------------------------

    async def _in_order(
        self, cid: Any, command: str, admit: Callable[[], Awaitable[None]]
    ) -> None:
        """Run a command that admits work after those read before it.

        Returns once it is done, or once it or one ahead of it waits for a
        ``compact`` here: the main thread reads on meanwhile, so ``abort``
        and the reads are served. The command then answers (its refusal
        too) when its turn comes."""
        ahead = next(reversed(self._inputs), None)
        withdrawn: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        async def run() -> None:
            try:
                if ahead is not None:
                    await asyncio.wait([ahead])
                if withdrawn.done():
                    raise _Withdrawn(withdrawn.result())
                await admit()
            except _Withdrawn as refused:
                self._respond_error(cid, command, str(refused))
            except DurableProductError as error:
                self._respond_error(cid, command, open_refusal(error))
            except Exception:  # noqa: BLE001 - private backend payloads stay private
                self._respond_error(cid, command, "unavailable")

        work = asyncio.create_task(run())
        self._inputs[work] = withdrawn
        work.add_done_callback(lambda done: self._inputs.pop(done, None))
        waits = asyncio.create_task(self._input_waits.wait())
        await asyncio.wait([work, waits], return_when=asyncio.FIRST_COMPLETED)
        waits.cancel()

    async def _wait_for_compactions(self, driving: list[asyncio.Task[Any]]) -> None:
        """An input of :meth:`_in_order` waits for what drives a ``compact``
        beside the idle conversation, or refuses once it is withdrawn."""
        work = asyncio.current_task()
        assert work is not None
        withdrawn = self._inputs[work]
        self._input_waits.set()
        try:
            while driving and not withdrawn.done():
                waited: list[asyncio.Future[Any]] = [*driving, withdrawn]
                await asyncio.wait(waited, return_when=asyncio.FIRST_COMPLETED)
                driving = [t for t in driving if not t.done()]
        finally:
            self._input_waits.clear()
        if withdrawn.done():
            raise _Withdrawn(withdrawn.result())

    def _withdraw_inputs(self, refusal: str) -> list[asyncio.Task[None]]:
        """Every input still waiting answers ``refusal``; returns the tasks
        to join (one already admitting finishes that)."""
        for withdrawn in self._inputs.values():
            if not withdrawn.done():
                withdrawn.set_result(refusal)
        return list(self._inputs)

    async def _prompt(
        self,
        cid: Any,
        message: str | AgentUserMessage,
        steer: bool,
        provider_text: str | None = None,
        mark: int | None = None,
    ) -> None:
        product, gate = self._product, self._gate
        assert product is not None and gate is not None
        while True:
            await self._view()
            if (ahead := self._compactions_ahead()) and not product._executing():
                # A compaction holds the product control and drives nothing
                # yet (or no longer): the product would wait for it.
                await self._wait_for_compactions(ahead)
                continue
            async with gate:
                if self._events.refused:
                    self._respond_error(cid, "prompt", UNSUPPORTED)
                    return
                # Read under the gate: a finishing compaction may have
                # started a resume while the view drained.
                active = self._active
                running = active is not None and not active.done()
                compacting = self._compacting_here()
                try:
                    receipt = await product.submit(
                        message,
                        request_id=cid if isinstance(cid, str) else None,
                        when_idle="reject" if running or compacting else None,
                        when_busy="steer" if steer else "followUp",
                        provider_text=provider_text,
                        held_mark=mark,
                    )
                except DurableProductError as error:
                    if not (running or compacting) or error.code != "idle":
                        raise
                else:
                    # What its hooks queued waits for its run's end (DE44zi:
                    # each a run of its own, as the ordinary loop takes it).
                    disposition = (
                        "queued" if receipt.generation_task_id is None else "started"
                    )
                    self._respond(cid, "prompt", {"disposition": disposition})
                    if not running or not self._product_resuming:
                        # Our product resume returned (its task may still
                        # drain): the run is a compaction's or nobody's, so
                        # the input needs a resume of its own afterwards.
                        self._drive_after_compactions()
                    return
            if any(not t.done() for t in self._compactions):
                # The idle compaction, or the ended run's resume that still
                # drives one. Not under the gate: events are written.
                await self._wait_for_compactions(
                    [*compacting, *([active] if active and running else [])]
                )
                continue
            # The final boundary committed first. Let the previous resume
            # finish its event drain before admitting an idle run of our own.
            assert active is not None
            await asyncio.gather(active, return_exceptions=True)

    async def _start_startup_resume(self) -> None:
        self._start_resume(startup=True)

    def _drive_after_compactions(self) -> None:
        """Resume what a prompt admitted, unless an idle ``compact`` here
        owns execution.

        That compaction drives the runs its summary starts, also the one a
        prompt just queued on. A resume started now would register as a
        second owner while it waits, so the last compaction to end starts it
        instead (``_compact``); an empty ``no_input`` then stays quiet.
        """
        if self._compacting_here():
            self._resume_after_compaction = True
        else:
            self._start_resume(startup=False)

    def _running_here(self) -> set[asyncio.Task[None]]:
        work = (self._active, *self._compactions, *self._inputs)
        return {t for t in work if t is not None and not t.done()}

    def _compacting_here(self) -> list[asyncio.Task[None]]:
        current = asyncio.current_task()
        # One sent during a run drives only in its handoff, after that run.
        product = self._product
        driving = product is not None and product._handoff_drives > 0
        return [
            t
            for t in self._compactions
            if not t.done()
            and t is not current
            and (driving or t not in self._awaiting_resume)
        ]

    def _compactions_ahead(self) -> list[asyncio.Task[Any]]:
        """What holds the product control for a compaction or queues for it,
        also a handoff that has not found yet whether it drives."""
        product = self._product
        handoffs = () if product is None else product._handoffs
        return [*self._compacting_here(), *(t for t in handoffs if not t.done())]

    def _start_resume(self, *, startup: bool) -> None:
        previous = self._active
        if previous is None or previous.done():
            self._active = asyncio.get_running_loop().create_task(self._resume(startup))
            return

        # A resume is still finishing (its product run may already have
        # returned): one more runs after it, so newly placed input is never
        # left without a resume. With nothing left it stays quiet.
        async def after() -> None:
            await asyncio.gather(previous, return_exceptions=True)
            if self._closing:
                return
            if self._compacting_here():
                # A compaction here took over meanwhile: it drives the run;
                # the last one to end starts this resume (``_compact``).
                self._resume_after_compaction = True
                return
            await self._resume(True)

        self._active = asyncio.get_running_loop().create_task(after())

    async def _resume(self, startup: bool) -> None:
        product, watch = self._product, self._watch
        assert product is not None and watch is not None
        self._product_resuming = True
        try:
            result = await product.resume()
        except DurableProductError as error:
            self._refusal = error.code
            if not (startup and error.code == "no_input") and not self._closing:
                self._notice(f"run refused ({error.code})")
            return
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            self._refusal = "unavailable"
            if not self._closing:
                self._notice("run refused (unavailable)")
            return
        finally:
            self._product_resuming = False
        if result.status == "held":
            self._notice(
                f"run {result.task_id} is held for an operator decision; see "
                "`pipy durable inspect`, `pipy durable adjudicate-interrupted` "
                "and `pipy durable verify-blocked`"
            )
        try:
            # Every fact the run committed is written before it counts as
            # ended (for EOF and for the next command).
            await watch.drain()
        except ProjectionClosed:
            return
        # A queued extension input waits for the idle conversation (DE44zi).
        await self._admit_held()

    async def _start_compact(self, cid: Any, instructions: str | None) -> None:
        product = self._product
        assert product is not None
        self._compacts_waiting += 1
        try:
            while (ahead := self._compactions_ahead()) and not product._resuming():
                # It would wait on the product control, where no abort
                # reaches it.
                await self._wait_for_compactions(ahead)
        except _Withdrawn:
            self._compacts_waiting -= 1
            self._resume_what_is_left()
            raise
        self._compacts_waiting -= 1
        self._compactions = {t for t in self._compactions if not t.done()}
        self._compactions.add(
            asyncio.get_running_loop().create_task(self._compact(cid, instructions))
        )

    async def _compact(self, cid: Any, instructions: str | None) -> None:
        """Answer once the compaction is terminal (Pi RPC ``compact``)."""
        try:
            await self._compact_once(cid, instructions)
        finally:
            self._awaiting_resume.discard(asyncio.current_task())
            self._resume_what_is_left()

    def _resume_what_is_left(self) -> None:
        """The last compaction to end starts the resume a prompt left to it;
        one that still waits for its turn owns execution next."""
        if (
            self._resume_after_compaction
            and not self._compacts_waiting
            and not self._compacting_here()
        ):
            self._resume_after_compaction = False
            if not self._closing:
                self._start_resume(startup=True)

    async def _compact_once(self, cid: Any, instructions: str | None) -> None:
        product, gate = self._product, self._gate
        assert product is not None and gate is not None
        work = asyncio.current_task()
        if product._resuming() and work is not None:
            # compact() decides before its first await: admitted during a
            # resume, it drives only in its handoff once the latest run is
            # inactive, and otherwise waits for a resume (DE43c3 round 17).
            self._awaiting_resume.add(work)
        try:
            result = await product.compact(instructions)
        except DurableProductError as error:
            self._respond_error(cid, "compact", error.code)
            return
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            self._respond_error(cid, "compact", "unavailable")
            return
        # The committed facts it caused are written before its response.
        try:
            await self._view()
        except DurableProductError:
            pass
        async with gate:
            if result.status == "completed":
                self._respond(cid, "compact", result.to_tree())
            else:
                detail = "" if result.reason is None else f" ({result.reason})"
                self._respond_error(
                    cid, "compact", f"compaction {result.status}{detail}"
                )

    async def _busy_input(
        self,
        cid: Any,
        command: str,
        message: str | AgentUserMessage,
        provider_text: str | None = None,
    ) -> None:
        product, gate = self._product, self._gate
        assert product is not None and gate is not None
        control = product.steer if command == "steer" else product.follow_up
        async with gate:
            receipt = await control(
                message,
                request_id=cid if isinstance(cid, str) else None,
                provider_text=provider_text,
            )
            self._respond(
                cid,
                command,
                {"disposition": "queued", "submissionId": receipt.submission_id},
            )

    async def _abort_run(self, cid: Any) -> None:
        """Pi RPC ``abort``: answer once the marked work has retired; the
        events it committed are written first. RPC drives its runs, so when
        nothing executes the marked work any more it gets a resume of its
        own (abort handlers only). Marked work a resume left (one refused,
        such as a retry that needs its selection) answers that refusal.
        Inputs waiting for a ``compact`` are withdrawn too: each answers
        ``aborted``."""
        product, gate = self._product, self._gate
        assert product is not None and gate is not None
        if inputs := self._withdraw_inputs("aborted"):
            await asyncio.wait(inputs)
        reached = await product._abort_reached()
        if reached and await product._abort_pending(reached):
            self._refusal = None
            self._drive_after_compactions()
        while True:
            work = [
                t
                for t in (self._active, *self._compacting_here())
                if t is not None and not t.done()
            ]
            if not work:
                break
            await asyncio.gather(*work, return_exceptions=True)
        await self._view()
        if reached and await product._abort_pending(reached):
            async with gate:
                self._respond_error(cid, "abort", self._refusal or "unavailable")
            return
        async with gate:
            self._respond(cid, "abort", None)

    async def _control(self, method: str) -> None:
        product = self._product
        assert product is not None
        await getattr(product, method)()

    async def _configure(self, cid: Any, ctype: str, command: dict[str, Any]) -> None:
        """A configuration command (DE43c5): one ``configure`` commit, the
        ordinary response, then ``thinking_level_changed`` when the effective
        level changed."""
        product, gate = self._product, self._gate
        assert product is not None and gate is not None
        before = await product.configuration()
        data: Any = None
        if ctype in ("set_model", "cycle_model"):
            target = await self._model_target(ctype, command, before)
            if target is not None:
                models = self._models
                found = (
                    None
                    if models is None
                    else await asyncio.to_thread(models.profile, *target)
                )
                refusal = "unknown provider/model" if found is None else None
                if found is not None and self.refuse_model is not None:
                    try:
                        self.refuse_model(found)
                    except ValueError as error:
                        # A named refusal of the route (DE44zc), nothing
                        # changed: the model its hooks cannot run on.
                        refusal = str(error)
                if refusal is not None:
                    async with gate:
                        self._respond_error(cid, ctype, refusal)
                    return
                assert found is not None
                await product.configure(**switched(found, before.thinking))
                after = await product.configuration()
                data = model(after.provider, after.model)
                if ctype == "cycle_model":
                    data = {
                        "model": data,
                        "thinkingLevel": after.thinking,
                        "isScoped": bool(getattr(models, "scoped", False)),
                    }
        elif ctype == "cycle_thinking_level":
            profile = product._config.profile
            level = next_level(
                None if profile is None else profile._driver.spec, before.thinking
            )
            if level is not None:
                await product.configure(thinking=level)
                data = {"level": level}
        else:
            await product.configure(**setting(ctype, command))
        after = await product.configuration()
        async with gate:
            self._respond_configured(cid, ctype, data)
            if after.thinking != before.thinking:
                self._writer.write_line(
                    {"type": "thinking_level_changed", "level": after.thinking}
                )

    async def _model_target(
        self, ctype: str, command: dict[str, Any], before: Any
    ) -> tuple[str, str] | None:
        """``set_model``'s provider/model, or the model ``cycle_model``
        moves to (``None``: nothing to cycle to)."""
        if ctype == "set_model":
            return command["provider"], command["modelId"]
        models = self._models
        available = [] if models is None else await asyncio.to_thread(models.available)
        return next_model(available, (before.provider, before.model))

    def _respond_configured(self, cid: Any, ctype: str, data: Any) -> None:
        if data is None and ctype.startswith("cycle_"):
            # Pi's ``... | null``: nothing to cycle to answers ``data: null``.
            record: dict[str, Any] = {
                "type": "response",
                "command": ctype,
                "success": True,
            }
            if cid is not None:
                record = {"id": cid, **record}
            self._writer.write_line({**record, "data": None})
        else:
            self._respond(cid, ctype, data)

    async def _view(self) -> CompletedSnapshot:
        watch = self._watch
        assert watch is not None
        try:
            return await watch.drain()
        except ProjectionClosed:
            raise DurableProductError("unavailable") from None

    def _streaming(self) -> bool:
        """A run executes here and its written events have not ended it
        (without events, after the projection refused a shape: it executes).

        Only while this server's ``product.resume()`` holds the product
        control and executes: before (waiting behind a compaction drive) and
        after it, a run a compaction handoff drives belongs to that
        compaction, even while the resume task still drains (DE43c3 rounds
        19 and 33). ``get_state`` drains first, so the returned run's end is
        written."""
        product = self._product
        executing = product is not None and product._resume_executing()
        return (
            self._product_resuming
            and executing
            and (self._events.run_open or self._events.refused)
        )

    async def _get_state(self) -> dict[str, Any]:
        snapshot = await self._view()
        product = self._product
        assert product is not None
        configured = await product.configuration()
        return {
            "model": model(configured.provider, configured.model),
            "thinkingLevel": configured.thinking,
            "isStreaming": self._streaming(),
            "isCompacting": await self._product_compacting(),
            "steeringMode": configured.steering_mode,
            "followUpMode": configured.follow_up_mode,
            "sessionFile": None if self.store is None else str(self.store),
            "sessionId": self._session_id or str(snapshot.conversation_id),
            "sessionName": await product._read(
                lambda: product._header().get("session_name")
            )
            or None,
            "autoCompactionEnabled": configured.auto_compaction,
            "messageCount": len(committed_messages(snapshot, self._imported)),
            "pendingMessageCount": snapshot.pending_input_count,
        }

    async def _product_compacting(self) -> bool:
        product = self._product
        assert product is not None
        return await product._compacting()

    async def _get_messages(self) -> dict[str, Any]:
        return {"messages": committed_messages(await self._view(), self._imported)}

    async def _get_last_assistant_text(self) -> dict[str, Any]:
        return last_assistant_text(await self._view(), self._imported)

    async def _get_session_stats(self) -> dict[str, Any]:
        return session_stats(await self._view(), self.store, self._session_id)

    async def _get_commands(self) -> dict[str, Any]:
        # DE44v: an activated extension's commands; prompt templates and
        # skills are not listed yet.
        commands = self._commands
        return {"commands": [] if commands is None else commands.listed()}

    _READS: dict[str, Callable[[DurableRpcServer], Awaitable[dict[str, Any]]]] = {
        "get_state": _get_state,
        "get_messages": _get_messages,
        "get_last_assistant_text": _get_last_assistant_text,
        "get_session_stats": _get_session_stats,
        "get_commands": _get_commands,
    }

    # -- loop thread: close ---------------------------------------------------

    async def _close(self, *, drain: bool) -> None:
        if drain:
            # As the ordinary EOF: let the active run and any compaction
            # finish (bounded), also a resume a finishing compaction starts.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self._drain_timeout
            while (pending := self._running_here()) and loop.time() < deadline:
                await asyncio.wait(pending, timeout=deadline - loop.time())
        self._closing = True
        running = {t for t in (self._active, *self._compactions) if t is not None}
        running.update(self._withdraw_inputs("closed"))
        watch, product = self._watch, self._product
        self._watch = self._product = None
        if watch is not None:
            watch.stop()
        if product is not None:
            await product.close()
        if running:
            await asyncio.gather(*running, return_exceptions=True)


def _ended_code(ended: KeyboardInterrupt | SystemExit) -> int:
    if isinstance(ended, KeyboardInterrupt):
        return 130
    return ended.code if isinstance(ended.code, int) else 1


def last_assistant_text(
    snapshot: CompletedSnapshot, imported: Sequence[AgentTranscriptMessage] = ()
) -> dict[str, Any]:
    """``get_last_assistant_text`` from one committed view, after the
    ``imported`` branch of a migrated store (DE44j)."""
    shown = (*imported, *(message.decode() for message in snapshot.messages))
    for value in reversed(shown):
        if isinstance(value, AgentAssistantMessage) and value.content.value:
            return {"text": value.content.value}
    return {"text": None}


def session_stats(
    snapshot: CompletedSnapshot, store: Path | None, session_id: str | None = None
) -> dict[str, Any]:
    """``get_session_stats`` from one committed view (``store`` ``None``:
    Memory; ``session_id`` the outer ID when one names the session)."""
    user = assistant = tool_results = tool_calls = 0
    for message in snapshot.messages:
        value = message.decode()
        if isinstance(value, AgentUserMessage):
            user += 1
        elif isinstance(value, AgentAssistantMessage):
            assistant += 1
            tool_calls += len(value.tool_calls)
        elif isinstance(value, AgentToolResultMessage):
            tool_results += 1
    # A terminal ``!`` line (DE44zl) is the user message ``get_messages``
    # lists; a ``!!`` line or an RPC ``bash`` is no message of the model's.
    user += sum(display.kind == SHELL_LINE_KIND for display in snapshot.displays)
    tokens = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    cost = 0.0
    ledger = None if snapshot.usage is None else snapshot.usage.thaw()
    models = ledger.get("models", {}) if isinstance(ledger, dict) else {}
    for usage in models.values():
        tokens["input"] += usage["input"]
        tokens["output"] += usage["output"]
        tokens["cacheRead"] += usage["cacheRead"]
        tokens["cacheWrite"] += usage["cacheWrite"]
        cost += usage["cost"]["total"]
    return {
        "sessionFile": None if store is None else str(store),
        "sessionId": session_id or str(snapshot.conversation_id),
        "userMessages": user,
        "assistantMessages": assistant,
        "toolCalls": tool_calls,
        "toolResults": tool_results,
        "totalMessages": len(committed_messages(snapshot)),
        "tokens": {**tokens, "total": sum(tokens.values())},
        "cost": cost,
    }


def committed_messages(
    snapshot: CompletedSnapshot, imported: Sequence[AgentTranscriptMessage] = ()
) -> list[dict[str, Any]]:
    """The completed messages with the ``bash`` records at their place,
    after the ``imported`` branch of a migrated store (DE44j: its system
    messages included, as the ordinary ``get_messages`` lists a tree)."""
    shown: list[dict[str, Any]] = [serialize_message(m) for m in imported]
    shown.extend(record for _, record in listed_messages(snapshot))
    return shown


def listed_messages(snapshot: CompletedSnapshot) -> list[tuple[int, dict[str, Any]]]:
    """The committed part of ``get_messages`` with each record's entry ID
    (the tree of ``get_tree``, DE44q, lists the same records)."""
    return [(key, record) for key, record, _ in listed_records(snapshot)]


def listed_entries(
    snapshot: CompletedSnapshot,
) -> list[tuple[int, dict[str, Any] | CustomEntryRecord, CustomMessageRecord | None]]:
    """:func:`listed_records` with each ``ctx.append_entry`` record (DE44zi)
    at its place: the entries of ``get_tree`` and ``get_entries`` (Pi's
    ``custom`` entry), which ``get_messages`` leaves out."""
    return listed_records(snapshot, entries=True)


def listed_records(
    snapshot: CompletedSnapshot, *, entries: bool = False
) -> list[tuple[int, Any, CustomMessageRecord | None]]:
    """:func:`listed_messages` with the custom message (DE44zf) each record
    lists, ``None`` for another record; ``entries``: also each
    ``ctx.append_entry`` record (its :class:`CustomEntryRecord` in the
    record's place)."""
    shown: list[tuple[int, Any, CustomMessageRecord | None]] = []
    displays = list(snapshot.displays)
    for index, message in enumerate((*snapshot.messages, None)):
        while displays and displays[0].after == index:
            display = displays.pop(0)
            if entries:
                data = None if display.data is None else display.data.thaw()
                entry = custom_entry_record(display.kind, data)
                if entry is not None:
                    shown.append((display.entry_id, entry, None))
                    continue
            record = display_message(display)
            if record is not None:
                data = None if display.data is None else display.data.thaw()
                custom = shown_record(display.kind, data)
                shown.append((display.entry_id, record, custom))
        if message is None:
            break
        value = message.decode()
        assert isinstance(
            value, (AgentUserMessage, AgentAssistantMessage, AgentToolResultMessage)
        )
        # A custom message a run took as its input (DE44zg) lists as one.
        shown.append((message.entry_id, serialize_message(value), message.custom))
    return shown


def run_durable_rpc(
    command: DurableCommand,
    *,
    stdin: TextIO | None = None,
    stdout_buffer: BinaryIO | None = None,
    error_stream: TextIO | None = None,
) -> int:
    """Serve one durable store over the ordinary RPC framing until EOF."""
    assert command.workspace is not None
    workspace = command.workspace
    hosts: list[HostAgent] = []
    errors = sys.stderr if error_stream is None else error_stream

    def notify(line: str) -> None:
        # The host's diagnostics go where the server's own go.
        errors.write(f"pipy: {line}\n")
        errors.flush()

    async def open_product() -> DurableProductSession:
        # Imported lazily: the provider catalog is only built for a run.
        from pipy_harness import durable_cli

        profile = durable_cli.build_profile(command)
        tools: dict[str, ToolRegistration] | None = {} if command.no_tools else None
        # DE24e2c: the workspace's extension and MCP tools, closed once the
        # server closed the product session.
        hosts.append(durable_cli.open_agent(command, notify))
        factory = (
            open_durable_product_session
            if command.store.exists()
            else create_durable_product_session
        )
        return await factory(
            command.store,
            workspace=workspace,
            profile=profile,
            tools=tools,
            restart_limit=command.restart_limit,
            agent=hosts[-1].agent,
        )

    assert command.provider is not None and command.model is not None
    server = DurableRpcServer(
        open_product,
        store=command.store,
        workspace=workspace,
        stdin=sys.stdin if stdin is None else stdin,
        stdout_buffer=sys.stdout.buffer if stdout_buffer is None else stdout_buffer,
        error_stream=errors,
        models=CatalogModels(command),
    )
    try:
        return server.run()
    finally:
        for host in hosts:
            host.close()


__all__ = ["DurableRpcServer", "run_durable_rpc"]
