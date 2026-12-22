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

import asyncio
import functools
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness import durable_line, durable_tui, headless_durable
from pipy_harness.native.session_policy import read_durable_default
from pipy_harness.native.session_selection import (
    Selection,
    SessionSelectionRefused,
    select_session,
    session_request,
)
from pipy_harness.native.tui import TerminalUi
from pipy_harness.product_durable import (
    DurableOrdinaryUnsupported,
    resolve_references,
)

if TYPE_CHECKING:
    from pipy_harness.durable_tui_transfer import Reloaded
    from pipy_harness.native.durable.product_values import DurableProviderProfile
    from pipy_harness.native.resources import WorkspaceResources
    from pipy_harness.native.session_discovery import SessionCandidate
    from pipy_harness.native.session_tree_commands import SessionListEntry
    from pipy_harness.ordinary_catalog import OrdinaryCatalog
    from pipy_harness.product_durable import OrdinaryStart
    from pipy_harness.sdk import DurableProductSession

_NEXT = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
FAILURE = "pipy: durable session unavailable: {}\n"

# Selector refusals the ordinary resolver reports itself under ``0``.
_ORDINARY_REASONS = frozenset({"not_found", "ambiguous", "invalid"})


def _refuse(capability: str, action: str) -> DurableOrdinaryUnsupported:
    return DurableOrdinaryUnsupported(capability, f"{action}, {_NEXT}")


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
    durable = read_durable_default()
    selection = select_startup(args, durable, sessions_root, stdin_is_tty)
    if selection is None or selection.kind in ("jsonl", "none"):
        return None
    workspace = selection.workspace
    if not workspace.is_dir():
        raise ValueError(f"cwd is not a directory: {workspace}")
    workspace = workspace.resolve()
    # DE44w: the ordinary startup check of an explicit input runtime, on
    # the selected session's workspace, before any session write.
    headless_durable._check_input_runtime(args, workspace)
    headless_durable._check_tool_budget(args)
    _check_workflow_record(args)
    if getattr(args, "verbose_startup", False):
        # DE44h: the durable terminal draws its session line, not the
        # ordinary startup chrome the flag forces.
        print(
            "pipy: --verbose has no effect in a durable session (no startup "
            f"chrome); {_NEXT}",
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
        raise _refuse(
            "workflow_record",
            f"omit {', '.join(given)} (a durable session writes no "
            "pipy-session workflow record)",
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
        raise _refuse(
            "commands",
            "send the text without a leading '/' (only extension, skill, "
            "prompt-template and custom commands, /compact, /tree and the "
            "session commands run in the durable session)",
        )


def _stderr_is_tty() -> bool:
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def select_startup(
    args: Any,
    durable: bool,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> Selection | None:
    """Select for an interactive or headless start, handing legacy rows to the ordinary resolver."""
    from pipy_harness.cli import _confirm_cross_project_fork

    def confirm(candidate: SessionCandidate) -> bool:
        # Legacy under policy zero is confirmed by its own resolver.
        return (
            not durable and candidate.kind == "jsonl"
        ) or _confirm_cross_project_fork(candidate.cwd)

    cwd = args.cwd.expanduser().resolve()
    try:
        request = session_request(
            session=args.session_target,
            fork=args.fork_target,
            session_id=args.session_id,
            continue_recent=bool(args.continue_recent),
            resume=bool(args.resume_picker),
            no_session=bool(args.no_session),
        )
        # The ordinary check (stdin and stdout) and the picker's own stream.
        if request.mode == "resume" and stdin_is_tty() and _stderr_is_tty():
            picked = _pick(cwd, sessions_root)
            if picked is not None:
                chosen = _picked(cwd, picked, durable, sessions_root)
                if chosen.kind != "jsonl":
                    return chosen
                # Deliberate legacy choice: the ordinary TUI opens it exactly.
                args.session_target = str(picked.listed.absolute())
                args.picked_native_session_id = picked.session_id
                args.resume_picker = False
                return None
            # Nothing to pick: the selector's non-interactive ``-r``.
        return select_session(
            cwd,
            request,
            durable=durable,
            sessions_root=sessions_root,
            confirm_fork=confirm,
        )
    except SessionSelectionRefused as refused:
        if not durable and refused.reason in _ORDINARY_REASONS:
            return None
        raise


def _pick(cwd: Path, sessions_root: Path | None) -> SessionCandidate | None:
    """The candidate of the chosen row, or ``None`` when there is nothing to
    pick. A cancelled picker ends the start like the ordinary one
    ("aborted", status 0)."""
    from pipy_harness.native.session_discovery import (
        DiscoveryBusy,
        discover_all_sessions,
        discover_sessions,
    )
    from pipy_harness.native.session_tree import (
        default_native_session_dir,
        native_sessions_root,
    )
    from pipy_harness.native.session_tree_commands import StartupSessionAborted
    from pipy_harness.native.session_workspace import in_colliding_workspace

    bucket = default_native_session_dir(cwd, sessions_root=sessions_root)
    root = native_sessions_root(session_dir=sessions_root)
    try:
        # The project tab reads this workspace's bucket as ``-c`` does; the
        # all tab is the global scan. Discovery tells a missing directory
        # from an unreadable one.
        here = [
            c
            for c in discover_sessions(bucket)
            if not in_colliding_workspace(c.cwd, cwd)
        ]
        everywhere = discover_all_sessions(root, first=bucket)
    except DiscoveryBusy as busy:
        # The refusal ``-c`` gives for the same condition.
        raise SessionSelectionRefused(busy.reason, str(busy)) from None
    # A candidate that only refuses (a damaged route) is not offered.
    here = [c for c in here if c.recovery is None]
    everywhere = [c for c in everywhere if c.recovery is None]
    if not here and not everywhere:
        return None
    rows: dict[Path, SessionCandidate] = {}
    for candidate in here + everywhere:
        shown = rows.setdefault(candidate.listed, candidate)
        if _binding_of(shown) != _binding_of(candidate):
            # The scans saw one path bound two ways (a migration activated
            # or reversed between them): a row there would be ambiguous.
            raise SessionSelectionRefused(
                "stale",
                # No path in the message: a file name is not terminal-safe.
                "sessions changed while listing; run -r again",
            )
    chosen = pick_session(
        [_row(c) for c in here], [_row(c) for c in everywhere], str(cwd), rows
    )
    if chosen is None:
        raise StartupSessionAborted("")
    return rows[chosen]


def _binding_of(candidate: SessionCandidate) -> tuple[object, ...]:
    return candidate.session_id, candidate.kind, candidate.generation


def _picked(
    cwd: Path,
    picked: SessionCandidate,
    durable: bool,
    sessions_root: Path | None,
) -> Selection:
    """The selection of the picked row, asked again now by its exact path
    and displayed identity. It must still be bound as the row was shown
    (kind and route generation): a session migrated, reversed or replaced
    since the scan refuses ``stale`` instead of opening something else."""
    chosen = select_session(
        cwd,
        session_request(
            session=str(picked.listed.absolute()), expected_id=picked.session_id
        ),
        durable=durable,
        sessions_root=sessions_root,
    )
    if (chosen.kind, chosen.generation) != (picked.kind, picked.generation):
        raise SessionSelectionRefused(
            "stale", "the chosen session changed since it was listed; run -r again"
        )
    return chosen


def _row(candidate: SessionCandidate) -> SessionListEntry:
    from pipy_harness.native.session_tree_commands import SessionListEntry

    return SessionListEntry(
        path=candidate.listed,
        session_id=candidate.session_id,
        name=candidate.name,
        message_count=candidate.message_count,
        cwd=candidate.cwd,
        mtime=candidate.rank,
    )


def pick_session(
    project: list[SessionListEntry],
    everything: list[SessionListEntry],
    cwd: str,
    candidates: dict[Path, SessionCandidate],
) -> Path | None:
    """Run the two-kind picker, binding edits to their displayed identity."""
    from dataclasses import replace

    from .native.session_picker_actions import edit_candidate
    from .native.session_tree import NativeSessionTree

    def rename(path: Path, name: str) -> None:
        edit_candidate(candidates[path], name)
        candidates[path] = replace(
            candidates[path],
            name=name.strip()[: NativeSessionTree.MAX_NAME_LENGTH] or None,
        )

    def delete(path: Path) -> tuple[bool, str]:
        try:
            edit_candidate(candidates[path], None)
        except (ValueError, OSError):
            return False, "Session changed or is in use"
        return True, "Deleted session"

    # stderr, which the startup check also requires to be a terminal:
    # stdout stays the headless run's result stream (``--mode json -r``).
    ui = TerminalUi(input_stream=sys.stdin, terminal_stream=sys.stderr, cwd=Path(cwd))
    try:
        return ui.components.modals.run_session_picker(
            project_sessions=project,
            all_sessions=everything,
            current_path=None,
            on_rename=rename,
            on_delete=delete,
        )
    finally:
        ui.components.screen.close()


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
            # A reference's line carries the ordinary prefix already (DE44t).
            prefixed = line if line.startswith("pipy: ") else f"pipy: {line}"
            sys.stderr.write(f"{prefixed}\n")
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
    from pipy_harness.durable_product_api import (
        ToolCatalogNotBound,
        create_memory_product_session,
        open_reporting_product_session,
    )
    from pipy_harness.native.automation.durable_args import DurableCLIError
    from pipy_harness.native.durable.report_lines import report_sink

    from .cli import _resource_options_from_args
    from .durable_tui_models import startup_models
    from .native.session_children import publish_startup
    from .ordinary_catalog import cli_catalog
    from .ordinary_session_transition import configured, named
    from .product_durable import ordinary_resources

    # DE44u: the ordinary startup's trust, on the terminal (its question
    # and the ``project_trust`` hooks' UI) before the durable terminal
    # paints; the catalog finalizes the extensions the hooks ran in.
    settings, pending = headless_durable._settings(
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
            args, settings, workspace, _NEXT, notify=notices, preloaded=pending
        )
    finally:
        headless_durable.release(pending)
    try:
        # DE44zd: the profile over the bound catalog (an extension
        # provider's model runs on its extension's provider); DE44zk: the
        # ordinary start's model, none yet for a new session without one.
        models = startup_models(args, selection, workspace, settings, catalog)
        # DE44m: the start's prompt, budget and resources.
        composer = headless_durable.start_composer(args, workspace, settings)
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
    tools, agent = catalog.tools, catalog.agent
    created = selection.action in ("new", "ephemeral")

    async def open_product(notice: durable_tui.Notice) -> durable_tui.Opened:
        notices.target = notice
        # A first start without a model composes at its first prompt.
        start = models.composed(compose)
        assert models.profile is not None and start is not None
        product = await _opened(notice, models.profile, start)
        return await models.chosen_level(product), None

    async def _opened(
        notice: durable_tui.Notice,
        profile: DurableProviderProfile,
        start: OrdinaryStart,
    ) -> DurableProductSession:
        # DE39f: one content-free notice per report.
        on_report = report_sink(notice, None if agent is None else agent.registry)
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
            return await named(memory, args.session_name)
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
                switch_model=models.switch,
                history_agent=catalog.history_agent,
            )
        except ToolCatalogNotBound:
            # A store bound with other tools, or with tools but without the
            # ordinary stops (the explicit SDK's).
            raise DurableCLIError("tools", exit_code=1) from None
        # The start's prompt and budget, before any admission (DE44m).
        await configured(product, start)
        return await named(
            product, args.session_name if selection.action == "open" else None
        )

    name = "in memory" if selection.path is None else selection.path.name
    return durable_tui.TerminalBinding(
        name,
        created,
        workspace,
        open_product,
        store=selection.path,
        resolve=lambda text: resolve_references(text, workspace, notices),
        outer_sessions=True,
        tools=tools,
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
    from .product_durable import ordinary_resources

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


__all__ = ["pick_session", "run_if_durable"]
