"""Which session an ordinary start binds: the session flags asked of the
one selector (``native/session_selection.py``), and the startup picker over
both session kinds.

The routes differ in what they leave to the ordinary resolver:
:func:`select_startup` (terminal, print and JSON) under ``0`` every request
that matches nothing usable, :func:`select_durable_rpc` a ``--session`` that
matches nothing, under either value.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness.native.session_policy import read_durable_default
from pipy_harness.native.session_selection import (
    Selection,
    SessionRequest,
    SessionSelectionRefused,
    select_session,
    session_request,
)
from pipy_harness.native.tui import TerminalUi

if TYPE_CHECKING:
    from pipy_harness.native.session_discovery import SessionCandidate
    from pipy_harness.native.session_tree_commands import SessionListEntry


# Selector refusals the ordinary resolver reports itself under ``0``.
_ORDINARY_REASONS = frozenset({"not_found", "ambiguous", "invalid"})


def _request(args: Any) -> SessionRequest:
    return session_request(
        session=args.session_target,
        fork=args.fork_target,
        session_id=args.session_id,
        continue_recent=bool(args.continue_recent),
        resume=bool(args.resume_picker),
        no_session=bool(args.no_session),
    )


def _confirmation(durable: bool) -> Callable[[SessionCandidate], bool]:
    """The ordinary question before a fork from another workspace. Under
    policy zero a legacy one is left to its own resolver, which asks."""
    from pipy_harness.cli import _confirm_cross_project_fork

    return lambda candidate: (
        (not durable and candidate.kind == "jsonl")
        or _confirm_cross_project_fork(candidate.cwd)
    )


def _durable(selection: Selection) -> Selection | None:
    """``None`` leaves a JSONL tree and no session to the ordinary route."""
    return None if selection.kind in ("jsonl", "none") else selection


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
    request = _request(args)
    try:
        selection = select_session(
            Path(args.cwd),
            request,
            durable=durable,
            sessions_root=sessions_root,
            confirm_fork=_confirmation(durable),
        )
    except SessionSelectionRefused as refused:
        if refused.reason == "not_found" and request.mode == "session":
            return None
        raise
    return _durable(selection)


def select_startup(
    args: Any, sessions_root: Path | None, stdin_is_tty: Callable[[], bool]
) -> Selection | None:
    """The durable selection of an interactive or headless start, else
    ``None``: the ordinary resolver takes legacy rows, and reports under
    ``0`` what it refuses itself. Reads the switch once. ``-r`` on a
    terminal asks the picker."""
    durable = read_durable_default()
    cwd = args.cwd.expanduser().resolve()
    try:
        request = _request(args)
        # The ordinary check (stdin and stdout) and the picker's own stream.
        if request.mode == "resume" and stdin_is_tty() and _stderr_is_tty():
            picked = _pick(cwd, sessions_root)
            if picked is not None:
                chosen = _picked(cwd, picked, durable, sessions_root)
                if chosen.kind != "jsonl":
                    return _durable(chosen)
                # Deliberate legacy choice: the ordinary TUI opens it exactly.
                args.session_target = str(picked.listed.absolute())
                args.picked_native_session_id = picked.session_id
                args.resume_picker = False
                return None
            # Nothing to pick: the selector's non-interactive ``-r``.
        return _durable(
            select_session(
                cwd,
                request,
                durable=durable,
                sessions_root=sessions_root,
                confirm_fork=_confirmation(durable),
            )
        )
    except SessionSelectionRefused as refused:
        if not durable and refused.reason in _ORDINARY_REASONS:
            return None
        raise


def _stderr_is_tty() -> bool:
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError, OSError):
        return False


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


__all__ = ["pick_session", "select_durable_rpc", "select_startup"]
