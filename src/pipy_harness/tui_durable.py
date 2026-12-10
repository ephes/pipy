"""The plain interactive ``pipy`` under the durable session policy (DE44f).

An interactive start reads ``PIPY_DURABLE_DEFAULT`` once and asks the DE44a
selector (``select_session``) which session it binds, before any host,
executor or session file exists:

* a SQLite selection (a new session under ``1``, or an existing durable
  store under either value) and Memory (``--no-session`` under ``1``) are
  driven by the DE42 durable terminal session (``durable_tui``) on DE44c's
  binding (the built-in tools under the ordinary tool stops, DE44i; no
  extensions): committed rows, the resumed
  unfinished run, Escape, ``/compact`` and ``/tree``; ``/fork`` and
  ``/clone`` show a notice (an ordinary fork makes a new session file, which
  waits for the DE44a2 child builder);
* a JSONL selection and no session return ``None``: the ordinary TUI runs
  unchanged.

``-r`` on a terminal under ``1`` opens one picker over both session kinds
(discovery candidates of this workspace and of all workspaces); a picked
store is opened here, a picked legacy tree is handed to the ordinary TUI as
an exact ``--session`` choice. Under ``0`` the ordinary picker stays.

What the binding cannot keep refuses by name before any session write
(:class:`DurableOrdinaryUnsupported`, status 2): a terminal is required,
another tool selection than the built-ins or ``--no-tools`` and a
``--tool-budget`` other than 50 (DE44i), extensions (``-ne``), skill,
prompt-template
and theme flags, ``--input-runtime``, ``--api-key``, ``--name``, forks and
foreign copies, prompt flags when continuing a store, and a positional
prompt that is a command or ``!`` line or holds a file reference. A typed
prompt that needs file references shows a notice and is not sent. Limits are
listed in the DE44 work order.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness import durable_tui, headless_durable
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
    refuse_unbound_text,
    unbound_input,
)

if TYPE_CHECKING:
    from pipy_harness.native.durable.product_values import DurableProviderProfile
    from pipy_harness.native.durable.tool_execution import ToolRegistration
    from pipy_harness.native.session_discovery import SessionCandidate
    from pipy_harness.native.session_tree_commands import SessionListEntry

_NEXT = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
FAILURE = "pipy: durable session unavailable: {}\n"
FILE_REFERENCES = (
    "File references (@path, @image:) are not available in this durable "
    "session yet; include the file's text instead. Nothing was sent."
)

# Selector refusals the ordinary resolver reports itself under ``0``.
_ORDINARY_REASONS = frozenset({"not_found", "ambiguous", "aborted", "invalid"})


def _refuse(capability: str, action: str) -> DurableOrdinaryUnsupported:
    return DurableOrdinaryUnsupported(capability, f"{action}, {_NEXT}")


def _terminal() -> bool:
    """Whether the durable TUI can paint here (stdin and stderr are a
    terminal); tests replace it."""
    return TerminalUi.is_supported(sys.stdin, sys.stderr)


def run_if_durable(
    args: Any, sessions_root: Path | None, *, stdin_is_tty: Callable[[], bool]
) -> int | None:
    """Drive an interactive start on the durable product, or ``None`` for
    the ordinary TUI. Raises ``ValueError`` (status 2) for every refusal
    before any session write."""
    durable = read_durable_default()
    selection = _select(args, durable, sessions_root, stdin_is_tty)
    if selection is None or selection.kind in ("jsonl", "none"):
        return None
    if not _terminal():
        raise _refuse(
            "terminal",
            "run it on a terminal, or pass the prompt with -p (the durable "
            "session has no line-mode REPL)",
        )
    if selection.action == "fork":
        raise _refuse(
            "fork", "it waits for the DE44a2 child builder; continue the source"
        )
    headless_durable._refuse_unbound_flags(args)
    _refuse_terminal_flags(args)
    if selection.action == "open":
        headless_durable._refuse_prompt_flags(args)
    headless_durable._check_tool_budget(args)
    workspace = selection.workspace
    if not workspace.is_dir():
        raise ValueError(f"cwd is not a directory: {workspace}")
    workspace = workspace.resolve()
    initial = None if args.prompt is None else str(args.prompt)
    if initial is not None:
        _refuse_initial(initial)
    binding = _binding(args, selection, workspace)
    return durable_tui.run_terminal(binding, initial=initial, failure=FAILURE)


def _refuse_terminal_flags(args: Any) -> None:
    """Flags the ordinary TUI honours that the durable session cannot."""
    if args.skills or args.prompt_templates or args.themes:
        raise _refuse(
            "resources",
            "omit --skill, --prompt-template and --theme (skills, prompt "
            "templates and themes are not loaded by the durable session)",
        )
    if args.input_runtime != "auto":
        # ``auto`` (the default) selects the terminal editor here.
        raise _refuse(
            "input_runtime",
            "omit --input-runtime or pass auto (the durable session always "
            "uses the terminal editor)",
        )


def _refuse_initial(text: str) -> None:
    """The positional prompt is dispatched as a typed line, which strips
    it to recognise commands and ``!`` lines: refuse those by the same
    rule, and file references, before any store exists."""
    stripped = text.strip()
    if stripped.startswith("!"):
        raise _refuse(
            "commands",
            "send the text without a leading '!' (shell lines are not run by "
            "the durable session)",
        )
    refuse_unbound_text(stripped, _NEXT)
    refuse_unbound_text(text, _NEXT)


def _select(
    args: Any,
    durable: bool,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> Selection | None:
    """The selector's choice; ``None`` where the ordinary TUI decides
    (under ``0``: its picker and the refusals it reports itself; a legacy
    tree picked here, handed over as ``--session``)."""
    foreign: list[object] = []

    def decline(candidate: object) -> bool:
        foreign.append(candidate)
        return False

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
        if request.mode == "resume" and stdin_is_tty():
            if not durable:
                return None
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
            confirm_fork=decline,
        )
    except SessionSelectionRefused as refused:
        if foreign and (durable or getattr(foreign[0], "kind", "") != "jsonl"):
            raise _refuse(
                "fork",
                "open the session in its own workspace (copying it here "
                "waits for the DE44a2 child builder)",
            ) from None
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

    bucket = default_native_session_dir(cwd, sessions_root=sessions_root)
    root = native_sessions_root(session_dir=sessions_root)
    try:
        # The project tab reads this workspace's bucket as ``-c`` does; the
        # all tab is the global scan. Discovery tells a missing directory
        # from an unreadable one.
        here = discover_sessions(bucket)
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
        [_row(c) for c in here], [_row(c) for c in everywhere], str(cwd)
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
    project: list[SessionListEntry], everything: list[SessionListEntry], cwd: str
) -> Path | None:
    """The ordinary ``-r`` picker over discovery rows of both kinds; the
    listed path of the chosen row, or ``None`` when cancelled. Rename and
    delete refuse here (DE44a2 owns them for both kinds)."""

    def rename(_path: Path, _name: str) -> None:
        raise ValueError("renaming waits for DE44a2 in the durable picker")

    def delete(_path: Path) -> tuple[bool, str]:
        return False, "deleting waits for DE44a2 in the durable picker"

    ui = TerminalUi(input_stream=sys.stdin, terminal_stream=sys.stdout, cwd=Path(cwd))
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


def _admit(text: str) -> str | None:
    """A typed prompt the binding cannot read as the ordinary TUI does.
    Commands never get here: the terminal session handles ``/`` lines."""
    return FILE_REFERENCES if unbound_input(text) == "file_references" else None


def _binding(
    args: Any, selection: Selection, workspace: Path
) -> durable_tui.TerminalBinding:
    from pipy_harness.durable_product_api import (
        ToolCatalogNotBound,
        create_memory_product_session,
        open_reporting_product_session,
    )
    from pipy_harness.native.automation.durable_args import DurableCLIError
    from pipy_harness.native.durable.report_lines import report_sink

    settings = headless_durable._settings(args, workspace)
    profile = headless_durable.headless_profile(args, workspace, settings)
    # DE44i: the built-in tools (``--no-tools``: none) under stored stops.
    tools = headless_durable.bound_tools(args, settings)
    created = selection.action in ("new", "ephemeral")

    async def open_product(notice: durable_tui.Notice) -> durable_tui.Opened:
        # DE39f: one content-free notice per report.
        on_report = report_sink(notice)
        if selection.kind == "memory":
            # Composed only for a new session: an existing store keeps the
            # request template it was created with.
            prompt = headless_durable._system_prompt(
                args, workspace, profile, settings, tools
            )
            memory = await create_memory_product_session(
                workspace=workspace,
                profile=profile,
                tools=tools,
                system_prompt=prompt,
                on_report=on_report,
                tool_stops=True,
            )
            return memory, None
        assert selection.path is not None
        binding = selection.binding
        if selection.action == "new":
            prompt = headless_durable._system_prompt(
                args, workspace, profile, settings, tools
            )
            await asyncio.to_thread(
                _create_store, selection, workspace, profile, prompt, tools
            )
            binding = (selection.session_id, None)
        try:
            product = await open_reporting_product_session(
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
        return product, None

    name = "in memory" if selection.path is None else selection.path.name
    return durable_tui.TerminalBinding(
        name,
        created,
        workspace,
        open_product,
        store=selection.path,
        admit=_admit,
        forks=False,
    )


def _create_store(
    selection: Selection,
    workspace: Path,
    profile: DurableProviderProfile,
    prompt: str,
    tools: dict[str, ToolRegistration] | None,
) -> None:
    """Publish the born-durable store with the ordinary request template
    and tool stops."""
    from pipy_harness.native.session_discovery import create_session_store

    assert selection.session_id is not None and selection.path is not None
    create_session_store(
        selection.bucket,
        selection.session_id,
        workspace=workspace,
        profile=profile,
        path=selection.path,
        tools=tools,
        system_prompt=prompt,
        tool_stops=True,
    )


__all__ = ["pick_session", "run_if_durable"]
