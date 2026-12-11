"""Ordinary ``--mode rpc`` under the durable session policy (DE44e).

``pipy --mode rpc`` reads ``PIPY_DURABLE_DEFAULT`` once and asks the DE44a
selector (``select_session``) with the ordinary session flags before any
host, settings or resources are built. A selection of a SQLite store (a new
session under ``1``, or an existing durable identity under either value) or
of Memory (``--no-session`` under ``1``) is served by the DE43 durable RPC
server (``DurableRpcServer``): the same framing, committed events with
``durableKey``, busy controls, configuration, ``compact``, ``bash`` records
and startup recovery as ``pipy durable rpc``. A JSONL tree or no session
returns ``None``: the ordinary server runs unchanged.

Tools (DE44i, DE44l): the route binds the ordinary catalog
(``ordinary_catalog.cli_catalog``: the built-in tools and the tools of the
extensions and MCP servers the command line activates, narrowed by the tool
flags and ``defaultTools``), and a store it creates keeps the ordinary
loop's tool stops; a ``--tool-budget`` other than 50 refuses
``tool_budget``. The extensions and MCP servers are closed when the server
ends.

What the durable route cannot bind yet is refused by name before any store
write (:class:`DurableOrdinaryUnsupported`, as the DE44c SDK refuses):
a provider other than an explicit
catalog ``--native-provider``/``--native-model``, ``--api-key``, system
prompt flags, ``--no-context-files`` on an existing store, ``--approve`` and
``--no-approve``, skill, prompt-template and theme flags, ``codemode`` in
the tool selection, extensions with event hooks,
``--models`` and an invalid ``--thinking``. Inputs whose text needs commands or file references answer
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
from pipy_harness.product_durable import (
    DurableOrdinaryUnsupported,
    ordinary_system_prompt,
    unbound_input,
)

if TYPE_CHECKING:
    from pipy_harness.ordinary_catalog import OrdinaryCatalog

    from .native.durable.completed_values import CompletedSnapshot
    from .native.durable.reports import OnReport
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
        "provider",
        lambda a, _s: (
            a.native_provider is None
            or a.native_model is None
            or a.native_provider == "fake"
        ),
        "pass --native-provider and --native-model of a catalog model "
        "(settings defaults and the fake provider are not bound)",
    ),
    (
        "api_key",
        lambda a, _s: a.api_key is not None,
        "configure the provider's auth instead (a runtime key cannot be "
        "reconstructed for recovery)",
    ),
    (
        "system_prompt",
        lambda a, _s: a.system_prompt is not None or a.append_system_prompt,
        "omit the system prompt flags",
    ),
    (
        "context_files",
        lambda a, s: a.no_context_files and s.action == "open",
        "omit --no-context-files (an existing store keeps the request template "
        "it was created with)",
    ),
    (
        "no_skills",
        lambda a, s: bool(getattr(a, "no_skills", False)) and s.action == "open",
        "omit --no-skills (an existing store keeps the request template it "
        "was created with)",
    ),
    (
        "trust",
        lambda a, _s: a.trust_override is not None,
        "omit --approve/--no-approve (the provider profile reads project "
        "settings under the saved or default trust)",
    ),
    (
        "resources",
        lambda a, _s: a.skills or a.prompt_templates or a.themes,
        "omit skill, prompt-template and theme flags (skills and prompt "
        "templates wait for DE36-DE38)",
    ),
    ("models", lambda a, _s: a.scoped_models is not None, "omit --models"),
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
    ``extensions``, a global extension's ``project_trust`` decision)."""
    from pipy_harness import headless_durable
    from pipy_harness.ordinary_catalog import cli_catalog

    headless_durable._check_tool_budget(args)
    assert command.workspace is not None
    workspace = command.workspace.resolve()
    settings = headless_durable._settings(args, workspace, "rpc")
    return cli_catalog(args, settings, workspace, suffix, notify=notify)


def _admit(content: str) -> str | None:
    capability = unbound_input(content)
    return None if capability is None else f"unsupported: {capability}"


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
    load_context_files = not args.no_context_files
    no_skills = bool(getattr(args, "no_skills", False))

    def notice(line: str) -> None:
        errors.write(f"pipy: {line}\n")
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
            load_context_files,
            no_skills,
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
    load_context_files: bool,
    no_skills: bool,
    *,
    stdin: TextIO | None,
    stdout_buffer: BinaryIO | None,
    errors: TextIO,
) -> int:
    tools, agent = catalog.tools, catalog.agent
    # DE39f: each report is one content-free line among the diagnostics.
    on_report = report_sink(notice, None if agent is None else agent.registry)

    async def open_product() -> DurableProductSession:
        # Imported lazily: the provider catalog is only built for a run.
        from pipy_harness import durable_cli

        from .native.session_children import publish_startup
        from .ordinary_session_transition import named

        # The settings the catalog was bound under: one trust decision.
        profile = durable_cli.build_profile(command, catalog.settings)
        workspace = selection.workspace
        if selection.kind == "memory":
            memory = await create_memory_product_session(
                workspace=workspace,
                profile=profile,
                tools=tools,
                system_prompt=ordinary_system_prompt(
                    workspace,
                    profile,
                    load_context_files,
                    tools=tools,
                    no_skills=no_skills,
                    declared=catalog.declared,
                ),
                on_report=on_report,
                tool_stops=True,
                agent=agent,
            )
            return await named(memory, args.session_name)
        assert selection.path is not None
        binding = selection.binding
        if selection.action in ("new", "fork"):
            prompt = ordinary_system_prompt(
                workspace,
                profile,
                load_context_files,
                tools=tools,
                no_skills=no_skills,
                declared=catalog.declared,
            )
            await asyncio.to_thread(
                publish_startup,
                selection,
                profile,
                prompt,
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
            )
            return await named(
                product, args.session_name if selection.action == "open" else None
            )
        except ToolCatalogNotBound:
            # A store bound with other tools, or with tools but without the
            # ordinary stops (the explicit SDK's).
            raise DurableCLIError("tools", exit_code=1) from None

    server = OrdinaryRpcServer(
        open_product,
        store=selection.path,
        workspace=selection.workspace,
        stdin=sys.stdin if stdin is None else stdin,
        stdout_buffer=sys.stdout.buffer if stdout_buffer is None else stdout_buffer,
        error_stream=errors,
        models=CatalogModels(command),
        session_id=selection.session_id,
        admit=_admit,
    )
    server.on_report = on_report
    server.tools = tools
    return server.run()


class OrdinaryRpcServer(DurableRpcServer):
    on_report: OnReport
    # The route's tools (DE44i): a transition's child binds them too.
    tools: dict[str, ToolRegistration] | None
    # The next projection is a transition's baseline (DE44a2).
    _baseline = False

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
        if ctype == "new_session" and "parentSession" in command:
            self._respond_error(cid, ctype, "parentSession is not supported")
            return
        if ctype not in ("clone", "fork", "switch_session", "new_session"):
            return super()._dispatch(ctype, cid, command)
        # Bash may have left its registry while still recording the result.
        if any(thread.is_alive() for thread in self._bash_threads):
            raise DurableProductError("busy")
        self._call(lambda: self._move(ctype, cid, command))

    def _project(self, snapshot: CompletedSnapshot) -> None:
        if self._baseline:
            self._baseline = False
            self._events.skip(snapshot)
            return
        super()._project(snapshot)

    async def _name_if_idle(self, product: DurableProductSession, name: str) -> None:
        from .ordinary_session_transition import name_product

        if self._product_resuming or self._compacting_here():
            raise DurableProductError("busy")
        await name_product(product, name)

    async def _move(self, command: str, cid: Any, fields: dict[str, Any]) -> None:
        from .ordinary_session_transition import (
            CLOSE_FAILED,
            prepare_transition,
            release_source,
        )

        source = self._product
        assert source is not None and self._watch is not None
        if any(not task.done() for task in self._compactions):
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
