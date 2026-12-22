"""Pure helpers for the native session-tree product commands.

These back ``/tree``, ``/session``, ``/resume``, ``/fork``, and ``/clone`` with
loop- and TTY-independent logic: Pi ``/tree`` selection semantics, tree
rendering, filter modes, entry-reference resolution, and safe status
formatting. The REPL loop and the interactive TUI selector both call into here
so captured-stream and live-TTY paths share identical behavior.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentMessage,
    AgentStopReason,
    AgentSystemMessage,
    AgentToolResultMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.session_search import (
    SessionSearchFields,
    match_session,
    parse_search_query,
)
from pipy_harness.native.session_tree import (
    BranchSummaryEntry,
    CompactionEntry,
    CustomMessageEntry,
    MessageEntry,
    ModelChangeEntry,
    NativeSessionTree,
    SessionEntry,
    SessionInfoEntry,
    SessionTreeNode,
    ThinkingLevelChangeEntry,
    _UnresolvedToolResultMessage,
    default_native_session_dir,
    list_session_dirs,
    list_session_files,
    native_sessions_root,
)
from pipy_harness.native.session_workspace import (
    encode_cwd_dir_name,
    in_colliding_workspace,
)
from pipy_harness.native.session_writer_fence import (
    LegacyWriterBusy,
    guard_replacement,
)

FILTER_MODES = ("default", "no-tools", "user-only", "labeled-only", "all")


# ---------------------------------------------------------------------------
# Selection semantics
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TreeCommandOutcome:
    """Result of handling a ``/tree`` command.

    ``prefill`` is text to rehydrate into the next prompt (user-message
    selection); ``filter_mode`` is a new active ``/tree`` filter to remember.
    Both are ``None`` when unchanged.
    """

    prefill: str | None = None
    filter_mode: str | None = None


@dataclass(frozen=True, slots=True)
class TreeSelectionResult:
    """Outcome of selecting an entry in ``/tree``.

    ``editor_text`` is the text to put back into the editor (user/custom-message
    selection) or ``None`` (non-user selection leaves the editor empty).
    ``is_user_selection`` distinguishes the two branches. ``is_noop`` is true
    when the selected entry is already the current leaf.
    """

    editor_text: str | None
    is_user_selection: bool
    is_noop: bool


@dataclass(frozen=True, slots=True)
class BranchSummarySelectionResult:
    """Owner result for one conditionally published branch summary."""

    accepted: bool
    stale: bool = False
    handled: bool = True


def _is_user_message_entry(entry: SessionEntry) -> bool:
    return isinstance(entry, MessageEntry) and isinstance(
        entry.message, AgentUserMessage
    )


def apply_tree_selection(
    tree: NativeSessionTree, target_id: str
) -> TreeSelectionResult:
    """Apply Pi ``/tree`` selection semantics to ``tree`` in place.

    Selecting the current leaf is a no-op. Selecting a user message (or a
    custom message with text) sets the leaf to that entry's parent and returns
    the text for the editor, so submitting creates an alternative branch.
    Selecting any other entry sets the leaf to that entry with an empty editor,
    so the next prompt continues from that point.
    """

    entry = tree.get_entry(target_id)
    if entry is None:
        raise KeyError(f"entry {target_id} not found")

    if entry.id == tree.get_leaf_id():
        return TreeSelectionResult(
            editor_text=None, is_user_selection=False, is_noop=True
        )

    if _is_user_message_entry(entry):
        assert isinstance(entry, MessageEntry)
        assert isinstance(entry.message, AgentUserMessage)
        tree.set_leaf(entry.parent_id)
        return TreeSelectionResult(
            editor_text=entry.message.content.value,
            is_user_selection=True,
            is_noop=False,
        )

    if isinstance(entry, CustomMessageEntry) and entry.content:
        tree.set_leaf(entry.parent_id)
        return TreeSelectionResult(
            editor_text=entry.content, is_user_selection=True, is_noop=False
        )

    tree.set_leaf(entry.id)
    return TreeSelectionResult(editor_text=None, is_user_selection=False, is_noop=False)


def branch_summary_attach_parent(tree: NativeSessionTree, target_id: str) -> str | None:
    """Where a branch summary attaches when selecting ``target_id``.

    For a user/custom-message selection the summary attaches to that entry's
    parent (the selected text goes back into the editor). For any other entry
    it attaches to the selected entry. For a root user message it attaches at
    the root (``None``).
    """

    entry = tree.get_entry(target_id)
    if entry is None:
        raise KeyError(f"entry {target_id} not found")
    if _is_user_message_entry(entry) or (
        isinstance(entry, CustomMessageEntry) and bool(entry.content)
    ):
        return entry.parent_id
    return entry.id


def abandoned_branch_messages(
    tree: NativeSessionTree, old_leaf_id: str | None, attach_parent_id: str | None
) -> list[AgentMessage]:
    """Messages on the old branch that are not retained on the new branch.

    Collects the abandoned path from the old leaf back to the common ancestor
    with the target attachment point, returning their provider-visible
    messages (oldest first).
    """

    if old_leaf_id is None:
        return []
    # attach_parent_id is None means the summary attaches at the root, so the
    # retained branch is empty. (get_branch(None) would otherwise fall back to
    # the current leaf.)
    keep_ids = (
        set()
        if attach_parent_id is None
        else {e.id for e in tree.get_branch(attach_parent_id)}
    )
    abandoned_entries = [
        e for e in tree.get_branch(old_leaf_id) if e.id not in keep_ids
    ]
    messages = []
    for entry in abandoned_entries:
        if isinstance(entry, MessageEntry) and isinstance(
            entry.message,
            (AgentUserMessage, AgentAssistantMessage, AgentToolResultMessage),
        ):
            messages.append(entry.message)
        elif isinstance(entry, CustomMessageEntry) and entry.content:
            messages.append(AgentUserMessage(content=ProductContent(entry.content)))
    return messages


# ---------------------------------------------------------------------------
# Product command adapter
# ---------------------------------------------------------------------------


def handle_tree_command(
    argument: str,
    *,
    session_tree: NativeSessionTree,
    filter_mode: str,
    rebuild_messages: Callable[[], None],
    diagnostic: Callable[[str], None],
    branch_summary_selection: Callable[
        [SessionEntry, str], BranchSummarySelectionResult
    ]
    | None = None,
    interactive_selector: Callable[[], TreeCommandOutcome] | None = None,
) -> TreeCommandOutcome:
    """Handle ``/tree`` independently of the REPL loop and terminal UI.

    A composition root may supply ``interactive_selector`` for bare ``/tree``;
    otherwise bare invocation renders the captured-stream tree and help text.
    """

    parts = argument.split(maxsplit=1)
    if not parts:
        if interactive_selector is not None:
            return interactive_selector()
        return _show_tree(session_tree, filter_mode, diagnostic)

    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub == "select":
        return _handle_tree_select(
            rest,
            session_tree=session_tree,
            filter_mode=filter_mode,
            rebuild_messages=rebuild_messages,
            diagnostic=diagnostic,
            branch_summary_selection=branch_summary_selection,
        )
    if sub == "label":
        return _handle_tree_label(
            rest,
            session_tree=session_tree,
            filter_mode=filter_mode,
            diagnostic=diagnostic,
        )
    if sub == "filter":
        return _handle_tree_filter(rest, diagnostic)
    diagnostic(f"pipy: unknown /tree subcommand {sub!r}; use select, label, or filter.")
    return TreeCommandOutcome()


def _show_tree(
    session_tree: NativeSessionTree,
    filter_mode: str,
    diagnostic: Callable[[str], None],
) -> TreeCommandOutcome:
    for line in render_tree_lines(session_tree, filter_mode=filter_mode):
        diagnostic(line)
    diagnostic(
        "pipy: use '/tree select <n|id>' to move, "
        "'/tree label <n|id> [text]' to (un)label, "
        "'/tree filter <mode>' to filter."
    )
    return TreeCommandOutcome()


def _handle_tree_select(
    argument: str,
    *,
    session_tree: NativeSessionTree,
    filter_mode: str,
    rebuild_messages: Callable[[], None],
    diagnostic: Callable[[str], None],
    branch_summary_selection: Callable[
        [SessionEntry, str], BranchSummarySelectionResult
    ]
    | None,
) -> TreeCommandOutcome:
    select_tokens = argument.split()
    ref = select_tokens[0] if select_tokens else ""
    entry = resolve_entry_ref(session_tree, ref, filter_mode=filter_mode)
    if entry is None:
        diagnostic(f"pipy: no tree entry matched {ref!r}.")
        return TreeCommandOutcome()

    directive = _summarize_directive(select_tokens[1:])
    if directive is not None and branch_summary_selection is not None:
        outcome = _select_with_branch_summary(
            entry=entry,
            directive=directive,
            branch_summary_selection=branch_summary_selection,
            diagnostic=diagnostic,
        )
        if outcome is not None:
            return outcome
    return _apply_resolved_tree_selection(
        session_tree, entry, rebuild_messages, diagnostic
    )


def _summarize_directive(tokens: list[str]) -> str | None:
    directive: str | None = None
    for token in tokens:
        if token == "summarize" or token.startswith("summarize:"):
            directive = token
    return directive


def _select_with_branch_summary(
    *,
    entry: SessionEntry,
    directive: str,
    branch_summary_selection: Callable[
        [SessionEntry, str], BranchSummarySelectionResult
    ],
    diagnostic: Callable[[str], None],
) -> TreeCommandOutcome | None:
    """Ask the session owner to conditionally summarize and switch branches."""

    result = branch_summary_selection(entry, directive)
    if not result.handled:
        return None
    if not result.accepted:
        if result.stale:
            diagnostic("pipy: branch summary refused; context changed.")
            return TreeCommandOutcome()
        diagnostic("pipy: branch summary cancelled; tree and leaf unchanged.")
        return TreeCommandOutcome()
    editor_text = _selected_user_message_text(entry)
    diagnostic("pipy: recorded branch summary and switched branches.")
    return TreeCommandOutcome(prefill=editor_text)


def _selected_user_message_text(entry: SessionEntry) -> str | None:
    if isinstance(entry, MessageEntry) and isinstance(entry.message, AgentUserMessage):
        return entry.message.content.value
    return None


def _apply_resolved_tree_selection(
    session_tree: NativeSessionTree,
    entry: SessionEntry,
    rebuild_messages: Callable[[], None],
    diagnostic: Callable[[str], None],
) -> TreeCommandOutcome:
    selection = apply_tree_selection(session_tree, entry.id)
    rebuild_messages()
    if selection.is_noop:
        diagnostic("pipy: already at the selected point (no change).")
        return TreeCommandOutcome()
    if selection.is_user_selection:
        diagnostic("pipy: selected user message; rehydrating editor for a new branch.")
        return TreeCommandOutcome(prefill=selection.editor_text)
    diagnostic(f"pipy: continuing from entry {sanitize_label_text(entry.id[:8])}.")
    return TreeCommandOutcome()


def _handle_tree_label(
    argument: str,
    *,
    session_tree: NativeSessionTree,
    filter_mode: str,
    diagnostic: Callable[[str], None],
) -> TreeCommandOutcome:
    label_parts = argument.split(maxsplit=1)
    if not label_parts:
        diagnostic("pipy: usage: /tree label <n|id> [text]")
        return TreeCommandOutcome()
    entry = resolve_entry_ref(session_tree, label_parts[0], filter_mode=filter_mode)
    if entry is None:
        diagnostic(f"pipy: no tree entry matched {label_parts[0]!r}.")
        return TreeCommandOutcome()
    label_text = label_parts[1].strip() if len(label_parts) > 1 else ""
    session_tree.append_label_change(entry.id, label_text or None)
    diagnostic(_label_diagnostic(entry, label_text))
    return TreeCommandOutcome()


def _label_diagnostic(entry: SessionEntry, label_text: str) -> str:
    entry_id = sanitize_label_text(entry.id[:8])
    if label_text:
        return f"pipy: labeled {entry_id} {label_text!r}."
    return f"pipy: cleared label on {entry_id}."


def _handle_tree_filter(
    argument: str, diagnostic: Callable[[str], None]
) -> TreeCommandOutcome:
    mode = argument.lower()
    if mode not in FILTER_MODES:
        diagnostic("pipy: filter must be one of " + ", ".join(FILTER_MODES))
        return TreeCommandOutcome()
    diagnostic(f"pipy: /tree filter set to {mode}.")
    return TreeCommandOutcome(filter_mode=mode)


# ---------------------------------------------------------------------------
# Filtering + traversal
# ---------------------------------------------------------------------------


def _dfs_entries(tree: NativeSessionTree) -> list[tuple[SessionEntry, int]]:
    """Return (entry, depth) pairs in tree pre-order."""

    result: list[tuple[SessionEntry, int]] = []

    def walk(node: SessionTreeNode, depth: int) -> None:
        result.append((node.entry, depth))
        for child in node.children:
            walk(child, depth + 1)

    for root in tree.get_tree():
        walk(root, 0)
    return result


def _entry_passes_filter(
    tree: NativeSessionTree, entry: SessionEntry, filter_mode: str
) -> bool:
    if filter_mode == "all":
        return True
    if filter_mode == "labeled-only":
        return tree.get_label(entry.id) is not None
    if filter_mode == "user-only":
        return _is_user_message_entry(entry) or (
            isinstance(entry, CustomMessageEntry) and bool(entry.content)
        )
    # default + no-tools: show conversation-relevant entries, hide bookkeeping.
    if isinstance(
        entry,
        (ModelChangeEntry, ThinkingLevelChangeEntry, SessionInfoEntry),
    ):
        return False
    if isinstance(entry, MessageEntry) and isinstance(
        entry.message, (AgentToolResultMessage, _UnresolvedToolResultMessage)
    ):
        return filter_mode != "no-tools"
    return True


def visible_tree_entries(
    tree: NativeSessionTree, *, filter_mode: str = "default"
) -> list[SessionEntry]:
    return [
        entry
        for entry, _depth in _dfs_entries(tree)
        if _entry_passes_filter(tree, entry, filter_mode)
    ]


# ---------------------------------------------------------------------------
# Reference resolution
# ---------------------------------------------------------------------------


def resolve_entry_ref(
    tree: NativeSessionTree, ref: str, *, filter_mode: str = "default"
) -> SessionEntry | None:
    """Resolve a 1-based visible index or an entry-id (prefix) to an entry."""

    ref = ref.strip()
    if not ref:
        return None
    # A small in-range number is a 1-based visible index; larger all-digit
    # strings (or ones that fall outside the range) are treated as id prefixes,
    # since entry ids are uuid slices that can be all digits.
    if ref.isdigit():
        visible = visible_tree_entries(tree, filter_mode=filter_mode)
        value = int(ref)
        if 1 <= value <= len(visible):
            return visible[value - 1]
    entry = tree.get_entry(ref)
    if entry is not None:
        return entry
    matches = [e for e in tree.get_entries() if e.id.startswith(ref)]
    if len(matches) == 1:
        return matches[0]
    return None


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def entry_preview(tree: NativeSessionTree, entry: SessionEntry) -> str:
    """One-line display preview of a tree entry, safe for terminal rendering.

    Previews embed user-controlled message content, labels, and names from a
    (possibly externally-written) session file, so the result is sanitized
    against terminal escape injection.
    """

    return sanitize_label_text(_entry_preview(tree, entry))


def _entry_preview(tree: NativeSessionTree, entry: SessionEntry) -> str:
    label = tree.get_label(entry.id)
    label_prefix = f"[{label}] " if label else ""
    if isinstance(entry, MessageEntry):
        preview = _message_entry_preview(entry)
    else:
        preview = _metadata_entry_preview(entry)
    return f"{label_prefix}{preview}"


def _message_entry_preview(entry: MessageEntry) -> str:
    message = entry.message
    if isinstance(message, AgentSystemMessage):
        return "[system]"  # Pi tree-selector: role-only, like other roles
    if isinstance(message, AgentUserMessage):
        return f"user: {_truncate(message.content.value)}"
    if isinstance(message, AgentAssistantMessage):
        return f"assistant: {_assistant_preview(message)}"
    if isinstance(message, AgentToolResultMessage):
        return f"tool: {_truncate(message.content.value)}"
    if isinstance(message, _UnresolvedToolResultMessage):
        return f"tool: {_truncate(message.content)}"
    return entry.type


def _assistant_preview(message: AgentAssistantMessage) -> str:
    # Pi tree-selector: a stopped turn without text shows `(aborted)` or
    # its error message.
    if message.content.value:
        return _truncate(message.content.value)
    if message.stop_reason is AgentStopReason.ABORTED:
        return "(aborted)"
    if message.error_message:
        return _truncate(message.error_message, 80)
    if message.stop_reason is not None:
        return "(no content)"
    return "(tool call)"


def _metadata_entry_preview(entry: SessionEntry) -> str:
    if isinstance(entry, BranchSummaryEntry):
        return f"branch-summary: {_truncate(entry.summary)}"
    if isinstance(entry, CompactionEntry):
        return f"compaction: {_truncate(entry.summary)}"
    if isinstance(entry, CustomMessageEntry):
        return f"custom: {_truncate(entry.content)}"
    if isinstance(entry, ModelChangeEntry):
        return f"model: {entry.provider}/{entry.model_id}"
    if isinstance(entry, SessionInfoEntry):
        return f"name: {entry.name}"
    return entry.type


def _truncate(text: str, limit: int = 60) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def render_tree_lines(
    tree: NativeSessionTree,
    *,
    filter_mode: str = "default",
    selected_id: str | None = None,
) -> list[str]:
    """Render the session tree as ASCII lines.

    Entries on the active leaf path are marked with ``*``; the selected entry
    (when given) is marked with ``>``. Index numbers match
    :func:`visible_tree_entries` for the same filter mode.
    """

    active_path = {e.id for e in tree.get_branch()}
    visible_ids = {e.id for e in visible_tree_entries(tree, filter_mode=filter_mode)}
    lines: list[str] = []
    index = 0
    for entry, depth in _dfs_entries(tree):
        if entry.id not in visible_ids:
            continue
        index += 1
        active_marker = "*" if entry.id in active_path else " "
        select_marker = ">" if entry.id == selected_id else " "
        indent = "  " * depth
        lines.append(
            f"{select_marker}{active_marker} {index:>3}. "
            f"{sanitize_label_text(entry.id[:8])} "
            f"{indent}{entry_preview(tree, entry)}"
        )
    if not lines:
        return ["(empty session tree)"]
    return lines


# ---------------------------------------------------------------------------
# Resume listing
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SessionListEntry:
    path: Path
    session_id: str
    name: str | None
    message_count: int
    cwd: str = ""
    mtime: float = 0.0


def displayed_session_rows(
    *listings: Iterable[SessionListEntry],
) -> Callable[[Path], SessionListEntry]:
    """Return a lookup from a picker path to the one row it displayed.

    The project and all-project listings are separate scans. When they show
    different IDs for the same path, the file was replaced in between and the
    lookup refuses that path instead of guessing which session was meant.
    """

    rows: dict[Path, SessionListEntry] = {}
    conflicting: set[Path] = set()
    for listing in listings:
        for row in listing:
            seen = rows.setdefault(row.path, row)
            if seen.session_id != row.session_id:
                conflicting.add(row.path)

    def lookup(path: Path) -> SessionListEntry:
        row = rows.get(path)
        if row is None or path in conflicting:
            raise ValueError("selected native session was replaced")
        return row

    return lookup


@dataclass(frozen=True, slots=True)
class SessionRefResult:
    """Outcome of resolving a ``--session``/``--fork`` reference (Pi shape).

    ``kind`` is one of ``path`` (an explicit file path), ``local`` (matched a
    session in the current project), ``global`` (matched a session in a
    *different* project — the cross-project fork-prompt case), or ``not_found``.
    ``path`` is the resolved native session file (``None`` only for
    ``not_found``). ``cwd`` is the matched session's workspace (set for
    ``global``). ``arg`` echoes the original reference for diagnostics.
    """

    kind: str
    arg: str
    path: Path | None = None
    cwd: str | None = None
    session_id: str | None = None


def _looks_like_path(ref: str) -> bool:
    return "/" in ref or "\\" in ref or ref.endswith(".jsonl")


def _match_by_id(entries: list[SessionListEntry], ref: str) -> SessionListEntry | None:
    """Exact id match first, then a *unique* id-prefix match.

    An exact id always wins. Otherwise a prefix is accepted only when it
    resolves to exactly one session; an ambiguous prefix returns ``None`` (so
    the caller reports "no session matched" rather than silently opening or
    forking the wrong session).
    """

    for entry in entries:
        if entry.session_id == ref:
            return entry
    prefix_matches = [e for e in entries if e.session_id.startswith(ref)]
    if len(prefix_matches) == 1:
        return prefix_matches[0]
    return None


def resolve_session_ref(
    cwd: Path,
    ref: str,
    *,
    state_root: Path | None = None,
    sessions_root: Path | None = None,
) -> SessionRefResult:
    """Resolve a session reference local-first, then global (cross-project).

    Mirrors Pi's ``resolveSessionPath``: an explicit path short-circuits;
    otherwise the current project is searched (exact id then id-prefix), then
    every project under the sessions root. A match outside the current project
    is returned as ``global`` so the caller can prompt to fork.
    """

    ref = ref.strip()
    if not ref:
        return SessionRefResult(kind="not_found", arg=ref)
    resolved_cwd = cwd.expanduser().resolve()
    if _looks_like_path(ref):
        candidate = Path(ref).expanduser()
        # A relative path is resolved against the CLI workspace ``cwd`` (Pi's
        # ``resolvePath(sessionArg, cwd)``), not the process cwd. Only an
        # existing file resolves to a path; a missing file becomes
        # ``not_found`` so the CLI reports a clean error instead of raising an
        # uncaught file error when it is later opened/forked.
        if not candidate.is_absolute():
            candidate = resolved_cwd / candidate
        if candidate.is_file():
            return SessionRefResult(kind="path", arg=ref, path=candidate)
        return SessionRefResult(kind="not_found", arg=ref)
    root = native_sessions_root(state_root=state_root, session_dir=sessions_root)
    local_dir = root / encode_cwd_dir_name(resolved_cwd)
    local = _match_by_id(list_workspace_sessions(local_dir, resolved_cwd), ref)
    if local is not None:
        return SessionRefResult(
            kind="local", arg=ref, path=local.path, session_id=local.session_id
        )
    global_match = _match_by_id(list_all_native_sessions(root), ref)
    if global_match is not None:
        return SessionRefResult(
            kind="global",
            arg=ref,
            path=global_match.path,
            cwd=global_match.cwd or None,
            session_id=global_match.session_id,
        )
    return SessionRefResult(kind="not_found", arg=ref)


# How much of a session ID the typed listing shows.
LISTED_ID_LENGTH = 8


def resolve_session_target(
    session_dir: Path,
    ref: str,
    workspace: Path,
    *,
    listed: Sequence[SessionListEntry] | None = None,
    own_only: bool = False,
) -> tuple[Path, str | None] | None:
    """Resolve the 1-based index, id-prefix or path of one of ``workspace``'s
    sessions, or the path of any other file, to a native session file.

    An index counts the rows of ``listed``, the listing the user saw, or the
    current sessions when none was shown. ``own_only`` refuses every file
    that is not one of the sessions: a deletion must not reach it.
    """

    ref = ref.strip()
    if not ref:
        return None
    candidate = Path(ref).expanduser()
    if not own_only and _looks_like_path(ref) and candidate.is_file():
        return candidate, None
    sessions = list_workspace_sessions(session_dir, workspace)
    # A number shorter than the ID a listing shows is a row, never the start of
    # an ID: a row that does not exist must not reach another session. Longer
    # digits are an ID prefix (session ids are uuids that can be all digits).
    if ref.isdecimal() and len(ref) < LISTED_ID_LENGTH:
        rows = sessions if listed is None else listed
        value = int(ref)
        if 1 <= value <= len(rows):
            entry = rows[value - 1]
            return entry.path, entry.session_id
        sessions = [entry for entry in sessions if entry.session_id == ref]
    matches = [
        entry
        for entry in sessions
        if entry.session_id.startswith(ref) or entry.path.stem.startswith(ref)
    ]
    if len(matches) == 1:
        return matches[0].path, matches[0].session_id
    # Last, so that a file named like a number or ID does not hide a session.
    if not candidate.is_file():
        return None
    for entry in sessions:
        if entry.path.exists() and entry.path.samefile(candidate):
            return entry.path, entry.session_id
    return None if own_only else (candidate, None)


class StartupSessionAborted(Exception):
    """Raised when the user declines a cross-project ``--session`` fork prompt."""

    def __init__(self, other_cwd: str = "") -> None:
        super().__init__(other_cwd)
        self.other_cwd = other_cwd


def resolve_startup_session(
    cwd: Path,
    *,
    mode: str = "new",
    target: str | None = None,
    name: str | None = None,
    session_id: str | None = None,
    expected_id: str | None = None,
    state_root: Path | None = None,
    sessions_root: Path | None = None,
    confirm_fork: Callable[[SessionRefResult], bool] | None = None,
) -> NativeSessionTree | None:
    """Resolve Pi-style startup session flags to a native session tree.

    Modes:

    - ``none``: ephemeral — no native session (returns ``None``).
    - ``new``: create a fresh native product session.
    - ``continue``/``resume``: reopen the most recent session (Pi ``-c``/``-r``),
      creating a fresh one when none exists.
    - ``session``: open a specific session file or partial id (Pi ``--session``).
      A partial id that resolves only in a *different* project returns the
      cross-project case: ``confirm_fork(result)`` decides whether to fork it
      into ``cwd`` (Pi prompts) and a falsey decision raises
      :class:`StartupSessionAborted`.
    - ``session-id``: open the local session with this exact id, or create a
      fresh session carrying it (Pi ``--session-id``).
    - ``fork``: fork a session file or partial id into a new session
      (Pi ``--fork``); ``session_id`` names the new file when given.

    ``name`` (Pi ``--name``/``-n``) is appended as a session name after the
    session is created/opened/forked, for every non-ephemeral mode.
    """

    resolved_cwd = cwd.expanduser().resolve()
    proj_dir = default_native_session_dir(
        resolved_cwd, state_root=state_root, sessions_root=sessions_root
    )
    tree = _resolve_startup_tree(
        resolved_cwd,
        proj_dir,
        mode=mode,
        target=target,
        session_id=session_id,
        state_root=state_root,
        sessions_root=sessions_root,
        confirm_fork=confirm_fork,
    )
    if tree is not None:
        tree.require_identity(expected_id)
    if tree is not None and name:
        cleaned = name.strip()
        if cleaned:
            tree.append_session_info(cleaned)
    return tree


def _resolve_startup_tree(
    resolved_cwd: Path,
    proj_dir: Path,
    *,
    mode: str,
    target: str | None,
    session_id: str | None,
    state_root: Path | None,
    sessions_root: Path | None,
    confirm_fork: Callable[[SessionRefResult], bool] | None,
) -> NativeSessionTree | None:
    if mode == "none":
        return None
    if mode in ("continue", "resume"):
        return _continue_or_create_startup_tree(resolved_cwd, proj_dir)
    if mode == "session-id":
        return _resolve_session_id_startup_tree(resolved_cwd, proj_dir, target)
    if mode == "session":
        return _resolve_named_startup_tree(
            resolved_cwd,
            proj_dir,
            target,
            session_id=session_id,
            state_root=state_root,
            sessions_root=sessions_root,
            confirm_fork=confirm_fork,
        )
    if mode == "fork":
        return _resolve_fork_startup_tree(
            resolved_cwd,
            proj_dir,
            target,
            session_id=session_id,
            state_root=state_root,
            sessions_root=sessions_root,
        )
    return NativeSessionTree.create(resolved_cwd, session_dir=proj_dir)


def _continue_or_create_startup_tree(
    resolved_cwd: Path, proj_dir: Path
) -> NativeSessionTree:
    existing = NativeSessionTree.continue_recent(resolved_cwd, session_dir=proj_dir)
    if existing is not None:
        return existing
    return NativeSessionTree.create(resolved_cwd, session_dir=proj_dir)


def _resolve_session_id_startup_tree(
    resolved_cwd: Path, proj_dir: Path, target: str | None
) -> NativeSessionTree:
    if not target:
        raise ValueError("--session-id requires an id")
    existing_entry = next(
        (
            entry
            for entry in list_native_sessions(proj_dir)
            if entry.session_id == target
        ),
        None,
    )
    if existing_entry is not None:
        if in_colliding_workspace(existing_entry.cwd, resolved_cwd):
            raise ValueError(
                f"a session of another workspace already uses id {target!r}"
            )
        tree = NativeSessionTree.open(existing_entry.path)
        tree.require_identity(target)
        return tree
    return NativeSessionTree.create(
        resolved_cwd, session_dir=proj_dir, session_id=target
    )


def _resolve_named_startup_tree(
    resolved_cwd: Path,
    proj_dir: Path,
    target: str | None,
    *,
    session_id: str | None,
    state_root: Path | None,
    sessions_root: Path | None,
    confirm_fork: Callable[[SessionRefResult], bool] | None,
) -> NativeSessionTree:
    if not target:
        raise ValueError("--session requires a path or id")
    ref = resolve_session_ref(
        resolved_cwd, target, state_root=state_root, sessions_root=sessions_root
    )
    if ref.kind == "not_found" or ref.path is None:
        raise ValueError(f"no native session matched {target!r}")
    if ref.kind == "global":
        if confirm_fork is not None and not confirm_fork(ref):
            raise StartupSessionAborted(ref.cwd or "")
        return NativeSessionTree.fork_from(
            ref.path,
            resolved_cwd,
            session_dir=proj_dir,
            session_id=session_id,
            expected_source_id=ref.session_id,
        )
    tree = NativeSessionTree.open(ref.path)
    tree.require_identity(ref.session_id)
    return tree


def _resolve_fork_startup_tree(
    resolved_cwd: Path,
    proj_dir: Path,
    target: str | None,
    *,
    session_id: str | None,
    state_root: Path | None,
    sessions_root: Path | None,
) -> NativeSessionTree:
    if not target:
        raise ValueError("--fork requires a path or id")
    # Reject a duplicate local destination id before resolving the source.
    if session_id is not None and any(
        entry.session_id == session_id for entry in list_native_sessions(proj_dir)
    ):
        raise ValueError(f"a native session already exists with id {session_id!r}")
    ref = resolve_session_ref(
        resolved_cwd, target, state_root=state_root, sessions_root=sessions_root
    )
    if ref.kind == "not_found" or ref.path is None:
        raise ValueError(f"no native session matched {target!r}")
    return NativeSessionTree.fork_from(
        ref.path,
        resolved_cwd,
        session_dir=proj_dir,
        session_id=session_id,
        expected_source_id=ref.session_id,
    )


def rename_native_session(
    path: Path, name: str, *, expected_id: str | None = None
) -> NativeSessionTree:
    """Append a name to a non-active session and release its writer at once.

    A later delete in the same process must not find this short-lived writer
    still holding the session's lease.
    """

    tree = NativeSessionTree.open(path)
    try:
        tree.require_identity(expected_id)
        tree.append_session_info(name)
    finally:
        tree.close_writer()
    return tree


def delete_native_session(
    path: Path, *, expected_id: str | None = None
) -> tuple[bool, str]:
    """Delete a native session file, preferring the ``trash`` CLI when present.

    Matches Pi's safety posture: use ``trash`` if available, otherwise remove
    the file directly (callers gate this behind explicit confirmation). Only the
    native session file is affected; ``pipy-session`` archive records are never
    touched.
    """

    path = Path(path).expanduser()
    if not path.is_file():
        return False, f"no native session file at {sanitize_label_text(str(path))}"
    try:
        with guard_replacement(path, expected_id, deletion=True):
            return _delete_native_file(path)
    except LegacyWriterBusy:
        safe_name = sanitize_label_text(path.name)
        return False, f"cannot delete {safe_name}: it is in use by a pipy session"
    except (ValueError, OSError) as exc:
        return False, sanitize_label_text(str(exc))


def _delete_native_file(path: Path) -> tuple[bool, str]:
    import shutil
    import subprocess

    safe_name = sanitize_label_text(path.name)
    trash = shutil.which("trash")
    if trash is not None:
        try:
            subprocess.run([trash, str(path)], check=True, capture_output=True)
            return True, f"moved native session {safe_name} to trash"
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        path.unlink()
    except OSError as exc:
        # The OSError text can embed the (untrusted) path/name; sanitize it too.
        return False, f"could not delete {safe_name}: {sanitize_label_text(str(exc))}"
    return True, f"deleted native session {safe_name}"


def list_native_sessions(session_dir: Path) -> list[SessionListEntry]:
    entries: list[SessionListEntry] = []
    for path in list_session_files(session_dir):
        entry = _read_session_list_entry(path)
        if entry is not None:
            entries.append(entry)
    return entries


def list_workspace_sessions(
    session_dir: Path, workspace: Path
) -> list[SessionListEntry]:
    """``list_native_sessions`` without another workspace's sessions, which
    share the directory when both paths encode to one name."""

    return [
        entry
        for entry in list_native_sessions(session_dir)
        if not in_colliding_workspace(entry.cwd, workspace)
    ]


def list_all_native_sessions(sessions_root: Path) -> list[SessionListEntry]:
    """List native sessions across every project under a sessions root.

    Used by the cross-project ``--session``/``--fork`` lookup and the
    all-sessions scope of the interactive picker (Pi ``SessionManager.listAll``).
    Entries are sorted newest-first by file mtime.
    """

    entries: list[SessionListEntry] = []
    for project_dir in list_session_dirs(sessions_root):
        for path in list_session_files(project_dir):
            entry = _read_session_list_entry(path)
            if entry is not None:
                entries.append(entry)
    entries.sort(key=lambda e: e.mtime, reverse=True)
    return entries


def _read_session_list_entry(path: Path) -> SessionListEntry | None:
    try:
        tree = NativeSessionTree.open(path, persist=False)
    except ValueError:
        return None
    message_count = sum(1 for e in tree.get_entries() if isinstance(e, MessageEntry))
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return SessionListEntry(
        path=path,
        session_id=tree.session_id,
        name=tree.name,
        message_count=message_count,
        cwd=tree.get_header().cwd,
        mtime=mtime,
    )


# ---------------------------------------------------------------------------
# Interactive session picker (the /resume + -r overlay, Pi session-selector)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SessionPickerRow:
    """One visible row in the interactive session picker.

    ``is_current`` marks the session currently open in this REPL; ``is_selected``
    is reserved for the highlighted row (set by the TUI, not this builder).
    """

    session_id: str
    path: Path
    name: str | None
    cwd: str
    message_count: int
    mtime: float
    is_current: bool = False


def sanitize_label_text(text: str) -> str:
    """Strip control characters from user-controlled label text.

    Session names and workspace paths are user-controlled and reach the
    terminal as picker labels. Removing C0/C1 control bytes (including ESC)
    prevents terminal escape-sequence injection while keeping ordinary text.
    """

    cleaned = []
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            cleaned.append(" ")
        else:
            cleaned.append(ch)
    return "".join(cleaned)


def format_relative_age(mtime: float, now: float) -> str:
    """Format a compact relative age (Pi ``formatSessionDate`` shape)."""

    delta = max(0.0, now - mtime)
    minute = 60.0
    hour = 60 * minute
    day = 24 * hour
    week = 7 * day
    month = 30 * day
    year = 365 * day
    if delta < minute:
        return "now"
    if delta < hour:
        return f"{int(delta // minute)}m"
    if delta < day:
        return f"{int(delta // hour)}h"
    if delta < week:
        return f"{int(delta // day)}d"
    if delta < month:
        return f"{int(delta // week)}w"
    if delta < year:
        return f"{int(delta // month)}mo"
    return f"{int(delta // year)}y"


def build_session_picker_rows(
    project_sessions: list[SessionListEntry],
    all_sessions: list[SessionListEntry],
    *,
    scope: str = "current",
    query: str = "",
    sort: str = "recent",
    named_only: bool = False,
    current_path: Path | None = None,
) -> list[SessionPickerRow]:
    """Build the filtered/sorted picker rows (pure; shared by all picker paths).

    ``scope`` chooses the current-project list or the all-projects list (Pi
    ``Tab``). ``named_only`` keeps only named sessions (Pi ``Ctrl+N``).
    ``query`` is Pi's session search (``session_search.py``: fuzzy tokens,
    quoted phrases, ``re:``) over the id, name and cwd, each field matched
    separately; Pi also searches the message text (backlog DF1-F7b). ``sort`` is ``recent`` (mtime, newest first) or
    ``name`` (alphabetical, unnamed sessions last) (Pi ``Ctrl+S``). The session
    at ``current_path`` is marked ``is_current``.
    """

    source = all_sessions if scope == "all" else project_sessions
    parsed = parse_search_query(query)
    if parsed.error is not None:
        return []
    resolved_current = (
        current_path.expanduser().resolve() if current_path is not None else None
    )

    rows: list[SessionPickerRow] = []
    for entry in source:
        if named_only and not entry.name:
            continue
        matches, _score = match_session(
            SessionSearchFields(entry.session_id, entry.name, "", entry.cwd), parsed
        )
        if not matches:
            continue
        is_current = (
            resolved_current is not None
            and entry.path.expanduser().resolve() == resolved_current
        )
        rows.append(
            SessionPickerRow(
                session_id=entry.session_id,
                path=entry.path,
                name=entry.name,
                cwd=entry.cwd,
                message_count=entry.message_count,
                mtime=entry.mtime,
                is_current=is_current,
            )
        )

    if sort == "name":
        rows.sort(key=lambda r: (r.name is None, (r.name or "").lower(), -r.mtime))
    else:
        rows.sort(key=lambda r: r.mtime, reverse=True)
    return rows


def format_session_picker_label(
    row: SessionPickerRow,
    *,
    show_path: bool = False,
    show_cwd: bool = False,
    now: float = 0.0,
) -> str:
    """Render a single picker row to a safe, single-line label.

    Includes the (sanitized) name or ``(unnamed)``, a short id, message count,
    and relative age; optionally the session file path (Pi ``Ctrl+P``) and the
    workspace path (shown in all-projects scope). All user-controlled text is
    sanitized against terminal escape injection.
    """

    name = sanitize_label_text(row.name) if row.name else "(unnamed)"
    marker = "● " if row.is_current else ""
    parts = [
        f"{marker}{name}",
        # Session ids are user-controlled via --session-id, so sanitize them too.
        sanitize_label_text(row.session_id[:8]),
        f"msgs={row.message_count}",
    ]
    if now:
        parts.append(format_relative_age(row.mtime, now))
    if show_cwd and row.cwd:
        parts.append(sanitize_label_text(row.cwd))
    if show_path:
        parts.append(sanitize_label_text(str(row.path)))
    return "  ".join(parts)
