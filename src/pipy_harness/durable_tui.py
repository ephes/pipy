"""Opt-in terminal UI over one durable product store (DE42, in progress).

``pipy durable tui --store PATH --workspace DIR --provider P --model M``
opens (or, when the path does not exist, creates) a durable SQLite product
session and drives it from the ordinary terminal UI. Plain interactive
``pipy`` drives the same session when the durable session policy selects a
durable session (DE44f, ``tui_durable``); each route hands in a
:class:`TerminalBinding`.

Ownership: one asyncio loop on a private thread (the sync SDK's
``_LoopOwner``) owns the product session, its ``observe_completed`` watch and
every product call, as the session is loop-affiliated. The main thread owns
the terminal (``TerminalUi``), reads prompts and watches for interrupt keys
while a run executes. The transcript
is painted only from committed facts (``native/ui/durable_transcript.py``);
nothing typed is shown as sent before its admission commits.

Reopen drives the supported resume action once: ``resume()`` dispatches
whatever the store holds for the selected run (an interrupted unsafe tool
settles as one uncertain error result) and returns at once for a run that
already ended. A held run stays held and is reported; operator decisions
remain the headless ``authorize-retry``, ``adjudicate-interrupted`` and
``verify-blocked``.
An authorized retry runs only under its explicit selection (headless
``resume --task --resolution-nonce``); a reopen that finds one waiting names
it and takes no input.

``/compact [instructions]`` (DE29h) compacts the context through the
product's ``compact()`` and reports its outcome as a notice; the summary is
context for the next request and is not painted.

``/clone`` forks the bound conversation at its newest
visible entry, ``/fork <entry-id>`` at that entry (DE30f, DE42u1); the TUI
then draws the fork's view: its inherited history as restored rows, then
its own. Bare ``/fork`` selects a prompt to edit on a fork just before it;
``/tree`` lists the bound path and its fork children.

Escape while a run or ``/compact`` executes calls the product's ``abort()``
(DE43c4) on the loop thread; the run's committed end is painted as any other
(``Operation aborted``), a refusal as other refused controls. Ctrl+C
disconnects and aborts nothing.

A migrated store paints its imported branch once as restored history
above its durable rows (DE44f, ``imported_history()``). Input on it runs
on that history (DE41 seeding); a history that cannot become a durable
context is refused with its reason.

While a run executes the editor stays open (DE44s): Enter steers and
Alt+Enter queues a follow-up through the product's busy admission (the
ordinary RPC's ``prompt`` with a streaming behaviour), the queued inputs are
the store's and are shown as the ordinary TUI shows its queue, and Alt+Up
withdraws them (Pi ``Submission.abort``) into the editor; Escape restores
them the same way before it aborts. An input the run's end refused
(``idle``) and a ``/`` or ``!`` line typed meanwhile are dispatched once the
run ends. The run's streamed partial (DE26, the Session's held
``pi.generation.partial``) is drawn live and replaced by the committed rows;
it is never painted as history.

Not yet (docs/specs/2026-12-09-durable-de42-followups.md): tree switching.
Disconnect (EOF, ``/quit``, Ctrl+C) stops the watch, closes the product
session, which releases the store, and restores the terminal.

``--read-only`` paints a store another process drives through the viewer
instead (``durable_tui_viewer``, DE43d2).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import sys
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeVar

if TYPE_CHECKING:
    from .durable_tui_transfer import Reloaded
    from .native.agent.events import AgentEvent
    from .native.durable.product_values import DurableProviderProfile
    from .native.session_tree import NativeSessionTree
    from .native.settings import SettingsManager
    from .native.tool_renderer_lookup import ToolRendererLookup
    from .ordinary_catalog import McpUiPorts
    from .ordinary_hooks import OrdinaryHooks
    from .ordinary_session_transition import Operation
    from .ordinary_start import OrdinaryStart

from pipy_harness.durable_host_agent import HostAgent
from pipy_harness.durable_product_api import (
    create_reporting_product_session,
    open_reporting_product_session,
)
from pipy_harness.durable_product_store import open_refusal
from pipy_harness.durable_sync_api import _LoopOwner
from pipy_harness.durable_tui_builtins import Builtins
from pipy_harness.durable_tui_input import watch_busy_input
from pipy_harness.durable_tui_models import (
    NO_MODEL,
    NO_MODEL_PROMPT,
    NOT_STARTED,
    Configuration,
    TerminalModels,
)
from pipy_harness.durable_tui_transfer import Transfer
from pipy_harness.durable_tui_tree import fork_choices, tree_lines
from pipy_harness.exit_signals import before_forced_end, watch_interrupts
from pipy_harness.native.automation.durable_args import DurableCLIError, DurableCommand
from pipy_harness.native.durable.completed_projection import ProjectionClosed
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.generation_transport import host_thread
from pipy_harness.native.durable.inspection_values import InspectionPage
from pipy_harness.native.durable.product_compaction import DurableCompaction
from pipy_harness.native.durable.product_values import DurableRunResult
from pipy_harness.native.durable.report_lines import report_sink
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.editor_state import QueuedInputKind
from pipy_harness.native.keybindings import KeybindingsManager
from pipy_harness.native.tui import TURN_ABORTED, TerminalUi
from pipy_harness.native.ui.components.custom_editor import (
    HOTKEY_EXTENSION_SHORTCUT_PREFIX,
    HOTKEY_TOGGLE_TOOLS,
)
from pipy_harness.native.ui.components.input_editor import EditingAction
from pipy_harness.native.ui.components.tool_loop_renderer import TuiToolLoopRenderer
from pipy_harness.native.ui.durable_transcript import (
    DurableTranscriptFeed,
    DurableTranscriptSink,
    FeedSink,
    attach_transcript,
)
from pipy_harness.ordinary_start import OrdinaryInput
from pipy_harness.sdk import DurableProductError, DurableProductSession

T = TypeVar("T")

LOOP_THREAD_NAME = "pipy-durable-tui-loop"
# How often a run's streamed partial and the store's queue are read (DE44s).
FOLLOW_SECONDS = 0.05
LATER_COMMAND = "{} runs when the current run ends."
QUIT_COMMANDS = frozenset({"/quit", "/exit"})
COMPACT_COMMAND = "/compact"
FORK_COMMAND, CLONE_COMMAND = "/fork", "/clone"
FORK_USAGE = "Usage: /fork [entry-id] or /clone"
ENTRY_ID_DIGITS = 16
FORKED = "Forked into conversation {child}."
FORK_REDRAW_FAILED = (
    "Error: forked into conversation {child}, but its transcript could not be "
    "drawn; reopen the store to continue."
)
ABORT_FAILED = "Error: the abort failed; the run was not aborted."
# Every editor hotkey sentinel starts with NUL (custom_editor.HOTKEY_*).
HOTKEY_MARKER = "\x00"
COMMANDS_UNAVAILABLE = (
    "Commands other than /compact, /tree, /fork and /clone, and shell lines, are not "
    "available in the durable TUI yet; /quit or Ctrl+D disconnects."
)
TRUST_COMMAND = "/trust"
# The ordinary route's own commands (DE44f, DE44a2, DE44u, DE44zk, DE44zm;
# shell lines run since DE44zl).
ORDINARY_COMMANDS_UNAVAILABLE = (
    "The commands other than /compact, /tree, /fork, /clone, /new, /name, "
    "/resume, /trust, /model, /login, /logout, /settings, /reload, /export, "
    "/share, /import, /copy, /session, /hotkeys, /changelog, /thinking and "
    "/scoped-models are not available in the durable TUI yet; /quit or "
    "Ctrl+D disconnects."
)
# The ordinary TUI's warning (Pi ``renderProjectTrustWarningIfNeeded``).
UNTRUSTED = (
    "This project is not trusted. Project .pipy resources and packages are "
    "ignored. Use /trust to save a trust decision, then restart pipy."
)
HOTKEY_UNAVAILABLE = (
    "Model and thinking changes are not available in the durable TUI; the "
    "store keeps the profile it was started with."
)
SHORTCUT_UNAVAILABLE = "Extension shortcuts are not available in the durable TUI yet."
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
    "This store holds a migrated native session whose imported history "
    "cannot become a durable model context ({reason}), so it accepts no "
    "input here."
)


Notice = Callable[[str], None]
Opened = tuple[DurableProductSession, HostAgent | None]


class Lines(Protocol):
    """Where a session's notices and errors go: the terminal transcript,
    or stderr in the line mode (DE44w)."""

    def add_notice(self, text: str) -> None: ...

    def add_error(self, text: str) -> None: ...


@dataclass(frozen=True, slots=True)
class TerminalBinding:
    """What one durable TUI lifetime binds (DE44f).

    ``open`` runs on the loop thread with the transcript's notice line and
    returns the product session and the host agent to close after it.
    ``store`` is the store path (``None`` on Memory), ``created`` whether
    this lifetime makes the session, ``resolve`` the input a typed prompt
    admits with its file references resolved (DE44t), ``resource`` the
    expansion of a typed skill, template or custom command (DE44m). Ordinary
    outer-session forks create a sibling store that binds ``tools`` (the
    ordinary binding's registrations, ``None``: the built-in tools, DE44i).
    """

    name: str
    created: bool
    workspace: Path
    open: Callable[[Notice], Awaitable[Opened]]
    store: Path | None = None
    resolve: Callable[[str], OrdinaryInput] | None = None
    outer_sessions: bool = False
    tools: dict[str, ToolRegistration] | None = None
    # A typed ``/`` line's resource (DE44m): ``None`` when the line names no
    # skill, prompt template or custom command, else the text to send
    # (``None``: nothing is sent) and the notice to show.
    resource: Callable[[str], tuple[str | None, str | None, bool] | None] | None = None
    # The start a transition's replacement stores (DE44m).
    start: OrdinaryStart | None = None
    # The settings under the project trust the ordinary startup resolved
    # (DE44u): an untrusted project with protected resources shows the
    # ordinary warning, and ``/trust`` saves a decision for the next start.
    settings: SettingsManager | None = None
    # The extension commands a typed line runs and the ``input`` hooks a
    # typed prompt meets (DE44v, ``ordinary_hooks.OrdinaryHooks``).
    hooks: OrdinaryHooks | None = None
    # What draws the extension and MCP tools' calls (DE44za,
    # ``OrdinaryCatalog.tool_renderers``); ``None``: pipy's own rows.
    renderers: ToolRendererLookup | None = None
    # ``/mcp`` (``OrdinaryCatalog.run_mcp``): the line mode runs it without
    # a UI (DE44za), the editor with the manager view (DE44zh); a form that
    # changes a server takes effect at the next idle admission.
    mcp: Callable[..., bool] | None = None
    # Whether ``mcp`` runs a text (``OrdinaryCatalog.runs_mcp``: the
    # built-in MCP is on; review round 4).
    mcp_runs: Callable[[str], bool] | None = None
    # ``/model``, ``/login``, ``/logout``, ``/settings`` and the model and
    # thinking hotkeys (DE44zk); ``models.profile`` ``None``: no model yet,
    # the store is opened by the first prompt once one is chosen.
    models: TerminalModels | None = None
    # ``/reload`` (DE44zn, ``durable_tui_transfer``): re-reads the settings,
    # resources and models and composes the start over the given profile
    # (the session's current one, ``None`` before a model).
    reload: Callable[[DurableProviderProfile | None], Reloaded] | None = None


def command_binding(command: DurableCommand) -> TerminalBinding:
    """``pipy durable tui --store``: the profile, tools and host agent the
    explicit command names."""
    assert command.workspace is not None
    workspace = command.workspace
    created = not command.store.exists()

    async def open_product(notice: Notice) -> Opened:
        # Imported lazily: the provider catalog is only built for a run.
        from pipy_harness import durable_cli

        profile = durable_cli.build_profile(command)
        tools: dict[str, ToolRegistration] | None = {} if command.no_tools else None
        # DE24e2c: the workspace's extension and MCP tools, closed after the
        # product session. Their diagnostics and notifications are notices:
        # stderr is the terminal this UI paints on.
        host = durable_cli.open_agent(command, notice)
        factory = (
            create_reporting_product_session
            if created
            else open_reporting_product_session
        )
        agent = host.agent
        # DE39f: one content-free notice per report.
        on_report = report_sink(notice, None if agent is None else agent.registry)
        try:
            product = await factory(
                on_report,
                command.store,
                workspace=workspace,
                profile=profile,
                tools=tools,
                restart_limit=command.restart_limit,
                agent=agent,
            )
        except BaseException:
            host.close()
            raise
        return product, host

    return TerminalBinding(
        command.store.name, created, workspace, open_product, store=command.store
    )


class _MoveRefused(Exception):
    """A session-file transition refused before changing the binding."""


class DurableTerminalSession:
    """One durable product session shown on one terminal UI."""

    # A typed prompt's check and whether forks are taken (DE44f); set from
    # the binding.
    _resolve: Callable[[str], OrdinaryInput] | None = None
    _outer_sessions = False
    # Why a session change is refused while a failed run's queue waits.
    _WAITING = (
        "A queued message is still waiting in this session. Press Alt+Up to "
        "take it back into the editor, or send a prompt to run it first."
    )
    # A transition's source failed to close (shown after the redraw).
    _close_failed = False
    # Notices a session change's hooks give, shown after the redraw; a
    # notice from another thread is held or shown under the lock.
    _held: list[str] | None = None
    _notice_lock = threading.Lock()
    # Whether a running round is drawn as it runs (the line mode prints a
    # call with its result, DE44w).
    _LIVE_ROUNDS = True
    # The bound product session, ``None`` before the open (or, DE44zk,
    # until a session without a model has one) and after the disconnect.
    _product: DurableProductSession | None = None
    # The ordinary route's model and settings commands (DE44zk).
    _configuration: Configuration | None = None
    # Its ``/export``, ``/share``, ``/import`` and ``/reload`` (DE44zn).
    _transfer: Transfer | None = None

    def __init__(
        self,
        binding: TerminalBinding,
        ui: TerminalUi,
        worker: _LoopOwner,
    ) -> None:
        self._ui = ui
        components = ui.components
        renderer = TuiToolLoopRenderer(
            transcript=components.transcript,
            chrome=components.chrome.record,
            render_inputs=components.screen.render_inputs,
            cwd=binding.workspace,
            tool_renderers=binding.renderers,
        )
        hooks = binding.hooks
        messages = None
        entries = None
        if hooks is not None:
            # DE44zf: the editor draws a custom message's committed record
            # with its renderer, not a notice when the message is sent.
            hooks.messages.notice = False
            messages = (
                hooks.runtime.message_renderers,
                components.screen.render_inputs,
            )
            # DE44zi: a ``ctx.append_entry`` record with its entry renderer.
            entries = hooks.runtime.entry_renderers

        def sink() -> DurableTranscriptSink:
            return DurableTranscriptSink(
                renderer, components.transcript, messages, entries
            )

        # A session change draws the replacement through a new one.
        self._new_sink = sink
        self._setup(binding, worker, components.transcript, sink())
        components.pending_messages.withdraw = self._take_back
        if self._configuration is not None:
            # The ordinary editor's saved folds and prompt recall (DE44zk).
            self._configuration.started(ui)
            keys = ui.keybindings_manager
            if keys is not None:
                # The keybindings the editor reads are the ones ``/hotkeys``
                # shows (DE44zm).
                self._builtins.adopt(keys)

    def _setup(
        self,
        binding: TerminalBinding,
        worker: _LoopOwner,
        transcript: Lines,
        sink: FeedSink,
    ) -> None:
        """The state every surface shares: the terminal's transcript or the
        line mode's streams (DE44w, ``durable_line``)."""
        self._binding = binding
        self._configuration = (
            None if binding.models is None else Configuration(self, binding.models)
        )
        # ``/export``, ``/share``, ``/import`` and ``/reload`` on an ordinary
        # start (DE44zn).
        self._transfer = None if binding.settings is None else Transfer(self)
        # ``/copy``, ``/session``, ``/hotkeys``, ``/changelog``, ``/thinking``
        # and ``/scoped-models`` beside it (DE44zm).
        self._builtins = Builtins(self)
        if binding.hooks is not None:
            binding.hooks.read_session = self._session_tree
        self._resolve = binding.resolve
        self._outer_sessions = binding.outer_sessions
        self._workspace = binding.workspace
        self._worker = worker
        self._transcript = transcript
        self._sink = sink
        self._product: DurableProductSession | None = None
        self._host: HostAgent | None = None
        self._feed: DurableTranscriptFeed | None = None
        self.read_only = False
        self._read_only_reason = VIEW_STOPPED
        self._live: tuple[int, ...] = ()
        # Typed lines that run once the current run ends (DE44s).
        self._later: list[tuple[str, bool, int | None, str | None]] = []
        # Whether the line ``take_later`` returned met the ``input`` hooks
        # when it was typed (DE44v): it is a prompt, sent without them,
        # where the route took it (DE44zi) and the line as typed, for the
        # prompt recall (DE44zk).
        self._later_hooked = False
        self._later_mark: int | None = None
        self._later_typed: str | None = None
        self._withdrawn: list[tuple[QueuedInputKind, str]] = []
        # Busy admission and Escape's abort, one at a time (DE44s).
        self._admission = asyncio.Lock()
        self._aborting = False
        # Bumped by each queue change made here: a queue read before one is
        # not shown (DE44s).
        self._queue_changes = 0

    # -- loop-thread bodies ---------------------------------------------------

    async def _connect(self) -> None:
        if not self._unopened():
            await self._open()
        hooks = self._binding.hooks
        if hooks is not None:
            # DE44z: the lifetime opened, before the first prompt.
            await host_thread(hooks.events.start)

    async def _open(self) -> None:
        self._product, self._host = await self._binding.open(self.notice)
        await self._attach()
        if self._configuration is not None:
            # The editor shows the model and level the store keeps (DE44zk).
            await self._configuration.opened()

    def _unopened(self) -> bool:
        """A session without a model yet (DE44zk): its store is created by
        the first prompt, once ``/model`` chose one."""
        models = self._binding.models
        return self._product is None and models is not None and models.profile is None

    def _editor(self) -> TerminalUi | None:
        """The editor the ordinary commands draw on (``None`` in line mode)."""
        return self._ui

    def _ready(self) -> bool:
        """Open a session whose store waited for a model (DE44zk); whether
        the session can run a prompt now (else it says why)."""
        if self._product is not None:
            return True
        models = self._binding.models
        if models is None or models.profile is None:
            self._transcript.add_notice(NO_MODEL_PROMPT)
            return False
        from pipy_harness.ordinary_start import DurableOrdinaryUnsupported

        try:
            self._worker.schedule(self._open).result()
        except DurableProductError as error:
            self._refused(error, startup=False)
            return False
        except (DurableOrdinaryUnsupported, DurableCLIError) as refused:
            self._transcript.add_error(f"Error: {refused}")
            return False
        self._binding = replace(self._binding, start=models.start)
        return True

    def _not_started(self) -> bool:
        """Before the store exists a command that reads or changes it has
        nothing to act on (DE44zk); whether that was so (and said)."""
        if self._product is not None:
            return False
        self.notice(NOT_STARTED)
        return True

    def _session_tree(self) -> NativeSessionTree:
        """The committed session for a command's ``ctx.session_manager`` and
        ``ctx.conversation``."""
        if self._product is not None and self._feed is None:
            raise RuntimeError(VIEW_STOPPED)
        return Transfer(self)._tree()

    def _observe(self) -> Callable[[AgentEvent], None] | None:
        """The extensions' lifecycle observers of each drawn event (DE44z)."""
        hooks = self._binding.hooks
        if hooks is None or not hooks.events.observes():
            return None
        return hooks.events.observe

    async def _attach(self) -> None:
        """Paint the bound conversation: a migrated session's imported
        branch once (DE41, as restored history), then the committed rows
        through a new watch."""
        product = self._product
        assert product is not None
        history = await product.imported_history()
        if history:
            self._sink.imported(history)
        watch = await product.observe_completed()
        self._feed = attach_transcript(
            watch,
            self._sink,
            self._transcript,
            live=self._LIVE_ROUNDS,
            observe=self._observe(),
        )
        await self._show_queued()

    async def _show_queued(self) -> None:
        """Show the store's queued inputs as the ordinary queue (DE44s)."""
        product = self._product
        assert product is not None
        changes = self._queue_changes
        queued = await product.queued()
        if changes != self._queue_changes:
            return
        self._ui.components.pending_messages.show(
            tuple(
                ("steering" if mode == "steer" else "follow_up", text)
                for _, mode, text in queued
            )
        )

    async def _follow(self) -> None:
        """While work executes: draw the run's streamed partial (read with
        the count of committed facts painted before it) and the queue."""
        product, sink = self._product, self._sink
        assert product is not None
        try:
            while True:
                painted = sink.painted
                sink.streamed(await product.streamed(), painted)
                await self._show_queued()
                await asyncio.sleep(FOLLOW_SECONDS)
        except DurableProductError:
            return  # a closing session; its rows are committed facts

    async def _executing(self, work: Callable[[], Awaitable[T]]) -> T:
        """``work`` with the working row, the streamed partial and the queue
        followed; afterwards the streamed text is gone and the queue read."""
        self._sink.set_live(True)
        follower = asyncio.create_task(self._follow())
        try:
            return await work()
        finally:
            follower.cancel()
            await asyncio.gather(follower, return_exceptions=True)
            self._sink.set_live(False)
            try:
                await self._show_queued()
            except DurableProductError:
                pass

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
        try:
            result = await self._executing(product.resume)
        except DurableProductError:
            # A watch that ended meanwhile is the failure to report: input
            # must stop even when the run itself was refused.
            await _settle_view(feed)
            raise
        # The run's final committed view is painted through the watch before
        # the next prompt; a watch that ended (a paint failure) is reported.
        await _settle_view(feed)
        return result

    async def _turn(self, admitted: OrdinaryInput) -> DurableRunResult:
        product, feed = self._product, self._feed
        assert product is not None and feed is not None
        # Never admit a prompt the view could no longer show.
        await _settle_view(feed)
        # The TUI drives its own runs: a prompt beside a run that is still
        # active (held) refuses ``busy`` instead of queueing unseen (DE43c3).
        await product.submit(
            admitted.content,
            when_busy="reject",
            provider_text=admitted.provider_text,
            held_mark=admitted.mark,
        )
        await product.admit_held_inputs()
        result = await self._resume()
        return await self._queued_runs(result)

    async def _queued_runs(self, result: DurableRunResult | None) -> DurableRunResult:
        """Run the inputs the extensions queued (DE44zg) while any waits,
        once the conversation is idle again; ``result`` is the last run's
        (``None``: no run yet, then one must start)."""
        product = self._product
        assert product is not None
        while result is None or result.status == "terminal":
            if not await product.admit_held_inputs():
                break
            result = await self._resume()
        assert result is not None
        return result

    async def _resumed(self) -> DurableRunResult:
        """The startup resume of an unfinished run, then the runs of what
        its event hooks (``agent_end``) queued (DE44zi)."""
        return await self._queued_runs(await self._resume())

    def _run_held(self) -> None:
        """Run what an extension command or a handling ``input`` hook
        queued. Before the store exists (DE44zk) it waits for the first
        prompt's run, and no busy input is taken meanwhile."""
        if self._product is not None:
            self._run(self._held_turn)

    async def _held_turn(self) -> DurableRunResult | None:
        """The runs of what an extension command queued (DE44zg), ``None``
        when it queued none."""
        product, feed = self._product, self._feed
        assert product is not None and feed is not None
        await _settle_view(feed)
        if not await product.admit_held_inputs():
            return None
        return await self._queued_runs(await self._resume())

    async def _compact(self, instructions: str | None) -> DurableCompaction:
        product, feed = self._product, self._feed
        assert product is not None and feed is not None
        await _settle_view(feed)
        # A summary that drains kept items starts their run (DE29c).
        result = await self._executing(lambda: product.compact(instructions))
        await _settle_view(feed)
        return result

    async def _fork(self, entry_id: int | None) -> str | int:
        product = self._product
        assert product is not None and self._feed is not None
        if self._outer_sessions:
            return await self._move("clone" if entry_id is None else "fork", entry_id)
        await _settle_view(self._feed)
        if entry_id is None:
            return await product.clone()
        return await product.fork(entry_id)

    async def _move(
        self, operation: Operation, entry: int | None = None, path: Path | None = None
    ) -> str:
        from .ordinary_session_transition import prepare_transition, release_source

        source = self._product
        assert source is not None and self._feed is not None
        await _settle_view(self._feed)
        agent = source._config.agent
        new, result = await prepare_transition(
            source,
            operation,
            tools=self._binding.tools,
            entry_id=None if entry is None else str(entry),
            path=path,
            # As the open's: with the registry a report's names come from.
            on_report=report_sink(
                self.notice, None if agent is None else agent.registry
            ),
            start=self._binding.start,
            events=None if self._binding.hooks is None else self._binding.hooks.events,
            models=(
                None
                if self._configuration is None
                else self._configuration.session_model
            ),
        )
        if result.refusal:
            reason = {
                "missing_leaf": "Nothing to fork yet.",
                "unknown_entry": f"No visible entry {entry} to fork at.",
                "ephemeral_source": "A temporary session cannot switch or create session files.",
                "extension_refusal": "An extension refused the session change.",
            }.get(result.refusal, "Session change refused.")
            raise _MoveRefused(reason)
        if new is not source:
            self._product = new
            self._binding = replace(self._binding, store=result.active.session_path)
            # The terminal is on the replacement and draws it; a failed
            # release of the source is one notice after the redraw.
            self._close_failed = not await release_source(source)
            if self._configuration is not None:
                # The selectors and the dialog show the replacement's model
                # and level, as the ordinary resume restores them (DE44zk).
                # Display only: a failed read keeps the previous one (a
                # switch and the level cycle read the store's own).
                with contextlib.suppress(DurableProductError):
                    await self._configuration.opened()
        return result.active.session_id

    def session_command(self, command: str, argument: str) -> None:
        from .ordinary_session_transition import name_product

        if self._not_started():
            return
        if command != "/name":
            path = self._workspace / Path(argument).expanduser()
            self._change_view(
                lambda: self._move("new" if command == "/new" else "switch", path=path),
                forked=False,
            )
            return
        product = self._product
        assert product is not None
        if self._view_refused():
            self.notice(self._read_only_reason)
            return
        try:
            self._worker.schedule(lambda: name_product(product, argument)).result()
            self.notice("Session renamed.")
        except DurableProductError as failed:
            self._refused(failed, startup=False)

    async def _show_fork(self) -> None:
        """Draw the rebound conversation: Pi clears its chat after a fork
        and renders the new session's branch."""
        product, feed = self._product, self._feed
        assert product is not None
        self._feed = None
        if feed is not None:
            feed.stop()
        transcript = self._ui.components.transcript
        transcript.replace_conversation(())
        self._sink = self._new_sink()
        await self._attach()

    async def _abort(self, run: bool) -> None:
        """Pi's Escape: during a run the queued inputs back to the editor,
        then abort (during a compaction only the abort). A busy line
        admitted meanwhile would be withdrawn by the abort unseen: one in
        flight ends first, a later one runs after the run (``_queue``)."""
        product = self._product
        assert product is not None
        self._aborting = True
        try:
            async with self._admission:
                pass
            if run:
                await self._withdraw_queued()
            await product.abort()
        finally:
            self._aborting = False

    async def _withdraw_queued(self) -> None:
        """Withdraw every queued input (Pi ``clearQueue``). Each one still
        queued joins ``_withdrawn`` as its withdrawal commits, so a later
        failure loses none; a placed one is in the transcript already."""
        product = self._product
        assert product is not None
        self._queue_changes += 1
        for sid, mode, text in await product.queued():
            if await product.withdraw(sid) == "aborted":
                self._withdrawn.append(
                    ("steering" if mode == "steer" else "follow_up", text)
                )
        await self._show_queued()

    async def _queue(self, admitted: OrdinaryInput, mode: str) -> str:
        """Admit ``admitted`` on the active run: ``queued``; ``later`` when the
        run already ended (``idle``) or is being aborted, so the text runs
        as the next prompt; ``refused`` when the view refuses the history."""
        product, feed = self._product, self._feed
        assert product is not None and feed is not None
        async with self._admission:
            if self._aborting:
                return "later"
            # As a prompt: only while the view paints what the run commits.
            await _settle_view(feed)
            if feed.unsupported:
                return "refused"
            self._queue_changes += 1
            try:
                await product.submit(
                    admitted.content,
                    when_idle="reject",
                    when_busy=mode,
                    provider_text=admitted.provider_text,
                )
            except DurableProductError as error:
                if error.code != "idle":
                    raise
                return "later"
        await self._show_queued()
        return "queued"

    async def _disconnect(self) -> None:
        feed, product, host = self._feed, self._product, self._host
        self._feed = self._product = self._host = None
        try:
            if feed is not None:
                feed.stop()
            if product is not None:
                await product.close()
        finally:
            if host is not None:
                host.close()

    # -- main-thread driver ---------------------------------------------------

    def connect(self) -> None:
        created = self._binding.created
        self._transcript.add_notice(
            f"Durable session {self._binding.name} "
            f"({'new store' if created else 'reopened'})."
        )
        self._worker.schedule(self._connect).result()
        if self._unopened():
            self._transcript.add_notice(NO_MODEL)
        if self._untrusted():
            # After the session's rows, as the ordinary TUI shows it.
            self._transcript.add_notice(UNTRUSTED)
        # Resume only what the store left unfinished: an ended run needs no
        # dispatch, and the editor is ready at once.
        if self._view_refused():
            return
        live = None if created else self._worker.schedule(self._live_work).result()
        if live is not None:
            self._live = live
            self._transcript.add_notice("Resuming the unfinished run.")
            self._run(self._resumed, startup=True)

    def take_later(self) -> str | None:
        """The next line typed during a run that runs after it (DE44s)."""
        if not self._later:
            self._later_hooked, self._later_mark, self._later_typed = False, None, None
            return None
        text, self._later_hooked, self._later_mark, self._later_typed = self._later.pop(
            0
        )
        return text

    def busy_input(self, action: EditingAction, text: str) -> None:
        """A key the editor handed on while a run executes (DE44s)."""
        if action is EditingAction.RESTORE_PENDING:
            self._take_back()
            return
        if self._view_refused():
            self._transcript.add_notice(self._read_only_reason)
            return
        if action is EditingAction.LOCAL_COMMAND:
            from pipy_harness.ordinary_catalog import busy_mcp

            if self._changes_mcp(text):
                # Review round 3: a change to the servers waits for no run
                # (DE44zh); it is not deferred either.
                self._transcript.add_notice(busy_mcp(text))
                return
            # Commands act on the session between runs, as the ordinary
            # TUI runs them after interrupting its turn; never sent.
            self._later.append((text, False, None, None))
            self.notice(LATER_COMMAND.format(text.split(maxsplit=1)[0]))
            return
        typed = text
        hooked, queued_text, mark = self._queued_input(text)
        if queued_text is None:
            return
        text = queued_text
        # A steer's or follow-up's references resolve as a prompt's (DE44t),
        # from the text the ``input`` hooks left (DE44v).
        admitted = OrdinaryInput(text) if self._resolve is None else self._resolve(text)
        mode = "steer" if action is EditingAction.STEER else "followUp"
        try:
            queued = self._worker.schedule(lambda: self._queue(admitted, mode)).result()
        except DurableProductError as error:
            self._refused(error, startup=False)
            return
        except ProjectionClosed as closed:
            self._stopped_view(closed)
            return
        if queued == "later":
            # It runs as the next prompt, from where it was taken (DE44zi).
            self._later.append((text, hooked, mark, typed))
        elif queued == "refused":
            self._view_refused()
            self._transcript.add_notice(self._read_only_reason)

    def _changes_mcp(self, text: str) -> bool:
        """Whether the idle dispatch would run ``text`` as the built-in
        ``/mcp`` in a form that changes a server: no skill, template or
        custom command of the name comes first, and the built-in MCP is on
        (review round 4)."""
        from pipy_harness.ordinary_catalog import changes_mcp

        runs = self._binding.mcp_runs
        if runs is None or not changes_mcp(text) or not runs(text.strip()):
            return False
        resolve = self._binding.resource
        return resolve is None or resolve(text) is None

    def _queued_input(self, text: str) -> tuple[bool, str | None, int | None]:
        """DE44v: text typed during a run meets the ``input`` hooks as a
        typed prompt does (Pi ``prompt`` runs them before it queues):
        whether they ran, their text (``None``: blank, or one handled it)
        and where the route took it before them (DE44zi, for the prompt it
        becomes when the run already ended)."""
        if not text.strip():
            return False, None, None
        hooks = self._binding.hooks
        if hooks is None:
            return False, text, None
        mark = hooks.intake()
        if not hooks.has_input_hooks():
            return False, text, mark
        return True, hooks.input(text), mark

    def _take_back(self) -> None:
        """Alt+Up: the inputs still queued, from the store to the editor;
        also at the idle prompt, where a failed run left them waiting."""
        if self._product is not None:
            self._restore(self._worker.schedule(self._withdraw_queued))

    def _waiting(self) -> bool:
        """Whether inputs a failed run left queued refuse a session change."""
        product = self._product
        if product is None:
            return False
        try:
            return bool(self._worker.schedule(product.queued).result())
        except DurableProductError:
            return False

    def _restore(self, withdrawing: concurrent.futures.Future[None]) -> None:
        """Put the withdrawn queued inputs into the editor, steering first
        and ahead of the draft (the ordinary queue's restore), also when a
        later withdrawal failed; then show the failure."""
        concurrent.futures.wait((withdrawing,))
        self._restore_withdrawn()
        try:
            withdrawing.result()
        except DurableProductError as error:
            self._refused(error, startup=False)

    def _restore_withdrawn(self) -> None:
        withdrawn, self._withdrawn = self._withdrawn, []
        if withdrawn:
            self._ui.components.pending_messages.restore_pending_to_editor(
                tuple(withdrawn)
            )

    def _wait(self, future: concurrent.futures.Future[T], *, busy: bool = False) -> T:
        """Wait for ``future`` while watching the terminal: Escape aborts
        the executing work through the product (Pi aborts a streaming run
        on Escape), one abort at a time; Ctrl+C raises (disconnect). With
        ``busy`` (a run) the editor takes busy input (DE44s)."""
        wake = threading.Event()
        future.add_done_callback(lambda _: wake.set())
        escape = threading.Event()
        aborting: concurrent.futures.Future[None] | None = None
        while True:
            # Cleared before the checks: a completion after them wakes the
            # watcher again.
            wake.clear()
            if aborting is not None and aborting.done():
                # Escape stays armed until the work ends: an abort that found
                # no live work yet (the prompt still being admitted) marked
                # nothing, and the run it then starts can be aborted again.
                self._abort_ended(aborting)
                aborting = None
            if future.done():
                break
            outcome = (
                watch_busy_input(self._ui, wake, escape, self.busy_input)
                if busy
                else self._ui.wait_for_active_turn_interrupt(wake, escape)
            )
            escape.clear()
            if outcome != TURN_ABORTED or future.done():
                continue
            if aborting is not None and aborting.done():
                # The previous abort returned while this Escape was read.
                self._abort_ended(aborting)
                aborting = None
            if aborting is None:
                aborting = self._worker.schedule(lambda: self._abort(busy))
                aborting.add_done_callback(lambda _: wake.set())
        if aborting is not None:
            # The product's abort returns once the work it marked ended.
            concurrent.futures.wait((aborting,))
            self._abort_ended(aborting)
        return future.result()

    def _abort_ended(self, aborting: concurrent.futures.Future[None]) -> None:
        """Show a refused abort; an abort that reached the run shows nothing
        of its own (the run's committed end is painted). Withdrawn queued
        inputs go back to the editor, also when the abort failed."""
        self._restore_withdrawn()
        if aborting.cancelled():
            return
        error = aborting.exception()
        if isinstance(error, DurableProductError):
            self._refused(error, startup=False)
        elif error is not None:
            # Private backend payloads stay private.
            self._transcript.add_error(ABORT_FAILED)

    def _run(
        self,
        body: Callable[[], Awaitable[DurableRunResult | None]],
        *,
        startup: bool = False,
    ) -> None:
        try:
            result = self._wait(self._worker.schedule(body), busy=True)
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
        if result is not None and result.status == "held":
            self._transcript.add_notice(
                f"Run {result.task_id} is held for an operator decision; see "
                "`pipy durable inspect`, `pipy durable adjudicate-interrupted` "
                "and `pipy durable verify-blocked`."
            )

    def _refused(self, error: DurableProductError, *, startup: bool) -> None:
        if error.code == "no_input" and startup:
            return
        if error.code == "selection_required" and startup:
            # A retry authorized headless (DE19c) runs only under its explicit
            # selection; any prompt would be refused behind it.
            self.read_only = True
            self._read_only_reason = RETRY_WAITING.format(
                store=self._binding.store,
                workspace=self._workspace,
                task=" or ".join(str(task) for task in self._live) or "<task>",
            )
            self._transcript.add_notice(self._read_only_reason)
            return
        if error.code == "imported_history":
            self.read_only = True
            self._read_only_reason = MIGRATED_READ_ONLY.format(
                reason=error.reason or "unknown reason"
            )
            self._transcript.add_notice(self._read_only_reason)
            return
        self._transcript.add_error(
            f"Error: durable session refused ({open_refusal(error)})"
        )

    def _view_refused(self) -> bool:
        """A store whose committed history the view refuses takes no input:
        rows it commits could not be shown."""
        feed = self._feed
        if feed is not None and feed.unsupported and not self.read_only:
            self.read_only = True
            self._read_only_reason = VIEW_REFUSED
        return self.read_only

    def _extension_command(self, text: str) -> bool:
        """DE44v: the ordinary TUI runs an extension command after its
        built-ins and its skills, templates and custom commands; nothing is
        sent. Whether ``text`` named one."""
        hooks = self._binding.hooks
        if hooks is None or hooks.command(text.strip()) is None:
            return False
        failed = hooks.run_command(text.strip()).notice()
        if failed is not None:
            self._transcript.add_notice(failed)
        if not self._view_refused():
            # What the command queued runs as the ordinary loop runs it.
            self._run_held()
        return True

    def _own_line(self, text: str) -> bool:
        """``/trust`` on an ordinary start (DE44u), ``/model``, ``/login``,
        ``/logout`` and ``/settings`` (DE44zk), ``/export``, ``/share``,
        ``/import`` and ``/reload`` (DE44zn), ``/copy``, ``/session``,
        ``/hotkeys``, ``/changelog``, ``/thinking`` and ``/scoped-models``
        (DE44zm), a ``!`` or ``!!`` line on an ordinary start (DE44zl);
        whether ``text`` was one."""
        if text.startswith("!") and self._binding.settings is not None:
            from pipy_harness.durable_tui_shell import run_shell_line

            run_shell_line(self, text)
            return True
        if text == TRUST_COMMAND and self._binding.settings is not None:
            self._trust()
            return True
        configuration = self._configuration
        if configuration is not None and (
            configuration.line(text) or self._builtins.line(text)
        ):
            return True
        transfer = getattr(self, "_transfer", None)
        return transfer is not None and transfer.line(text)

    def _command(self, text: str) -> bool:
        """After the resources (a template or custom command of the name
        comes first, as in the ordinary dispatch): ``/mcp`` in line mode
        (DE44za), then an extension command (DE44v)."""
        return self._mcp(text.strip()) or self._extension_command(text)

    def _mcp(self, text: str) -> bool:
        """``/mcp`` as the ordinary session runs it on this terminal
        (DE44za, DE44zh): its notices as local notices, with the UI
        :meth:`_mcp_ui` gives; whether it ran."""
        from pipy_harness.native.session_tree_commands import sanitize_label_text

        run = self._binding.mcp
        if run is None:
            return False

        def notify(_kind: str, message: str) -> None:
            self._transcript.add_notice(
                "\n".join(sanitize_label_text(line) for line in message.splitlines())
            )

        return run(text, notify, ui=self._mcp_ui())

    def _mcp_ui(self) -> McpUiPorts | None:
        """The ordinary editor's ``/mcp`` UI (``repl/wiring._mcp_command``):
        the manager view (copying as ``/copy`` copies), the terminal's
        selector and the browser of a sign-in."""
        from pipy_harness.native.clipboard import copy_to_clipboard
        from pipy_harness.native.mcp.sign_in import open_browser
        from pipy_harness.native.repl.mcp_command import terminal_manager_view
        from pipy_harness.ordinary_catalog import McpUiPorts

        return McpUiPorts(
            select=self._ui.components.modals.run_extension_select,
            show_manager=terminal_manager_view(self._ui, copy_to_clipboard),
            open_url=open_browser,
        )

    def _intake(self, mark: int | None) -> int | None:
        """Where the route takes a typed line (DE44zi,
        ``NextTurnMessages.intake``: ``mark`` if it carries one of this
        session; ``None`` without extensions)."""
        hooks = self._binding.hooks
        return None if hooks is None else hooks.intake(mark)

    def command_line(self, text: str, mark: int | None = None) -> None:
        """A typed ``/`` or ``!`` line the terminal's own commands did not
        take: a skill, template or custom command runs as the ordinary TUI
        runs it after its built-ins (DE44m: the expansion is the prompt);
        other commands and shell lines mean something else in the ordinary
        TUI and are never sent to the model. ``/trust`` is the ordinary
        one on an ordinary start (DE44u). On an ordinary start a ``!`` or
        ``!!`` line runs (DE44zl)."""
        if self._own_line(text.strip()):
            return
        resolve = self._binding.resource
        found = (
            None
            if resolve is None or not text.lstrip().startswith("/")
            else resolve(text)
        )
        # A skill, template or custom command first, then an extension
        # command (the ordinary ``dispatch_command`` order).
        if found is None and self._command(text):
            return
        hooks = self._binding.hooks
        mark = self._intake(mark)
        if found is not None and hooks is not None and hooks.has_input_hooks():
            # A resource line meets the ``input`` hooks first; a line they
            # changed is resolved again (``_dispatch_resource_command``).
            hooked = hooks.input(text)
            if hooked is None:
                # What the handling hook queued runs (DE44zg).
                self._run_held()
                return
            if hooked != text:
                found = None if resolve is None else resolve(hooked.strip())
                if found is None:
                    self.prompt(hooked, hooked=True, mark=mark, typed=text)
                    return
        if found is None:
            self._transcript.add_notice(
                COMMANDS_UNAVAILABLE
                if self._binding.settings is None
                else ORDINARY_COMMANDS_UNAVAILABLE
            )
            return
        send, notice, expanded = found
        if notice:
            self._transcript.add_notice(notice)
        if send is not None:
            # A passed-through line is an ordinary turn (its file references
            # are checked); an expansion is sent as it is.
            self.prompt(send, expanded=expanded, hooked=True, mark=mark, typed=text)

    def prompt(
        self,
        text: str,
        *,
        expanded: bool = False,
        hooked: bool = False,
        mark: int | None = None,
        typed: str | None = None,
    ) -> None:
        """Send a typed prompt; ``mark``: where the route took it before
        its ``input`` hooks ran (``NextTurnMessages.intake``, DE44zi), else
        now; ``typed``: the line before hooks that already ran, for the
        prompt recall (DE44zk)."""
        # The ordinary recall keeps the typed line, not what the hooks made
        # of it, and no expansion (``prompt_for_recall``).
        recall = None if expanded else (typed if hooked else text)
        self._view_refused()
        if self.read_only:
            self._transcript.add_notice(self._read_only_reason)
            return
        hooks = self._binding.hooks
        mark = self._intake(mark)
        if hooks is not None and not hooked:
            # DE44v: a typed prompt meets the ``input`` hooks before it is
            # sent; one that handles it sends nothing.
            handled = hooks.input(text)
            if handled is None:
                # What the handling hook queued runs (DE44zg).
                self._run_held()
                return
            text = handled
        if self._product is None and not self._ready():
            return
        if self._configuration is not None and recall is not None:
            # The ordinary prompt recall (``record_prompt_recall``, DE44zk).
            self._configuration.history.record(recall)
        # A resource's expansion is sent as it is (the ordinary resource
        # turn reads no file reference in it); a typed prompt's references
        # resolve as the ordinary TUI resolves them (DE44t).
        admitted = replace(
            (
                OrdinaryInput(text)
                if self._resolve is None or expanded
                else self._resolve(text)
            ),
            mark=mark,
        )
        self._run(lambda: self._turn(admitted))

    def compact(self, instructions: str | None) -> None:
        if self._not_started():
            return
        self._view_refused()
        if self.read_only:
            self._transcript.add_notice(self._read_only_reason)
            return
        try:
            result = self._wait(
                self._worker.schedule(lambda: self._compact(instructions))
            )
        except DurableProductError as error:
            self._refused(error, startup=False)
            return
        except ProjectionClosed as closed:
            self._stopped_view(closed)
            return
        text, failed = compaction_notice(result)
        if failed:
            self._transcript.add_error(text)
        else:
            self._transcript.add_notice(text)

    def tree(self) -> None:
        if self._not_started():
            return
        product = self._product
        assert product is not None
        try:
            lines = self._worker.schedule(lambda: tree_lines(product)).result()
        except DurableProductError as error:
            self._refused(error, startup=False)
            return
        for line in lines:
            self.notice(line)

    def _fork_refused(self) -> bool:
        """Say before a prompt is chosen, not after, that none can be."""
        if self._view_refused():
            self.notice(self._read_only_reason)
            return True
        if self._waiting():
            self.notice(self._WAITING)
            return True
        return False

    def select_fork(self) -> None:
        if self._not_started():
            return
        if self._view_refused():
            self.notice(self._read_only_reason)
            return
        feed = self._feed
        assert feed is not None
        try:
            snapshot = self._worker.schedule(lambda: _settle_view(feed)).result()
        except ProjectionClosed as closed:
            self._stopped_view(closed)
            return
        if self._fork_refused():
            return
        points = fork_choices(snapshot)
        if self._outer_sessions:
            from .ordinary_session_transition import fork_points

            product = self._product
            assert product is not None
            try:
                points = self._worker.schedule(lambda: fork_points(product)).result()[
                    ::-1
                ]
            except DurableProductError as failed:
                self._refused(failed, startup=False)
                return
        choices = {p.label: p for p in points}
        if not choices:
            self.notice("No committed prompts to fork.")
            return
        label = self._ui.components.modals.run_extension_select(
            "Fork before prompt", tuple(choices)
        )
        if label is None:
            return
        choice = choices[label]
        if choice.before is None:
            self.notice("No entry before this prompt to fork at.")
            return
        self.fork(choice.before, editor_text=choice.text)

    def _stopped_view(self, closed: ProjectionClosed) -> None:
        self.read_only = True
        self._transcript.add_error(
            f"Error: the transcript view stopped ({closed.reason}); reopen "
            "the store and check its committed state."
        )

    def fork(self, entry_id: int | None, *, editor_text: str | None = None) -> None:
        """``/fork [entry-id]`` and ``/clone``: fork, then draw the fork."""
        if self._not_started():
            return
        self._change_view(
            lambda: self._fork(entry_id),
            forked=True,
            entry_id=entry_id,
            editor_text=editor_text,
        )

    def _closed_notice(self) -> None:
        if self._close_failed:
            self._close_failed = False
            self._transcript.add_notice("The previous session did not close cleanly.")

    def _change_view(
        self,
        move: Callable[[], Awaitable[str | int]],
        *,
        forked: bool,
        entry_id: int | None = None,
        editor_text: str | None = None,
    ) -> None:
        if self._view_refused():
            self.notice(self._read_only_reason)
            return
        with self._notice_lock:
            self._held = []
        try:
            self._show_change(move, forked, entry_id, editor_text)
        finally:
            self._show_held()

    def _show_held(self) -> None:
        with self._notice_lock:
            held, self._held = self._held, None
        for text in held or ():
            self._transcript.add_notice(text)

    def _show_change(
        self,
        move: Callable[[], Awaitable[str | int]],
        forked: bool,
        entry_id: int | None,
        editor_text: str | None,
    ) -> None:
        try:
            child = self._worker.schedule(move).result()
        except _MoveRefused as refused:
            self.notice(str(refused))
            return
        except DurableProductError as error:
            line = fork_refusal(error, entry_id) if forked else None
            if error.code == "busy" and self._waiting():
                line = self._WAITING
            if line is None:
                self._refused(error, startup=False)
            else:
                self._transcript.add_notice(line)
            return
        except ProjectionClosed as closed:
            self._stopped_view(closed)
            return
        try:
            self._worker.schedule(self._show_fork).result()
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            self.read_only = True
            self._read_only_reason = VIEW_STOPPED
            error_line = (
                "Error: session {child} opened but its transcript could not be drawn. "
                "Reopen the store to continue."
                if self._outer_sessions
                else FORK_REDRAW_FAILED
            )
            self._transcript.add_error(error_line.format(child=child))
            self._closed_notice()
            return
        success = "Opened session {child}."
        if forked:
            success = "Forked into session {child}." if self._outer_sessions else FORKED
        self._transcript.add_notice(success.format(child=child))
        self._closed_notice()
        if not self._view_refused() and editor_text is not None:
            self._ui.components.input_editor.set_input_text(editor_text)

    def hotkey(self, marker: str) -> None:
        """Ctrl+O expands tool output as in the ordinary TUI; on the
        ordinary route the model and thinking hotkeys act as there (DE44zk);
        else they change settings the durable run does not take."""
        configuration = self._configuration
        if configuration is not None and configuration.hotkey(marker.strip()):
            return
        if marker.strip() == HOTKEY_TOGGLE_TOOLS:
            transcript = self._ui.components.transcript
            transcript.set_tools_expanded(not transcript.tools_expanded)
        elif marker.strip().startswith(HOTKEY_EXTENSION_SHORTCUT_PREFIX):
            self._transcript.add_notice(SHORTCUT_UNAVAILABLE)
        else:
            self._transcript.add_notice(HOTKEY_UNAVAILABLE)

    def notice(self, text: str) -> None:
        with self._notice_lock:
            held = self._held
            if held is not None:
                held.append(text)
                return
        self._transcript.add_notice(text)

    def _untrusted(self) -> bool:
        from pipy_harness.native.project_trust import (
            has_trust_requiring_project_resources,
        )

        settings = self._binding.settings
        return (
            settings is not None
            and not settings.project_trusted
            and has_trust_requiring_project_resources(self._binding.workspace)
        )

    def _trust(self) -> None:
        """The ordinary ``/trust``: the trust selector on this terminal,
        saved for the next start (this lifetime keeps its trust)."""
        from pipy_harness.native.repl.selector_actions import handle_trust_command

        assert self._binding.settings is not None
        handle_trust_command(
            terminal_ui=self._ui,
            error_stream=sys.stderr,
            cwd=self._binding.workspace,
            settings=self._binding.settings,
        )

    def disconnect(self) -> None:
        self._worker.schedule(self._disconnect).result()


def _prompts(ui: TerminalUi, session: DurableTerminalSession) -> None:
    """Read and run prompts until EOF or a quit command."""

    while True:
        text = session.take_later()
        # A line typed during a run keeps where the route took it (DE44zi).
        mark = None if text is None else session._later_mark
        if text is not None and session._later_hooked:
            # Typed during a run as a prompt and changed by the ``input``
            # hooks (DE44v): still a prompt, never read as a command.
            session.prompt(text, hooked=True, mark=mark, typed=session._later_typed)
            continue
        if text is None:
            line = ui.read_line("")
            if not line:
                return
            text = line.rstrip("\n")
        if text.strip() in QUIT_COMMANDS:
            return
        _dispatch(session, text, mark)


def _dispatch(
    session: DurableTerminalSession, text: str, mark: int | None = None
) -> None:
    instructions = compact_instructions(text)
    fork = fork_request(text)
    if HOTKEY_MARKER in text:
        # An application hotkey (Ctrl+P, Ctrl+O, ...) reaches the editor
        # result as an internal marker: never a prompt.
        session.hotkey(text)
    elif instructions is not None:
        session.compact(instructions or None)
    elif text.strip() == "/tree":
        session.tree()
    elif fork == "select":
        session.select_fork()
    elif fork == "usage":
        session.notice(FORK_USAGE)
    elif fork is not None:
        session.fork(fork if isinstance(fork, int) else None)
    elif (
        text.strip() == "/new" or text.strip().startswith(("/name ", "/resume "))
    ) and session._outer_sessions:
        command, _, argument = text.strip().partition(" ")
        session.session_command(command, argument.strip())
    elif text.lstrip().startswith(("/", "!")):
        session.command_line(text, mark)
    elif text.strip():
        session.prompt(text, mark=mark)


def compact_instructions(text: str) -> str | None:
    """The instructions of a ``/compact`` line (``""`` for none), else None."""
    stripped = text.strip()
    if stripped == COMPACT_COMMAND:
        return ""
    if stripped.startswith(COMPACT_COMMAND + " "):
        return stripped[len(COMPACT_COMMAND) :].strip()
    return None


def fork_request(text: str) -> int | str | None:
    """``/clone`` returns ``"clone"``, bare ``/fork`` returns ``"select"``; ``/fork N``: the entry ID
    ``N``; a malformed fork command: ``"usage"``; anything else: None."""
    words = text.split()
    if not words or words[0] not in (FORK_COMMAND, CLONE_COMMAND):
        return None
    if len(words) == 1:
        return "clone" if words[0] == CLONE_COMMAND else "select"
    argument = words[1] if len(words) == 2 else ""
    # ASCII digits, at most a safe integer's 16: a longer one is no entry
    # and ``int()`` would refuse a very long one.
    if (
        words[0] == FORK_COMMAND
        and 0 < len(argument) <= ENTRY_ID_DIGITS
        and argument.isascii()
        and argument.isdecimal()
    ):
        entry_id = int(argument)
        if entry_id > 0:
            return entry_id
    return "usage"


def fork_refusal(error: DurableProductError, entry_id: int | None) -> str | None:
    """The line a refused fork shows, or None for the session's ordinary
    refusal path (a history that cannot be seeded turns it read-only)."""
    if error.code == "invalid_request":
        if entry_id is None:
            return "Nothing to fork yet."
        return f"No visible entry {entry_id} to fork at."
    if error.code == "imported_history" and error.reason is None:
        # A migrated store not seeded yet: its first prompt seeds it.
        return (
            "Send a prompt first: a migrated store forks once its first prompt "
            "has seeded its history."
        )
    return None


def compaction_notice(result: DurableCompaction) -> tuple[str, bool]:
    """The line a compaction's outcome shows, and whether it is an error."""
    if result.status == "aborted":
        # Pi's error for a manual compaction cancelled with Escape.
        return "Compaction cancelled", True
    if result.status == "completed":
        if result.submission_id is None and result.entry_id is None:
            return "Nothing to compact.", False
        return (
            "Compacted: earlier history is summarized for the next request.",
            False,
        )
    if result.error is not None:
        return f"Error: {result.error}", True
    detail = "" if result.reason is None else f" ({result.reason})"
    return f"Error: compaction {result.status}{detail}", True


def _release(
    session: DurableTerminalSession, worker: _LoopOwner, ui: TerminalUi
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
            worker.stop()
        finally:
            ui.components.screen.close()
    return None


UNAVAILABLE = "Durable command unavailable: {}\n"


def run_durable_tui(command: DurableCommand) -> int:
    """Drive one durable store from the terminal; 0 after a clean disconnect."""

    return run_terminal(command_binding(command))


def run_terminal(
    binding: TerminalBinding,
    *,
    initial: str | None = None,
    failure: str = UNAVAILABLE,
) -> int:
    """Drive one binding from the terminal; 0 after a clean disconnect.

    ``initial`` is dispatched as the first typed line once the session is
    connected (the ordinary positional prompt); ``failure`` formats the
    stderr line of a refused or failed lifetime.
    """

    if not TerminalUi.is_supported(sys.stdin, sys.stderr):
        sys.stderr.write(failure.format("terminal_required"))
        return 2
    ui = TerminalUi(
        input_stream=sys.stdin,
        terminal_stream=sys.stderr,
        cwd=binding.workspace,
        # The ordinary editor's ``keybindings.json`` (DE44zm), which
        # ``/reload`` reads again (DE44zn).
        keybindings_manager=(
            None if binding.settings is None else KeybindingsManager.create()
        ),
    )
    worker = _LoopOwner(name=LOOP_THREAD_NAME)
    session = DurableTerminalSession(binding, ui, worker)
    code = 0
    failed: str | None = None
    with (
        before_forced_end(ui.components.screen.close),
        watch_interrupts(leaving=False) as interrupts,
    ):
        try:
            ui.start(quiet=True)
            session.connect()
            if initial is not None:
                _dispatch(session, initial)
            _prompts(ui, session)
        except KeyboardInterrupt:
            code = 130
        except (DurableProductError, DurableCLIError) as error:
            failed, code = open_refusal(error), 1
        except Exception:  # noqa: BLE001 - private provider/backend payloads stay private
            failed, code = "unavailable", 1
        finally:
            # The terminal is cooked now: Ctrl+C is a signal again.
            interrupts.leaving(interrupted=code == 130)
            released = _release(session, worker, ui)
    if released is not None:
        failed, code = failed or released, 1
    if failed is not None:
        sys.stderr.write(failure.format(failed))
    return code


__all__ = [
    "DurableTerminalSession",
    "TerminalBinding",
    "command_binding",
    "run_durable_tui",
    "run_terminal",
]


async def _settle_view(feed: DurableTranscriptFeed) -> CompletedSnapshot:
    """Wait until the watch has painted every committed fact (or report its end)."""
    assert feed.watch is not None
    return await feed.watch.drain()
