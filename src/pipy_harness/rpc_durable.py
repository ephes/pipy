"""Ordinary ``--mode rpc`` under the durable session policy (DE44e).

``pipy --mode rpc`` reads ``PIPY_DURABLE_DEFAULT`` once and asks the DE44a
selector (``select_session``) with the ordinary session flags before any
host, settings or resources are built. A selection of a SQLite store (a new
session under the durable policy: ``1`` or, since DE44h, the variable
absent; or an existing durable identity under either value) or of Memory
(``--no-session`` under the durable policy) is served by the DE43 durable RPC
server (``DurableRpcServer``): the same framing, committed events with
``durableKey``, busy controls, configuration, ``compact``, ``bash`` records
and startup recovery as ``pipy durable rpc``. A JSONL tree or no session
returns ``None``: the ordinary server runs unchanged.

Tools (DE44i, DE44l): the route binds the ordinary catalog
(``ordinary_catalog.cli_catalog``: the built-in tools and the tools of the
extensions and MCP servers the command line activates, narrowed by the tool
flags and ``defaultTools``), and a store it creates keeps the ordinary
loop's tool stops. The extensions and MCP servers are closed when the
server ends.

Settings and resources (DE44m): the route resolves its profile and start
as the print route does (``headless_durable.headless_profile`` and
``start_composer``): settings defaults for the provider and model,
``--api-key``, ``--approve``/``--no-approve``, ``--models`` (the scope of
``cycle_model``), the prompt flags, skills, prompt templates and themes,
and ``--tool-budget``; the start's prompt and budget are stored when the
store opens. A prompt, steer or follow-up expands a skill or prompt
template ``/name`` as the ordinary RPC does.

What the durable route cannot bind yet is refused by name before any store
write (:class:`DurableOrdinaryUnsupported`, as the DE44c SDK refuses): a
provider and model that are not a catalog model, ``codemode`` under
``codemode.mode`` ``"only"`` (DE38c1), extensions with event hooks and an invalid ``--thinking``.
Inputs that name an extension command or hold file references answer
``unsupported: <capability>``, unless their request ID is already
committed (a resend is answered with its submission). Limits are listed in the DE44 work order.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Never, TextIO

from pipy_harness.durable_product_api import (
    DurableProductSession,
    ToolCatalogNotBound,
    create_memory_product_session,
    open_reporting_product_session,
)
from pipy_harness.durable_rpc import CommittedEventWriter, DurableRpcServer
from pipy_harness.durable_rpc_settings import CatalogModels
from pipy_harness.native.automation.durable_args import (
    DurableCLIError,
    DurableCommand,
)
from pipy_harness.native.catalog import THINKING_LEVELS
from pipy_harness.native.durable.generation_transport import host_thread
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.report_lines import report_sink
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_policy import read_durable_default
from pipy_harness.native.session_selection import (
    Selection,
    SessionSelectionRefused,
    select_session,
    session_request,
)
from pipy_harness.product_durable import DurableOrdinaryUnsupported, OrdinaryInput

if TYPE_CHECKING:
    from pipy_harness.ordinary_catalog import OrdinaryCatalog
    from pipy_harness.ordinary_events import OrdinaryEvents
    from pipy_harness.product_durable import OrdinaryStart

    from .native.durable.completed_values import CompletedSnapshot
    from .native.durable.product_values import DurableProviderProfile
    from .native.durable.reports import OnReport
    from .native.session_tree import NativeSessionTree
    from .ordinary_session_transition import Operation

_CREATE = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
_OPEN = "a durable store always opens durably"


def select_durable_rpc(args: Any, sessions_root: Path | None) -> Selection | None:
    """The durable selection of an ordinary RPC start, else ``None``.

    Reads the switch once (an invalid value raises before any file). A
    ``--session`` that matches nothing is left to the ordinary resolver, as
    before; every other refusal of the selector is raised. A match only in
    another workspace is selected as the fork the ordinary prompt would
    offer: a JSONL fork stays with the ordinary server (which asks), a
    durable one requires confirmation before the copy.
    """
    durable = read_durable_default()
    request = session_request(
        session=args.session_target,
        fork=args.fork_target,
        session_id=args.session_id,
        continue_recent=bool(args.continue_recent),
        resume=bool(args.resume_picker),
        no_session=bool(args.no_session),
    )
    from .cli import _confirm_cross_project_fork

    try:
        selection = select_session(
            Path(args.cwd),
            request,
            durable=durable,
            sessions_root=sessions_root,
            confirm_fork=lambda c: (
                (not durable and c.kind == "jsonl")
                or _confirm_cross_project_fork(c.cwd)
            ),
        )
    except SessionSelectionRefused as refused:
        if refused.reason == "not_found" and request.mode == "session":
            return None
        raise
    return None if selection.kind in ("jsonl", "none") else selection


def _refuse(capability: str, action: str, suffix: str) -> Never:
    raise DurableOrdinaryUnsupported(capability, f"{action}, {suffix}")


# The ordinary flags the durable route cannot honour yet: capability, test,
# next action. Checked in this order before any store write.
_UNBOUND: tuple[tuple[str, Callable[[Any, Selection], object], str], ...] = (
    (
        "thinking",
        lambda a, _s: a.thinking is not None and a.thinking not in THINKING_LEVELS,
        "pass a valid --thinking level",
    ),
)


def _check_flags(args: Any, selection: Selection) -> DurableCommand:
    """The profile's command, or a refusal by capability name."""
    suffix = _OPEN if selection.action == "open" else _CREATE
    for capability, unbound, action in _UNBOUND:
        if unbound(args, selection):
            _refuse(capability, action, suffix)
    return DurableCommand(
        action="rpc",
        store=selection.path or Path(os.devnull),
        workspace=selection.workspace,
        provider=args.native_provider,
        model=args.native_model,
        thinking=args.thinking,
        no_tools=bool(args.no_tools),
        format="text",
        prompt=None,
        stdin=False,
        task_id=None,
        conversation_id=None,
        nonce=None,
    )


def _catalog(
    args: Any,
    command: DurableCommand,
    suffix: str,
    notify: Callable[[str], None],
) -> OrdinaryCatalog:
    """The ordinary catalog (DE44i, DE44l) under the settings and project
    trust the ordinary RPC startup resolves (``defaultTools``,
    ``extensions``, a global extension's ``project_trust`` decision,
    ``--approve``/``--no-approve`` and ``--models``, DE44m); the extensions
    that decision activated are finalized, not activated again (DE44u)."""
    from pipy_harness import headless_durable
    from pipy_harness.ordinary_catalog import cli_catalog

    headless_durable._check_tool_budget(args)
    assert command.workspace is not None
    workspace = command.workspace.resolve()
    settings, pending = headless_durable._settings(args, workspace, "rpc")
    try:
        return cli_catalog(
            args, settings, workspace, suffix, notify=notify, preloaded=pending
        )
    finally:
        headless_durable.release(pending)


def _expander(
    start: OrdinaryStart, suffix: str, notify: Callable[[str], None]
) -> Callable[[str], tuple[OrdinaryInput | None, str | None]]:
    """An input's admitted input (DE44m, DE44t; ``None``: an extension
    command or an ``input`` hook handled it, DE44v), or the RPC error a
    refusal answers (``unsupported: <capability>``)."""
    expand = start.expander(suffix, notify)

    def admitted(content: str) -> tuple[OrdinaryInput | None, str | None]:
        try:
            return expand(content), None
        except DurableOrdinaryUnsupported as refused:
            return OrdinaryInput(content), f"unsupported: {refused.capability}"

    return admitted


def run_if_durable(
    args: Any,
    sessions_root: Path | None,
    *,
    stdin: TextIO | None = None,
    stdout_buffer: BinaryIO | None = None,
    error_stream: TextIO | None = None,
) -> int | None:
    """Serve an ordinary RPC start on the durable product when the selector
    picks a durable kind; ``None`` leaves it to the ordinary server."""
    selection = select_durable_rpc(args, sessions_root)
    if selection is None:
        return None
    # Named refusals first: an extension flag's value parses as the prompt.
    command = _check_flags(args, selection)
    if args.prompt is not None:
        raise ValueError(
            "--mode rpc does not accept a positional prompt; send a "
            '{"type":"prompt","message":"..."} command on stdin'
        )
    errors = sys.stderr if error_stream is None else error_stream

    def notice(line: str) -> None:
        # A reference's line carries the ordinary prefix already (DE44t).
        errors.write(f"{line if line.startswith('pipy: ') else 'pipy: ' + line}\n")
        errors.flush()

    catalog = _catalog(
        args, command, _OPEN if selection.action == "open" else _CREATE, notice
    )
    try:
        return _serve(
            args,
            selection,
            command,
            catalog,
            notice,
            stdin=stdin,
            stdout_buffer=stdout_buffer,
            errors=errors,
        )
    finally:
        catalog.close()


def _serve(
    args: Any,
    selection: Selection,
    command: DurableCommand,
    catalog: OrdinaryCatalog,
    notice: Callable[[str], None],
    *,
    stdin: TextIO | None,
    stdout_buffer: BinaryIO | None,
    errors: TextIO,
) -> int:
    from pipy_harness import headless_durable

    tools, agent = catalog.tools, catalog.agent
    # DE39f: each report is one content-free line among the diagnostics.
    on_report = report_sink(notice, None if agent is None else agent.registry)
    settings = catalog.settings
    assert settings is not None
    workspace = selection.workspace.resolve()
    # DE44m: the ordinary startup resolution (settings defaults, thinking,
    # retry, ``--api-key``) under the settings the catalog was bound under,
    # and the start's prompt, budget and resources.
    profile, switch_model = headless_durable.session_profile(
        args, selection, workspace, settings, catalog
    )
    start = headless_durable.start_composer(args, workspace, settings)(catalog, profile)
    suffix = _OPEN if selection.action == "open" else _CREATE

    async def open_product() -> DurableProductSession:
        from .native.session_children import publish_startup
        from .ordinary_session_transition import configured, named

        if selection.kind == "memory":
            memory = await create_memory_product_session(
                workspace=workspace,
                profile=profile,
                tools=tools,
                system_prompt=start.system_prompt,
                on_report=on_report,
                tool_stops=True,
                agent=agent,
            )
            await configured(memory, start)
            return await _started(await named(memory, args.session_name))
        assert selection.path is not None
        binding = selection.binding
        if selection.action in ("new", "fork"):
            await asyncio.to_thread(
                publish_startup,
                selection,
                profile,
                start.system_prompt,
                args.session_name,
                tools,
                agent,
            )
            binding = (selection.session_id, None)
        try:
            product = await open_reporting_product_session(
                on_report,
                selection.path,
                workspace=workspace,
                profile=profile,
                tools=tools,
                agent=agent,
                expected_binding=binding,
                require_bound_tools=True,
                switch_model=switch_model,
                history_agent=catalog.history_agent,
            )
            # The start's prompt and budget, before any admission (DE44m).
            await configured(product, start)
            product = await named(
                product, args.session_name if selection.action == "open" else None
            )
        except ToolCatalogNotBound:
            # A store bound with other tools, or with tools but without the
            # ordinary stops (the explicit SDK's).
            raise DurableCLIError("tools", exit_code=1) from None
        return await _started(product)

    async def _started(product: DurableProductSession) -> DurableProductSession:
        """The lifetime opened: ``session_start`` before the first command
        (DE44z); a failing hook dispatch closes the product."""
        try:
            await host_thread(catalog.start)
        except BaseException:
            await product.close()
            raise
        return product

    server = OrdinaryRpcServer(
        open_product,
        store=selection.path,
        workspace=selection.workspace,
        stdin=sys.stdin if stdin is None else stdin,
        stdout_buffer=sys.stdout.buffer if stdout_buffer is None else stdout_buffer,
        error_stream=errors,
        models=CatalogModels(
            command,
            args,
            settings,
            profile._selection[0],
            hidden=catalog.hidden_providers(),
            catalog=catalog,
        ),
        session_id=selection.session_id,
        expand=_expander(start, suffix, notice),
        commands=start.hooks,
    )
    server.on_report = on_report
    server.tools = tools
    server.start = start
    server.observe = catalog.observe()
    server.events = None if start.hooks is None else start.hooks.events
    if start.hooks is not None:
        start.hooks.read_session = server.session_tree
    server.refuse_model = catalog.refuse_agent_start
    server.mcp = _mcp(catalog)
    return server.run()


def _mcp(catalog: OrdinaryCatalog) -> Callable[[str, Any], bool]:
    """The route's ``/mcp`` (DE44zh, ``DurableRpcServer.mcp``)."""

    def mcp(text: str, ports: Any) -> bool:
        if ports is None:
            return catalog.runs_mcp(text)
        notify, ui = ports
        # The server checked the store first (``DurableRpcServer._mcp_command``).
        return catalog.run_mcp(text, notify, ui=ui, settled=True)

    return mcp


class OrdinaryRpcServer(DurableRpcServer):
    on_report: OnReport
    # The route's tools (DE44i): a transition's child binds them too.
    tools: dict[str, ToolRegistration] | None
    # The route's start (DE44m): a transition's replacement stores it.
    start: OrdinaryStart | None = None
    # The next projection is a transition's baseline (DE44a2).
    _baseline = False
    # The extensions' lifecycle observers and session hooks (DE44z).
    observe: Callable[[Any], None] | None = None
    events: OrdinaryEvents | None = None

    def _dispatch(self, ctype: str, cid: Any, command: dict[str, Any]) -> None:
        if ctype == "get_fork_messages":
            from .ordinary_session_transition import fork_points

            current = self._product
            assert current is not None
            points = self._call(lambda: fork_points(current))
            self._respond(
                cid,
                ctype,
                {
                    "messages": [
                        {"entryId": str(point.entry_id), "text": point.text}
                        for point in points
                    ]
                },
            )
            return
        if ctype in ("get_tree", "get_entries"):
            self._tree_command(ctype, cid, command)
            return
        if ctype == "set_session_name":
            name = command.get("name")
            if not isinstance(name, str) or not name.strip():
                self._respond_error(cid, ctype, "session name must be non-empty")
                return
            product = self._product
            assert product is not None
            self._call(lambda: self._name_if_idle(product, name))
            self._respond(cid, ctype, None)
            return
        if ctype == "get_available_models" and isinstance(self._models, CatalogModels):
            # DE44zh: the ordinary list, an extension provider's selectable
            # models included.
            models = self._models
            self._respond(cid, ctype, self._call(lambda: self._available(models)))
            return
        if ctype == "new_session" and "parentSession" in command:
            self._respond_error(cid, ctype, "parentSession is not supported")
            return
        if ctype not in ("clone", "fork", "switch_session", "new_session"):
            return super()._dispatch(ctype, cid, command)
        # Bash may have left its registry while still recording the result.
        if self._threads_busy():
            raise DurableProductError("busy")
        self._call(lambda: self._move(ctype, cid, command))

    async def _available(self, models: CatalogModels) -> dict[str, Any]:
        from .durable_rpc_settings import model

        product = self._product
        assert product is not None
        current = await product.configuration()
        found = await asyncio.to_thread(
            models.models, (current.provider, current.model)
        )
        return {"models": [model(*pm) for pm in found]}

    def _tree_command(self, ctype: str, cid: Any, command: dict[str, Any]) -> None:
        """Pi's ``get_tree`` and ``get_entries`` over the listed records
        (DE44q, ``durable_rpc_tree``)."""
        from .durable_rpc_tree import imported_ids, leaf, since, tree_entries, tree_line
        from .native.automation.rpc import _js_since

        product = self._product
        assert product is not None
        imported = self._imported

        async def read() -> list[dict[str, Any]]:
            snapshot = await self._view()
            ids = await product._read(
                lambda: imported_ids(
                    product._session._owner.storage,
                    product._header(),
                    product._conversation_id,
                    len(imported),
                )
            )
            return tree_entries(zip(ids, imported, strict=True), snapshot)

        rows = self._call(read)
        if ctype == "get_tree":
            self._writer.write_raw_line(tree_line(cid, rows))
            return
        after = since(rows, command)
        if after is None:
            self._respond_error(
                cid, ctype, f"Entry not found: {_js_since(command.get('since'))}"
            )
            return
        self._respond(cid, ctype, {"entries": after, "leafId": leaf(rows)})

    def session_tree(self) -> NativeSessionTree:
        """The committed session for a command's ``ctx.session_manager`` and
        ``ctx.conversation`` (read on the command's own thread)."""
        from .durable_tui_transfer import native_tree

        product = self._product
        assert product is not None

        async def read() -> NativeSessionTree:
            snapshot = await self._view()
            return (await native_tree(product, snapshot, self.store)).tree

        return self._call(read)

    def _project(self, snapshot: CompletedSnapshot) -> None:
        if self._baseline:
            self._baseline = False
            self._events.skip(snapshot)
        else:
            super()._project(snapshot)
        # The observers see the events written after the lifetime's or a
        # transition's first projection, which writes restored history
        # (DE44z: an ordinary reopen tells them nothing about it).
        self._events.observe = self.observe

    async def _name_if_idle(self, product: DurableProductSession, name: str) -> None:
        from .ordinary_session_transition import name_product

        if self._product_resuming or self._compacting_here():
            raise DurableProductError("busy")
        await name_product(product, name)

    def _session_model(
        self, provider: str, model: str
    ) -> DurableProviderProfile | None:
        """``set_model``'s profile for the model of a switch's target."""
        found = None if self._models is None else self._models.profile(provider, model)
        if found is not None and self.refuse_model is not None:
            try:
                self.refuse_model(found)
            except ValueError:
                return None
        return found

    async def _move(self, command: str, cid: Any, fields: dict[str, Any]) -> None:
        from .ordinary_session_transition import (
            CLOSE_FAILED,
            prepare_transition,
            release_source,
        )

        source = self._product
        assert source is not None and self._watch is not None
        if self._inputs or any(not task.done() for task in self._compactions):
            raise DurableProductError("busy")
        if self._active is not None and not self._active.done():
            # The last event can reach the client before its resume finishes draining.
            if await self._live_work():
                raise DurableProductError("busy")
            await self._active
        entry = fields.get("entryId") if command == "fork" else None
        path = fields.get("sessionPath") if command == "switch_session" else None
        if command == "fork" and (not isinstance(entry, str) or not entry):
            self._respond_error(cid, command, "fork requires entryId")
            return
        if command == "switch_session" and (not isinstance(path, str) or not path):
            self._respond_error(cid, command, "switch_session requires sessionPath")
            return
        operations: dict[str, Operation] = {
            "switch_session": "switch",
            "fork": "fork",
            "new_session": "new",
            "clone": "clone",
        }
        new, result = await prepare_transition(
            source,
            operations[command],
            tools=self.tools,
            entry_id=entry,
            path=self._workspace / path if path else None,
            on_report=self.on_report,
            start=self.start,
            events=self.events,
            models=self._session_model,
        )
        if result.refusal:
            self._respond_error(
                cid, command, f"session transition refused: {result.refusal}"
            )
            return
        if new is not source:
            self._watch.stop()
            self._product = new
            released = await release_source(source)
            # The target's committed facts are the transition's baseline:
            # they are not written as events (``get_messages`` reads them),
            # and the keys of later events are the new session's.
            self._session_id, self.store = (
                result.active.session_id,
                result.active.session_path,
            )
            self._refusal = None
            self._events = CommittedEventWriter(self._writer, self._notice)
            self._baseline = True
            await self._attach()
            if not released:
                # The transition has completed: a failed close of the source
                # is one best-effort diagnostic line after the rebinding;
                # the response still reports success.
                with contextlib.suppress(OSError, ValueError):
                    self._notice(CLOSE_FAILED)
        data: dict[str, Any] = {"cancelled": False}
        if command == "fork":
            data["text"] = "Forked native session"
        self._respond(cid, command, data)


__all__ = ["run_if_durable", "select_durable_rpc"]
