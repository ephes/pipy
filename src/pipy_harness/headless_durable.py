"""Ordinary print, stdin and ``--mode json`` on the durable product (DE44d).

``pipy -p``/``--print`` and ``--mode json`` (with the prompt as an argument
or on stdin) read ``PIPY_DURABLE_DEFAULT`` once and ask the DE44a selector
(``select_session``) which session the run binds, before any executor or
session file exists:

* a SQLite selection (a new session under the durable policy: ``1`` or,
  since DE44h, the variable absent; or an existing durable store under
  either value) runs on the durable product: a new session is
  published with ``create_session_store`` and opened like any store, with
  ``expected_binding`` checked under the writer lease;
* ``--no-session`` under ``1`` runs on Memory;
* a JSONL selection, ``--no-session`` under ``0`` and, under ``0``, a request
  the selector refuses keep the ordinary executor unchanged
  (:func:`run_headless_durable` returns ``None``).

The run uses the DE44c product binding (``DurableBackedProductSession``):
one input is admitted and driven until it settles. Print writes the final
answer to stdout; JSON writes the session header, the committed events
through the ordinary automation serializer and one ``agent_settled``.
Diagnostics go to stderr.

Tools (DE44i, DE44l): the run binds the ordinary catalog
(``ordinary_catalog.cli_catalog``): the built-in tools, the tools of the
extensions the command line activates (``-e``, ``-ne``) and of its MCP
servers, narrowed by ``--tools``, ``--exclude-tools``,
``--no-builtin-tools``, ``--no-tools`` and ``defaultTools`` as the ordinary
session narrows them. The store keeps the ordinary loop's tool stops
(``tool_stops``).

Settings and resources (DE44m): each run composes the ordinary start
(``ordinary_start.ordinary_start``) under the settings and project trust
the ordinary startup resolves: the system prompt from the prompt flags,
context files, skills and ``--skill``, the ``--tool-budget``, the prompt
templates and skills a ``/name`` prompt expands into, and ``--api-key`` as
the starting model's runtime key (never stored). The prompt and budget
are stored at the open boundary, also when continuing a store, as Pi's
``configure`` stores ``instructions`` and ``maxTurns``.

What the binding cannot keep is refused by name before any session write
or provider call (:class:`DurableOrdinaryUnsupported`, status 2):
``codemode`` under ``codemode.mode`` ``"only"`` (durable code mode is
bound since DE38c1), extensions with event hooks, an
extension command and file references in the prompt. JSON for a store whose history the event
projection cannot show refuses ``json_events`` once the writer has applied
its open-time repairs, before the activity marker, any admission or
provider call. Limits are listed in the DE44 work order.
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness import ordinary_startup
from pipy_harness.durable_product_store import HistoryNotProjectable
from pipy_harness.exit_signals import watch_interrupts
from pipy_harness.native.agent.messages import AgentAssistantMessage
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.diagnostics import emit_diagnostic
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.session_selection import Selection
from pipy_harness.native.session_tree import CURRENT_SESSION_VERSION
from pipy_harness.ordinary_selection import select_startup
from pipy_harness.ordinary_start import LEGACY, DurableOrdinaryUnsupported
from pipy_harness.product_durable import (
    DurableBackedProductSession,
    StoreNotices,
)

if TYPE_CHECKING:
    from pipy_harness.native.extensions.contracts import ExtensionActivationBatch
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.ordinary_start import OrdinaryInput


def run_headless_durable(
    args: Any,
    *,
    app_mode: str,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> int | None:
    """Run one print/JSON invocation durably, or ``None`` for the ordinary
    executor. Raises ``ValueError`` (status 2) for every refusal before any
    session write."""
    selection = select_startup(args, sessions_root, stdin_is_tty)
    if selection is None:
        return None
    ordinary_startup.check_tool_budget(args)
    if not selection.workspace.is_dir():
        raise ValueError(f"cwd is not a directory: {selection.workspace}")
    ordinary_startup.check_input_runtime(args, selection.workspace.resolve())
    prompt = _prompt(args, app_mode)
    with watch_interrupts(leaving=True):
        return _run(args, app_mode, selection, prompt)


def _prompt(args: Any, app_mode: str) -> str:
    prompt = args.prompt
    if prompt is None and not sys.stdin.isatty():
        # Verbatim, as the ordinary modes read it: one multiline input.
        prompt = sys.stdin.read()
    if not prompt or not prompt.strip():
        flag = "--mode json" if app_mode == "json" else "--print"
        raise ValueError(f"{flag} requires a prompt argument")
    return str(prompt)


def _open(
    args: Any,
    selection: Selection,
    trusted: tuple[SettingsManager, ExtensionActivationBatch | None],
    observer: Any,
    prompt: str,
) -> tuple[DurableBackedProductSession, OrdinaryInput | None]:
    """The session and the input the prompt admits (DE44m: expanded, and
    refused by name, before any session write; DE44v: ``None`` when an
    extension command or an ``input`` hook handled it), under the settings
    and the ``project_trust`` decision's batch the startup resolved."""
    from pipy_harness.durable_sync_api import create_memory_sync_session
    from pipy_harness.ordinary_catalog import cli_catalog
    from pipy_harness.ordinary_start import as_given
    from pipy_harness.product_durable import open_store

    workspace = selection.workspace.resolve()
    # DE44l: the ordinary catalog, bound before any session write; the
    # session closes its extensions and MCP servers.
    settings, pending = trusted
    catalog = cli_catalog(args, settings, workspace, LEGACY, preloaded=pending)
    try:
        # DE44zd: the profile over the bound catalog (an extension
        # provider's model runs on its extension's provider).
        profile, switch_model = ordinary_startup.session_profile(
            args, selection, workspace, settings, catalog
        )
        start = ordinary_startup.start_composer(args, workspace, settings)(
            catalog, profile
        )
        # DE44z: ``session_start`` before the prompt's command and hooks.
        catalog.start()
        # DE44za: ``/mcp``'s status and usage as in the ordinary prompt
        # mode, whose notices are dropped (no UI).
        expand = start.expander(
            LEGACY,
            _stderr_line,
            # A form that changes a server would run before the store
            # opened and validates, with no run boundary after it in this
            # process: refused (DE44za review round 1, DE44zh limit).
            mcp=lambda line: catalog.run_mcp(
                line, lambda _kind, _text: None, changes=False
            ),
        )
        # An extension command admits nothing and reads the session it runs
        # in, so it runs once the store is open; every other prompt is
        # expanded, and refused by name, before any session write.
        command = start.hooks is not None and start.hooks.command(prompt) is not None
        text = None if command else expand(prompt)
    except BaseException:
        catalog.close()
        raise
    if selection.kind == "memory":
        notices = StoreNotices()
        try:
            sync = create_memory_sync_session(
                workspace=workspace,
                profile=profile,
                tools=catalog.tools,
                system_prompt=start.system_prompt,
                tool_stops=True,
                agent=catalog.agent,
                settings=ordinary_startup.harness_settings(catalog.settings),
                on_report=notices,
            )
        except BaseException:
            catalog.close()
            raise
        try:
            start.apply(sync.configure)
        except BaseException:
            try:
                sync.close()
            finally:
                catalog.close()
            raise
        memory = DurableBackedProductSession(
            sync,
            profile,
            observer,
            _stderr,
            tools=catalog.tools,
            catalog=catalog,
            expand=as_given,
            notices=notices,
        )
        named = _named(memory, args.session_name)
        return named, _expanded(named, expand, prompt) if command else text
    if selection.action in ("new", "fork"):
        from pipy_harness.native.session_children import publish_startup

        try:
            publish_startup(
                selection,
                profile,
                start.system_prompt,
                args.session_name,
                catalog.tools,
                catalog.agent,
            )
        except BaseException:
            catalog.close()
            raise
    session = open_store(
        selection,
        workspace=workspace,
        provider=profile,
        tools=catalog.tools,
        settings=None,
        resources=None,
        observer=observer,
        diagnostic_sink=_stderr,
        codemode=None,
        tool_search=False,
        mcp=None,
        require_projection=observer is not None,
        switch_model=switch_model,
        catalog=catalog,
        start=lambda _catalog, _profile: start,
        expand=as_given,
    )
    assert isinstance(session, DurableBackedProductSession)
    named = _named(session, args.session_name if selection.action == "open" else None)
    return named, _expanded(named, expand, prompt) if command else text


def _expanded(
    session: DurableBackedProductSession,
    expand: Callable[[str], OrdinaryInput | None],
    prompt: str,
) -> OrdinaryInput | None:
    try:
        return expand(prompt)
    except BaseException:
        session.close()
        raise


def _named(
    session: DurableBackedProductSession, name: str | None
) -> DurableBackedProductSession:
    if name is not None:
        try:
            session.set_session_name(name)
        except BaseException:
            session.close()
            raise
    return session


def _stderr(message: str) -> None:
    sys.stderr.write(message)


def _stderr_line(line: str) -> None:
    # An extension's error text may hold terminal sequences.
    emit_diagnostic(None, sys.stderr, line)


class _JsonEvents:
    """Committed ``AgentEvent`` values through the ordinary automation
    serializer, one JSON line each."""

    def __init__(self, writer: Any) -> None:
        from pipy_harness.native.automation.agent_events import (
            AutomationAgentEventAdapter,
        )
        from pipy_harness.native.automation.run_modes import JsonlEventSink

        self.sink = JsonlEventSink(writer)
        self._adapter = AutomationAgentEventAdapter(self.sink)

    def emit(self, event: Any) -> None:
        self._adapter.emit(event)


def _header(selection: Selection) -> dict[str, Any]:
    """The ordinary first JSON line. ``id`` is the outer session ID (a fresh
    one on Memory, ``None`` for a path-bound store); ``timestamp`` is when
    this run started."""
    session_id = selection.session_id
    if selection.kind == "memory":
        session_id = str(uuid.uuid4())
    return {
        "type": "session",
        "version": CURRENT_SESSION_VERSION,
        "id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "cwd": str(selection.workspace.resolve()),
    }


def _answer(messages: tuple[Any, ...]) -> str | None:
    for message in reversed(messages):
        if type(message) is AgentAssistantMessage:
            return message.content.value or None
    return None


def _run(args: Any, app_mode: str, selection: Selection, prompt: str) -> int:
    workspace = selection.workspace.resolve()
    settings, pending = ordinary_startup.startup_settings(args, workspace, app_mode)
    try:
        writer = None
        events: _JsonEvents | None = None
        if app_mode == "json":
            from pipy_harness.native.automation.jsonl import JsonlWriter

            writer = JsonlWriter(sys.stdout.buffer)
            events = _JsonEvents(writer)
        session, admitted = _open(args, selection, (settings, pending), events, prompt)
    except HistoryNotProjectable:
        raise DurableOrdinaryUnsupported(
            "json_events",
            "use --print for this session (its committed history has a shape "
            "the event projection cannot show yet, so no events would be "
            f"written), {LEGACY}",
        ) from None
    except DurableProductError as error:
        return _unavailable(error)
    finally:
        # DE44u: the catalog finalized it; a failed start disposes it.
        ordinary_startup.release(pending)
    try:
        with session:
            result = _submit(session, admitted, selection, writer, events)
    except DurableProductError as error:
        return _unavailable(error)
    except RuntimeError as error:
        print(f"pipy: {error}", file=sys.stderr)
        return 1
    if events is not None and not session.observing:
        # The projection refused a later committed shape: the stream is
        # incomplete although the input ran.
        print(
            "pipy: the committed events could not all be written; "
            "pipy durable resume --format json shows the run",
            file=sys.stderr,
        )
        return 1
    return _report(result, app_mode)


def _submit(
    session: DurableBackedProductSession,
    prompt: OrdinaryInput | None,
    selection: Selection,
    writer: Any,
    events: _JsonEvents | None,
) -> CodingSessionResultSnapshot | None:
    if writer is not None:
        writer.write_line(_header(selection))
    try:
        if prompt is None:
            # Handled before admission (DE44v): no run of its own, as in the
            # ordinary prompt mode; what the command or hooks queued runs
            # (DE44zg).
            return session.run_queued()
        return session.submit_input(prompt)
    finally:
        if writer is not None and events is not None and events.sink.run_started:
            writer.write_line({"type": "agent_settled"})


def _unavailable(error: DurableProductError) -> int:
    print(f"pipy: durable session unavailable: {error.detail}", file=sys.stderr)
    return 1


def _report(result: CodingSessionResultSnapshot | None, app_mode: str) -> int:
    if result is None:
        return 0
    failure = result.provider_failure
    if failure is not None:
        print(
            f"pipy: run failed with {failure.error_type}: {failure.message.value}",
            file=sys.stderr,
        )
        return 1
    if app_mode == "print":
        text = _answer(result.messages)
        if text is not None:
            print(text, file=sys.stdout)
    return 0


__all__ = ["run_headless_durable"]
