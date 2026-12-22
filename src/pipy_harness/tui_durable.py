"""The plain interactive ``pipy`` under the durable session policy (DE44f).

An interactive start reads ``PIPY_DURABLE_DEFAULT`` once and asks the DE44a
selector (``select_session``) which session it binds, before any host,
executor or session file exists:

* a SQLite selection (a new session under the durable policy: ``1`` or,
  since DE44h, the variable absent; or an existing durable store under
  either value) and Memory (``--no-session`` under that policy) are
  driven by the DE42 durable terminal session (``durable_tui``) on DE44c's
  binding (the ordinary tool catalog under the ordinary tool stops: the
  built-in, extension and MCP tools of the ordinary selection, DE44i and
  DE44l; extension commands, hooks and UI are not bound): committed rows,
  the resumed unfinished run, Escape,
  ``/compact``, ``/tree`` and file-backed children (DE44a2, binding the
  same tools);
* a JSONL selection and no session return ``None``: the ordinary TUI runs
  unchanged.

``-r`` on a terminal opens one picker over both session kinds
(discovery candidates of this workspace and of all workspaces); a picked
store is opened here, a picked legacy tree is handed to the ordinary TUI as
an exact ``--session`` choice.

Settings and resources (DE44m): the start is composed as in the print
route (prompt flags, skills, prompt templates, themes, ``--tool-budget``,
``--api-key``) and its prompt and budget are stored when the store opens;
a typed or initial ``/name`` line that a skill or prompt template claims
expands as in the ordinary terminal.

The input runtime (DE44w) follows the ordinary rule: ``auto`` on a
terminal (stdin and stderr) is the durable terminal editor; another
``--input-runtime`` or no terminal is the line-mode REPL over the same
session (``durable_line``), after the ordinary startup check of the
runtime.

What the binding cannot keep refuses by name before any session write
(:class:`DurableOrdinaryUnsupported`, status 2): ``codemode`` under
``codemode.mode`` ``"only"`` (DE38c1) and extensions with event hooks
(DE44l), and a positional prompt that is a ``/name`` no skill or template
claims (a positional ``!`` line runs as the first typed line, DE44zl).
A typed line that needs file references or an unclaimed command shows a
notice and is not sent. Limits are
listed in the DE44 work order.
"""

from __future__ import annotations

import functools
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness import durable_line, durable_tui, ordinary_startup
from pipy_harness.durable_host_agent import diagnostic_line
from pipy_harness.native.session_selection import Selection
from pipy_harness.native.tui import TerminalUi
from pipy_harness.ordinary_selection import select_startup
from pipy_harness.ordinary_start import (
    LEGACY,
    DurableOrdinaryUnsupported,
    resolve_references,
)

if TYPE_CHECKING:
    from pipy_harness.durable_tui_transfer import Reloaded
    from pipy_harness.native.durable.product_values import DurableProviderProfile
    from pipy_harness.native.resources import WorkspaceResources
    from pipy_harness.ordinary_catalog import OrdinaryCatalog
    from pipy_harness.ordinary_start import OrdinaryStart

FAILURE = "pipy: durable session unavailable: {}\n"


def _terminal() -> bool:
    """Whether the durable TUI can paint here (stdin and stderr are a
    terminal), else the line mode reads (DE44w); tests replace it."""
    return TerminalUi.is_supported(sys.stdin, sys.stderr)


def run_if_durable(
    args: Any, sessions_root: Path | None, *, stdin_is_tty: Callable[[], bool]
) -> int | None:
    """Drive an interactive start on the durable product, or ``None`` for
    the ordinary TUI. Raises ``ValueError`` (status 2) for every refusal
    before any session write."""
    selection = select_startup(args, sessions_root, stdin_is_tty)
    if selection is None:
        return None
    workspace = selection.workspace
    if not workspace.is_dir():
        raise ValueError(f"cwd is not a directory: {workspace}")
    workspace = workspace.resolve()
    # DE44w: the ordinary startup check of an explicit input runtime, on
    # the selected session's workspace, before any session write.
    ordinary_startup.check_input_runtime(args, workspace)
    ordinary_startup.check_tool_budget(args)
    _check_workflow_record(args)
    if getattr(args, "verbose_startup", False):
        # DE44h: the durable terminal draws its session line, not the
        # ordinary startup chrome the flag forces.
        print(
            "pipy: --verbose has no effect in a durable session (no startup "
            f"chrome); {LEGACY}",
            file=sys.stderr,
        )
    initial = None if args.prompt is None else str(args.prompt)
    # The ordinary rule (``CodingSession._build_terminal_ui``): the editor
    # for ``auto`` on a terminal, else the line-mode REPL.
    editor = args.input_runtime == "auto" and _terminal()
    # DE44u: the startup check (stdin and stdout are terminals) decides, as
    # in the ordinary start, whether the trust question and the
    # ``project_trust`` hooks' dialogs (drawn on stdout) are offered.
    binding, catalog = _binding(args, selection, workspace, initial, stdin_is_tty())
    try:
        if editor:
            return durable_tui.run_terminal(binding, initial=initial, failure=FAILURE)
        return durable_line.run_line(
            binding, input_runtime=args.input_runtime, initial=initial, failure=FAILURE
        )
    finally:
        catalog.close()


def _check_workflow_record(args: Any) -> None:
    """The ordinary interactive start writes a ``pipy-session`` workflow
    record that ``--goal``, ``--slug`` and ``--root`` name; a durable
    session writes none (DE39, DE45d), so given ones refuse by name before
    any write instead of being dropped (DE44h)."""
    given = [
        flag
        for flag, value in (
            ("--goal", args.goal),
            ("--slug", getattr(args, "slug", None)),
            ("--root", args.root),
        )
        if value is not None
    ]
    if given:
        raise DurableOrdinaryUnsupported(
            "workflow_record",
            f"omit {', '.join(given)} (a durable session writes no "
            f"pipy-session workflow record), {LEGACY}",
        )


def _refuse_initial(
    text: str,
    resource: Callable[[str], tuple[str | None, str | None, bool] | None],
    command: Callable[[str], str | None] = lambda _text: None,
) -> None:
    """The positional prompt is dispatched as a typed line, which strips
    it to recognise commands and ``!`` lines: refuse those the durable
    session does not run (a ``/`` line that names no extension command,
    skill, template or custom command), before any store exists. A ``!``
    line runs as typed (DE44zl). File references resolve when the line is
    sent (DE44t)."""
    stripped = text.strip()
    if stripped.startswith("/"):
        if command(stripped) is not None:
            return
        found = resource(text)
        if found is not None and found[2]:
            return
        if found is not None:
            # Passed through as an ordinary turn (its references resolve).
            return
        raise DurableOrdinaryUnsupported(
            "commands",
            "send the text without a leading '/' (only extension, skill, "
            "prompt-template and custom commands, /compact, /tree and the "
            f"session commands run in the durable session), {LEGACY}",
        )


def _apply_theme(settings: Any) -> None:
    """The settings' ``theme`` as the ordinary start applies it (DE44m); the
    theme registry with ``--theme`` paths is installed with the start's
    resources."""
    from pipy_harness.cli import _apply_settings_theme_env

    _apply_settings_theme_env(settings.merged_file_settings())


class _Notices:
    """The host's diagnostics and tool notifications: on stderr until the
    terminal paints, then transcript notices (stderr is the terminal)."""

    def __init__(self) -> None:
        self.target: durable_tui.Notice | None = None

    def __call__(self, line: str) -> None:
        if self.target is not None:
            self.target(line)
        else:
            from pipy_harness.native.session_tree_commands import sanitize_label_text

            line = "\n".join(map(sanitize_label_text, line.splitlines()))
            sys.stderr.write(f"{diagnostic_line(line)}\n")
            sys.stderr.flush()


def _resource_line(
    resources: WorkspaceResources,
) -> Callable[[str], tuple[str | None, str | None, bool] | None]:
    """A typed line's skill, prompt template or custom command, as the
    ordinary TUI resolves it after its built-ins (``dispatch_resource_command``
    without ``prompt``): the text to send, the message and whether the text
    is an expansion (sent as it is) rather than the line itself (an
    ordinary turn: its file references are checked); a skill that cannot
    run sends the line as it stands, an empty expansion sends nothing
    (DE44m)."""
    from pipy_harness.native.resources import dispatch_resource_command

    def resolve(text: str) -> tuple[str | None, str | None, bool] | None:
        found = dispatch_resource_command(text, resources)
        if found is None:
            return None
        if found.is_run:
            return found.provider_text or "", found.message or None, True
        if found.is_pass_through:
            return text, found.message or None, False
        return None, found.message or None, True

    return resolve


def _binding(
    args: Any,
    selection: Selection,
    workspace: Path,
    initial: str | None,
    interactive_tty: bool,
) -> tuple[durable_tui.TerminalBinding, OrdinaryCatalog]:
    from pipy_harness.native.durable.report_lines import report_sink

    from .cli import _resource_options_from_args
    from .durable_tui_models import startup_models
    from .ordinary_catalog import cli_catalog
    from .ordinary_start import ordinary_resources

    # DE44u: the ordinary startup's trust, on the terminal (its question
    # and the ``project_trust`` hooks' UI) before the durable terminal
    # paints; the catalog finalizes the extensions the hooks ran in.
    settings, pending = ordinary_startup.startup_settings(
        args, workspace, "interactive", interactive_tty=interactive_tty
    )
    notices = _Notices()
    try:
        _apply_theme(settings)
        # DE44i, DE44l: the ordinary catalog under stored stops, bound
        # before the terminal paints so its refusals are status 2;
        # ``run_if_durable`` closes its extensions and MCP servers after the
        # terminal session.
        catalog = cli_catalog(
            args, settings, workspace, LEGACY, notify=notices, preloaded=pending
        )
    finally:
        ordinary_startup.release(pending)
    try:
        # DE44zd: the profile over the bound catalog (an extension
        # provider's model runs on its extension's provider); DE44zk: the
        # ordinary start's model, none yet for a new session without one.
        models = startup_models(args, selection, workspace, settings, catalog)
        # DE44m: the start's prompt, budget and resources.
        composer = ordinary_startup.start_composer(args, workspace, settings)
        compose = functools.partial(composer, catalog)
        models.composed(compose)
        resource = _resource_line(
            ordinary_resources(workspace, settings, _resource_options_from_args(args))
        )
        if initial is not None:
            hooks = catalog.hooks

            def command(text: str) -> str | None:
                found = None if hooks is None else hooks.command(text)
                # DE44za, DE44zh: the line mode and the editor run ``/mcp``.
                if found is None and catalog.runs_mcp(text):
                    return "mcp"
                return found

            _refuse_initial(initial, resource, command)
    except BaseException:
        catalog.close()
        raise
    agent = catalog.agent
    created = selection.action in ("new", "ephemeral")

    async def open_product(notice: durable_tui.Notice) -> durable_tui.Opened:
        notices.target = notice
        # A first start without a model composes at its first prompt.
        start = models.composed(compose)
        assert models.profile is not None and start is not None
        product = await ordinary_startup.open_selected(
            args,
            selection,
            models.profile,
            start,
            catalog,
            # DE39f: one content-free notice per report.
            report_sink(notice, None if agent is None else agent.registry),
            models.switch,
        )
        return await models.chosen_level(product), None

    name = "in memory" if selection.path is None else selection.path.name
    return durable_tui.TerminalBinding(
        name,
        created,
        workspace,
        open_product,
        store=selection.path,
        resolve=lambda text: resolve_references(text, workspace, notices),
        outer_sessions=True,
        tools=catalog.tools,
        resource=resource,
        start=models.start,
        settings=settings,
        hooks=catalog.hooks,
        renderers=catalog.tool_renderers(),
        mcp=catalog.run_mcp,
        mcp_runs=catalog.runs_mcp,
        models=models,
        # DE44zn: what ``/reload`` re-reads; the catalog (extensions, MCP
        # servers) stays bound.
        reload=functools.partial(reloaded, args, workspace, settings, models, compose),
    ), catalog


def reloaded(
    args: Any,
    workspace: Path,
    settings: Any,
    models: Any,
    compose: Callable[[DurableProviderProfile], OrdinaryStart],
    profile: DurableProviderProfile | None,
) -> Reloaded:
    """``/reload`` on the ordinary durable terminal (DE44zn): the settings
    (and their theme), the resources a typed line resolves, the model
    catalog and its sign-ins read again, and the start composed over them
    for ``profile`` (the session's current one; else the start's), as the
    ordinary ``_reload_configuration_and_resources`` and the models'
    ``catalog_state.refresh``. No start without a model, or when the
    composition refuses: the session keeps its start, and a line says
    why."""
    from .cli import _resource_options_from_args
    from .durable_tui_transfer import Reloaded
    from .ordinary_start import ordinary_resources

    lines: list[str] = []
    profile = profile or models.profile
    settings.reload()
    # The ordinary reload's presentation: the settings' theme wins again,
    # and a settings file that did not load keeps its prior values.
    theme = settings.get_theme()
    if theme:
        os.environ["PIPY_THEME"] = theme
    for scope, detail in settings.load_errors().items():
        lines.append(f"pipy: kept prior {scope} settings ({detail}).")
    resource = _resource_line(
        ordinary_resources(workspace, settings, _resource_options_from_args(args))
    )
    state = models.source._state()
    if state.auth_store is not None:
        state.refresh()
    start = None
    if profile is not None:
        try:
            start = compose(profile)
        except (DurableOrdinaryUnsupported, ValueError) as refused:
            lines.append(f"pipy: keeping the previous start after reload: {refused}")
        else:
            models.start = start
    return Reloaded(start, resource, tuple(lines))


__all__ = ["run_if_durable"]
