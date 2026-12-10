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

Tools (DE44i): the route binds the seven built-in tools (``--no-tools``:
none) and a store it creates keeps the ordinary loop's tool stops; another
tool selection and a ``--tool-budget`` other than 50 refuse
``tools``/``tool_budget`` (``headless_durable.bound_tools``).

What the durable route cannot bind yet is refused by name before any store
write (:class:`DurableOrdinaryUnsupported`, as the DE44c SDK refuses):
a provider other than an explicit
catalog ``--native-provider``/``--native-model``, ``--api-key``, system
prompt flags, ``--no-context-files`` on an existing store, ``--approve`` and
``--no-approve``, explicit resources and extension flags, ``--name``,
``--models``, an invalid ``--thinking`` and forks (the DE44a2 child
builder). Inputs whose text needs commands or file references answer
``unsupported: <capability>``, unless their request ID is already
committed (a resend is answered with its submission). Limits are listed in the DE44 work order.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, Never, TextIO

from pipy_harness.durable_product_api import (
    DurableProductSession,
    ToolCatalogNotBound,
    create_memory_product_session,
    open_reporting_product_session,
)
from pipy_harness.durable_rpc import DurableRpcServer
from pipy_harness.durable_rpc_settings import CatalogModels
from pipy_harness.native.automation.durable_args import (
    DurableCLIError,
    DurableCommand,
)
from pipy_harness.native.catalog import THINKING_LEVELS
from pipy_harness.native.durable.report_lines import report_sink
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_discovery import create_session_store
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

_CREATE = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
_OPEN = "a durable store always opens durably"


def select_durable_rpc(args: Any, sessions_root: Path | None) -> Selection | None:
    """The durable selection of an ordinary RPC start, else ``None``.

    Reads the switch once (an invalid value raises before any file). A
    ``--session`` that matches nothing is left to the ordinary resolver, as
    before; every other refusal of the selector is raised. A match only in
    another workspace is selected as the fork the ordinary prompt would
    offer: a JSONL fork stays with the ordinary server (which asks), a
    durable one is refused by :func:`run_if_durable`.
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
    try:
        selection = select_session(
            Path(args.cwd),
            request,
            durable=durable,
            sessions_root=sessions_root,
            confirm_fork=lambda _candidate: True,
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
        "fork",
        lambda _a, s: s.action == "fork",
        "open the source with --session (a durable fork from the command line "
        "waits for the DE44a2 child builder)",
    ),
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
        lambda a, _s: (
            a.extensions
            or a.skills
            or a.prompt_templates
            or a.themes
            or a.extension_flag_tokens
        ),
        "omit resource and extension flags (extensions, skills and prompt "
        "templates wait for DE36-DE38)",
    ),
    (
        "name",
        lambda a, _s: a.session_name is not None,
        "omit --name (durable sessions have no name yet)",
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


def _tools(args: Any, command: DurableCommand) -> dict[str, ToolRegistration] | None:
    """The ordinary binding's tools (DE44i), checked against the workspace
    settings ``pipy durable rpc`` reads (``defaultTools``)."""
    from pipy_harness import durable_cli, headless_durable

    headless_durable._check_tool_budget(args)
    settings = durable_cli.workspace_settings(command, dict(os.environ))
    return headless_durable.bound_tools(args, settings)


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
    tools = _tools(args, command)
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

    # DE39f: each report is one content-free line among the diagnostics.
    on_report = report_sink(notice)

    async def open_product() -> DurableProductSession:
        # Imported lazily: the provider catalog is only built for a run.
        from pipy_harness import durable_cli

        profile = durable_cli.build_profile(command)
        workspace = selection.workspace
        if selection.kind == "memory":
            return await create_memory_product_session(
                workspace=workspace,
                profile=profile,
                tools=tools,
                system_prompt=ordinary_system_prompt(
                    workspace,
                    profile,
                    load_context_files,
                    tools=tools,
                    no_skills=no_skills,
                ),
                on_report=on_report,
                tool_stops=True,
            )
        assert selection.path is not None
        binding = selection.binding
        if selection.action == "new":
            assert selection.session_id is not None
            prompt = ordinary_system_prompt(
                workspace, profile, load_context_files, tools=tools, no_skills=no_skills
            )
            await asyncio.to_thread(
                create_session_store,
                selection.bucket,
                selection.session_id,
                workspace=workspace,
                profile=profile,
                path=selection.path,
                tools=tools,
                system_prompt=prompt,
                tool_stops=True,
            )
            binding = (selection.session_id, None)
        try:
            return await open_reporting_product_session(
                on_report,
                selection.path,
                workspace=workspace,
                profile=profile,
                tools=tools,
                expected_binding=binding,
                require_bound_tools=True,
            )
        except ToolCatalogNotBound:
            # A store bound with other tools, or with tools but without the
            # ordinary stops (the explicit SDK's).
            raise DurableCLIError("tools", exit_code=1) from None

    server = DurableRpcServer(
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
    return server.run()


__all__ = ["run_if_durable", "select_durable_rpc"]
