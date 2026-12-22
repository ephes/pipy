"""One ordinary session selector for both executors (DE44a).

``select_session`` turns the ordinary startup request (``-c``, ``-r``,
``--session``, ``--session-id``, ``--fork``, ``--no-session`` or a plain
start, with ``--session-dir``) into one :class:`Selection` *before* any
host or executor is constructed. It reads only passive discovery
(``session_discovery``); it opens no writer and writes nothing. The adapters
(DE44c–f) bind exactly one writer to the selection; the writer validates the
binding again under its lease.

Policy (``PIPY_DURABLE_DEFAULT``, ``session_policy``): ``durable`` chooses
the kind of *new* sessions only (SQLite on disk, Memory when ephemeral;
otherwise a native JSONL tree, or no tree when ephemeral). An existing
binding always wins over the policy: a durable identity opens durably under
either value, a migrated JSONL identity follows its route, and a damaged
route refuses with its recovery action. Under the durable policy a legacy
JSONL session is opened only by deliberate selection (an explicit path, ID
or prefix, or a picker choice); a ``-c`` or non-interactive ``-r`` whose
latest match is a legacy tree stops with ``legacy_choice_required``.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from .durable.ownership import passive_reads
from .session_discovery import (
    BindingUnreadable,
    DiscoveryBusy,
    SessionCandidate,
    SessionFileUnreadable,
    discover_all_sessions,
    discover_sessions,
    exact_binding,
    follow_route,
    is_store_head,
    new_store_path,
    read_head,
    read_tree,
)
from .session_routes import Route, RouteRecoveryRequired, read_route, same_file
from .session_tree import (
    default_native_session_dir,
    native_sessions_root,
    validate_session_id,
)
from .session_workspace import in_colliding_workspace
from .session_writer_fence import WriterFenceUnavailable

Mode = Literal["new", "continue", "resume", "session", "session-id", "fork", "none"]
Action = Literal["new", "open", "fork", "ephemeral"]
StoreKind = Literal["jsonl", "sqlite", "memory", "none"]


class SessionSelectionRefused(ValueError):
    """The request selects no session; ``reason`` names the recovery path.

    Reasons: ``not_found``, ``ambiguous``, ``exists``, ``replaced``,
    ``recovery_required`` (a damaged route; repair or reverse it with the
    migration controls), ``legacy_choice_required`` (reopen the legacy
    session explicitly with ``--session`` or migrate it), ``aborted`` (a
    foreign-workspace fork was declined), ``busy`` (this process holds a
    durable database, so nothing is read by name; or a store is locked or
    its writer kept committing through the header read: retry),
    ``unreadable`` (the bucket,
    a session file in it or a store's SQLite files cannot be read: fix
    their permissions) and ``invalid``.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SessionRequest:
    """The parsed ordinary startup flags; ``mode`` names the one selected."""

    mode: Mode = "new"
    target: str | None = None
    # ``--session-id`` (exact open/create, or the new fork's identity).
    session_id: str | None = None
    # The identity a picker displayed for ``target`` (stale-choice check).
    expected_id: str | None = None


@dataclass(frozen=True, slots=True)
class Selection:
    """What the one writer of this lifetime binds to.

    ``new``: create ``kind`` with ``session_id`` (``path`` is the SQLite
    store's name; a JSONL tree names its own file). ``open``: open ``path``
    of ``kind``. ``fork``: create a child of ``kind`` from ``source``.
    ``ephemeral``: no disk session (``memory`` or ``none``).

    For ``open`` of a SQLite store, :attr:`binding` is what the writer
    passes to ``open_durable_product_session(expected_binding=...)`` so it
    can refuse ``stale`` under the lease; ``session_id`` is ``None`` for an
    exact path with no outer identity (a path-bound store). For ``new`` of
    kind ``sqlite``, ``create_session_store(bucket, session_id, path=path)``
    makes the store.
    """

    action: Action
    kind: StoreKind
    bucket: Path
    workspace: Path
    session_id: str | None = None
    path: Path | None = None
    source: SessionCandidate | None = None
    generation: int | None = None

    @property
    def binding(self) -> tuple[str | None, int | None]:
        """``expected_binding`` for ``open_durable_product_session``."""
        return self.session_id, self.generation


def session_request(
    *,
    session: str | None = None,
    fork: str | None = None,
    session_id: str | None = None,
    continue_recent: bool = False,
    resume: bool = False,
    no_session: bool = False,
    expected_id: str | None = None,
) -> SessionRequest:
    """Map the ordinary flags to one request, refusing Pi's conflicts.

    ``--fork`` and ``--session-id`` each conflict with ``--session``,
    ``--continue``, ``--resume-session`` and ``--no-session``; ``--fork``
    with ``--session-id`` names the new child. Precedence otherwise follows
    the ordinary CLI. ``resume`` is the non-interactive ``-r`` (latest); a
    TTY picker choice arrives as ``session`` with ``expected_id``.
    """
    present = (
        ("--session", session is not None),
        ("--continue", continue_recent),
        ("--resume-session", resume),
        ("--no-session", no_session),
    )
    clashes = [name for name, given in present if given]
    if fork is not None and clashes:
        raise SessionSelectionRefused(
            "invalid", "--fork cannot be combined with " + ", ".join(clashes)
        )
    if session_id is not None and clashes:
        raise SessionSelectionRefused(
            "invalid", "--session-id cannot be combined with " + ", ".join(clashes)
        )
    if no_session:
        return SessionRequest("none")
    if session is not None:
        return SessionRequest("session", session, expected_id=expected_id)
    if fork is not None:
        return SessionRequest("fork", fork, session_id)
    if session_id is not None:
        return SessionRequest("session-id", session_id)
    if continue_recent:
        return SessionRequest("continue")
    if resume:
        return SessionRequest("resume")
    return SessionRequest("new")


def select_session(
    cwd: Path,
    request: SessionRequest,
    *,
    durable: bool,
    sessions_root: Path | None = None,
    state_root: Path | None = None,
    confirm_fork: Callable[[SessionCandidate], bool] | None = None,
) -> Selection:
    """Resolve ``request`` for the workspace ``cwd`` under one policy.

    A ``--session`` reference that matches only in another workspace forks
    it here once ``confirm_fork`` agrees; without the callback that copy is
    refused ``aborted``. An explicit ``--fork`` needs no confirmation.
    """
    workspace = cwd.expanduser().resolve()
    root = native_sessions_root(state_root=state_root, session_dir=sessions_root)
    bucket = default_native_session_dir(workspace, sessions_root=root)
    base = _Context(workspace, root, bucket, durable)
    mode = request.mode
    if mode == "none":
        kind: StoreKind = "memory" if durable else "none"
        return Selection("ephemeral", kind, bucket, workspace)
    if mode == "new":
        return base.new(None)
    if mode not in ("continue", "resume", "session-id", "session", "fork"):
        raise SessionSelectionRefused("invalid", f"unknown session mode {mode!r}")
    found = _passively(base, request)
    if isinstance(found, Selection):
        return found
    # A match only in another workspace: asked outside the read scope, since
    # the callback may wait for work that acquires a store. Without a way to
    # ask, the implicit copy is declined.
    if confirm_fork is None or not confirm_fork(found):
        raise SessionSelectionRefused(
            "aborted", "fork into this workspace was declined"
        )
    return base.child(found, request.session_id)


def _passively(base: _Context, request: SessionRequest) -> Selection | SessionCandidate:
    """The selection, or a foreign candidate to confirm before forking it.

    Reads by name are safe only while this process holds no database
    (``ownership.passive_reads``); meanwhile no other thread acquires one.
    """
    with passive_reads() as idle:
        if not idle:
            raise SessionSelectionRefused(
                "busy",
                "a durable session is open in this process; select another "
                "session from a new process",
            )
        try:
            if request.mode in ("continue", "resume"):
                return base.latest()
            if request.mode == "session-id":
                return base.by_session_id(request.target)
            if request.mode == "fork":
                return base.fork(request)
            return base.named(request)
        except DiscoveryBusy as busy:
            raise SessionSelectionRefused(busy.reason, str(busy)) from None


@dataclass(frozen=True, slots=True)
class LegacySession:
    """A native session the DE44b migration controls act on.

    ``tree`` is the native JSONL tree (the frozen source once migrated);
    ``store`` is the SQLite store its DE41 route selects, if any, with the
    route's ``generation``.
    """

    session_id: str
    tree: Path
    workspace: Path
    store: Path | None = None
    generation: int | None = None


def select_legacy_session(
    cwd: Path,
    ref: str,
    *,
    sessions_root: Path | None = None,
    state_root: Path | None = None,
) -> LegacySession:
    """Resolve ``ref`` (ID, unique prefix or tree path) to a native session
    of the workspace ``cwd`` for migration or reversal (DE44b).

    Passive, like :func:`select_session`: it opens no writer and writes
    nothing. The tree is the one the session's DE41 route records (the
    frozen source, or the tree a reverse selected), never another link to
    it, and it must lie in this workspace's bucket; otherwise, or for a
    match only in another workspace, the reference refuses
    ``foreign_workspace``. A born-durable or path-bound store refuses
    ``not_legacy`` (it has no frozen source); a damaged route refuses
    ``recovery_required``. The DE41 operation checks the tree, its identity
    and the route again under its fence.
    """
    workspace = cwd.expanduser().resolve()
    root = native_sessions_root(state_root=state_root, session_dir=sessions_root)
    bucket = default_native_session_dir(workspace, sessions_root=root)
    base = _Context(workspace, root, bucket, durable=False)
    with passive_reads() as idle:
        if not idle:
            raise SessionSelectionRefused(
                "busy", "a durable session is open in this process"
            )
        try:
            candidate, foreign = base.resolve(ref)
        except DiscoveryBusy as busy:
            raise SessionSelectionRefused(busy.reason, str(busy)) from None
        if foreign:
            raise _foreign()
        if candidate.recovery is not None:
            raise _recovery(candidate)
        found = _legacy(candidate, workspace)
    return _in_bucket(found, bucket)


def _legacy(candidate: SessionCandidate, workspace: Path) -> LegacySession:
    """The session's tree as its route records it, and its routed store."""
    sid = candidate.session_id
    if candidate.kind == "sqlite" and candidate.generation is None:
        raise SessionSelectionRefused(
            "not_legacy", "a durable session store has no native tree to migrate"
        )
    route = _route_of(sid)
    if route == "recovery_required":
        raise _route_recovery(sid)
    if not isinstance(route, Route):
        if candidate.kind == "sqlite":
            raise _route_recovery(sid)
        return LegacySession(sid, candidate.path, workspace)
    if route.store == "jsonl":
        if candidate.kind == "sqlite":
            raise _route_moved()
        # Reversed: the tree the route selects, whichever link named it.
        return LegacySession(sid, Path(route.path), workspace)
    if candidate.kind == "sqlite" and same_file(candidate.listed, route.source):
        if route.generation != candidate.generation:
            raise _route_moved()
        # Listed by its frozen tree: the tree the route recorded.
        return LegacySession(
            sid, Path(route.source), workspace, Path(route.path), route.generation
        )
    if candidate.kind == "sqlite":
        # An exact path to a migrated session's store.
        raise SessionSelectionRefused(
            "invalid", "give the migrated session's id or its native tree"
        )
    raise _route_moved()


def _in_bucket(found: LegacySession, bucket: Path) -> LegacySession:
    """The tree, with symbolic links resolved, must lie in this
    workspace's bucket; that resolved path is the one passed on."""
    real = Path(os.path.realpath(found.tree))
    if not same_file(real.parent, str(bucket)):
        # A tree of another workspace, or a link or copy elsewhere.
        raise _foreign()
    return replace(found, tree=real)


def _route_moved() -> SessionSelectionRefused:
    return SessionSelectionRefused(
        "busy", "the session's migration route changed; retry"
    )


def _foreign() -> SessionSelectionRefused:
    return SessionSelectionRefused(
        "foreign_workspace", "the session belongs to another workspace"
    )


@dataclass(frozen=True, slots=True)
class _Context:
    workspace: Path
    root: Path
    bucket: Path
    durable: bool

    def new(self, session_id: str | None) -> Selection:
        sid = _new_id() if session_id is None else _checked_id(session_id)
        if self.durable:
            path = new_store_path(self.bucket, sid)
            return Selection("new", "sqlite", self.bucket, self.workspace, sid, path)
        return Selection("new", "jsonl", self.bucket, self.workspace, sid)

    def open(self, candidate: SessionCandidate) -> Selection:
        if candidate.recovery is not None:
            raise _recovery(candidate)
        # A store opens in the workspace its header binds (an exact path may
        # name a store of another workspace); a tree in this workspace.
        bound = candidate.kind == "sqlite" and candidate.cwd
        return Selection(
            "open",
            candidate.kind,
            self.bucket,
            Path(candidate.cwd) if bound else self.workspace,
            candidate.session_id or None,
            candidate.path,
            generation=candidate.generation,
        )

    def is_local(self, candidate: SessionCandidate) -> bool:
        """Whether a session of this bucket is this workspace's own: two
        paths can share one bucket name (``foo/bar`` and ``foo-bar``)."""
        return not in_colliding_workspace(candidate.cwd, self.workspace)

    def latest(self) -> Selection:
        found = [c for c in discover_sessions(self.bucket) if self.is_local(c)]
        if not found:
            return self.new(None)
        latest = found[0]
        if self.durable and latest.kind == "jsonl" and latest.recovery is None:
            # Never skip it silently to select an older session.
            raise SessionSelectionRefused(
                "legacy_choice_required",
                f"the latest session {latest.session_id!r} is a legacy session; "
                "reopen it explicitly with --session or migrate it",
            )
        return self.open(latest)

    def by_session_id(self, target: str | None) -> Selection:
        if not target:
            raise SessionSelectionRefused("invalid", "--session-id requires an id")
        sid = _checked_id(target)
        rows = [c for c in discover_sessions(self.bucket) if c.session_id == sid]
        if len(rows) > 1:
            raise _ambiguous(sid)
        if rows:
            if not self.is_local(rows[0]):
                raise SessionSelectionRefused(
                    "exists", f"a session of another workspace already uses id {sid!r}"
                )
            return self.open(rows[0])
        self.require_unrouted(sid)
        return self.new(sid)

    def require_unrouted(self, sid: str) -> None:
        """A new ID must have no DE41 route: the migrated session it names
        (listed in another workspace's bucket) refuses ``exists``; a route
        that is damaged or whose session is not listed usable refuses
        ``recovery_required``."""
        if _route_of(sid) is None:
            return
        rows = discover_all_sessions(self.root, self.bucket)
        if any(c.session_id == sid and c.recovery is None for c in rows):
            raise SessionSelectionRefused(
                "exists", f"a migrated session already uses id {sid!r}"
            )
        raise _route_recovery(sid)

    def resolve(self, ref: str) -> tuple[SessionCandidate, bool]:
        """A reference's candidate and whether it is in another workspace."""
        ref = ref.strip()
        if not ref:
            raise SessionSelectionRefused("not_found", "no session reference given")
        if _looks_like_path(ref):
            return self.by_path(ref), False
        own = [c for c in discover_sessions(self.bucket) if self.is_local(c)]
        local = _match(own, ref)
        if local is not None:
            return local, False
        # One global scan decides the rest. It lists this bucket first, so
        # a session that arrived here since is local there too.
        everywhere = discover_all_sessions(self.root, self.bucket)
        here = _match([c for c in everywhere if c.here and self.is_local(c)], ref)
        if here is not None:
            return here, False
        found = _match(everywhere, ref)
        if found is None:
            if _route_of(ref) is not None:
                # A route names the ID, but no listed session stands for it.
                raise _route_recovery(ref)
            raise SessionSelectionRefused("not_found", f"no session matched {ref!r}")
        # Found only outside this workspace's bucket (Pi's global match).
        return found, True

    def by_path(self, ref: str) -> SessionCandidate:
        path = Path(ref).expanduser()
        if not path.is_absolute():
            path = self.workspace / path
        # By content, not name: a native tree may carry any suffix.
        try:
            head = read_head(path)
        except SessionFileUnreadable:
            raise _unreadable(ref) from None
        if head is None:
            raise SessionSelectionRefused("not_found", f"no session matched {ref!r}")
        if is_store_head(head):
            return _store_path(path)
        try:
            read = read_tree(path)
        except SessionFileUnreadable:
            raise _unreadable(ref) from None
        if read is None:
            raise SessionSelectionRefused("invalid", "not a native session file")
        entry, _key = read
        # The route rule applies to the file the path reaches: a link (soft
        # or hard) to the frozen tree is that tree.
        row = follow_route(
            SessionCandidate(
                entry.session_id, "jsonl", path, path, 0.0, entry.cwd, entry.name
            ),
            exact=True,
        )
        if row is None:
            raise SessionSelectionRefused(
                "invalid",
                f"{ref!r} is a copy of migrated session {entry.session_id!r}, "
                "not the session; select the session by its id",
            )
        return row

    def named(self, request: SessionRequest) -> Selection | SessionCandidate:
        """``--session``: an open, or a foreign candidate to confirm."""
        if not request.target:
            raise SessionSelectionRefused("invalid", "--session requires a path or id")
        candidate, foreign = self.resolve(request.target)
        if request.expected_id is not None and (
            candidate.session_id != request.expected_id
        ):
            raise SessionSelectionRefused("replaced", "selected session was replaced")
        if foreign:
            if candidate.recovery is not None:
                raise _recovery(candidate)
            return candidate
        return self.open(candidate)

    def fork(self, request: SessionRequest) -> Selection:
        if not request.target:
            raise SessionSelectionRefused("invalid", "--fork requires a path or id")
        sid = None
        if request.session_id is not None:
            sid = _checked_id(request.session_id)
            self.require_unrouted(sid)
            if any(c.session_id == sid for c in discover_sessions(self.bucket)):
                raise SessionSelectionRefused(
                    "exists", f"a session already exists with id {sid!r}"
                )
        candidate, _foreign = self.resolve(request.target)
        return self.child(candidate, sid)

    def child(self, source: SessionCandidate, session_id: str | None) -> Selection:
        """A child's kind follows its source: SQLite stays SQLite."""
        if source.recovery is not None:
            raise _recovery(source)
        sid = _new_id() if session_id is None else _checked_id(session_id)
        if source.kind == "sqlite" or self.durable:
            path = new_store_path(self.bucket, sid)
            return Selection(
                "fork", "sqlite", self.bucket, self.workspace, sid, path, source
            )
        return Selection(
            "fork", "jsonl", self.bucket, self.workspace, sid, source=source
        )


_REFUSALS = {
    "busy": "the session store is busy; retry",
    "unreadable": "the session store cannot be read or opened here; fix the "
    "permissions of it and its -wal and -shm files, or remove its extra hard "
    "links",
    "invalid": "not a pipy session store",
}


def _new_id() -> str:
    return uuid.uuid4().hex


def _checked_id(value: str) -> str:
    try:
        return validate_session_id(value)
    except ValueError as exc:
        raise SessionSelectionRefused("invalid", str(exc)) from None


def _recovery(candidate: SessionCandidate) -> SessionSelectionRefused:
    return SessionSelectionRefused(
        "recovery_required",
        f"session {candidate.session_id!r} needs recovery: its migration "
        "route is damaged; repair or reverse the migration",
    )


def _ambiguous(ref: str) -> SessionSelectionRefused:
    return SessionSelectionRefused(
        "ambiguous", f"{ref!r} matches more than one session; give more of the id"
    )


def _match(candidates: list[SessionCandidate], ref: str) -> SessionCandidate | None:
    """Exact ID first, then a unique ID prefix; more than one refuses."""
    exact = [c for c in candidates if c.session_id == ref]
    if len(exact) > 1:
        raise _ambiguous(ref)
    if exact:
        return exact[0]
    prefixed = [c for c in candidates if c.session_id.startswith(ref)]
    if len(prefixed) > 1:
        raise _ambiguous(ref)
    return prefixed[0] if prefixed else None


def _store_path(path: Path) -> SessionCandidate:
    """An exact store path opens that store in the workspace it binds; the
    writer validates the binding again under the lease. A path-bound store
    has no identity to expect (``""``)."""
    if os.path.islink(path):
        # The writer opens no store through a link.
        raise SessionSelectionRefused(
            "invalid", "a link to a session store; give the store's own path"
        )
    try:
        bound = exact_binding(path)
    except BindingUnreadable as unreadable:
        raise SessionSelectionRefused(
            unreadable.reason, _REFUSALS[unreadable.reason]
        ) from None
    except RouteRecoveryRequired:
        raise SessionSelectionRefused(
            "recovery_required",
            "the session store's route needs recovery; repair or "
            "reverse it with the migration controls",
        ) from None
    if not bound.routed and bound.session_id is not None:
        # A born-durable identity a DE41 route has taken since: the route
        # names that ID's session now, and the writer refuses this store's
        # binding as ``stale``.
        route = _route_of(bound.session_id)
        if route == "recovery_required":
            raise _route_recovery(bound.session_id)
        if route is not None:
            raise SessionSelectionRefused(
                "invalid",
                f"a migrated session now uses this store's id "
                f"{bound.session_id!r}; select the session by its id",
            )
    if bound.routed and bound.session_id is None:
        # A stage, or a store a reverse deselected: the writer opens it as
        # no session (``staged_import``).
        raise SessionSelectionRefused(
            "invalid",
            "an import stage, not a session; migrate or select the session by its id",
        )
    return SessionCandidate(
        bound.session_id or "",
        "sqlite",
        # The spelling the header binds is the one an open accepts.
        Path(bound.path) if bound.path else path,
        path,
        0.0,
        bound.workspace,
        generation=bound.generation,
    )


def _route_of(sid: str) -> object:
    """The DE41 route of ``sid`` read passively: ``None`` when there is none,
    else the route or, when it cannot be read, ``recovery_required``."""
    try:
        return read_route(sid, repair=False)
    except RouteRecoveryRequired:
        return "recovery_required"
    except WriterFenceUnavailable:
        return None


def _route_recovery(sid: str) -> SessionSelectionRefused:
    return SessionSelectionRefused(
        "recovery_required",
        f"session {sid!r} has a migration route but no usable session it "
        "selects is listed; repair or reverse it with the migration controls",
    )


def _looks_like_path(ref: str) -> bool:
    return (
        os.sep in ref
        or "/" in ref
        or "\\" in ref
        or ref.casefold().endswith((".jsonl", ".sqlite"))
    )


def _unreadable(ref: str) -> SessionSelectionRefused:
    return SessionSelectionRefused(
        "unreadable", f"{ref!r} cannot be read; fix its permissions"
    )


__all__ = [
    "LegacySession",
    "Selection",
    "SessionRequest",
    "SessionSelectionRefused",
    "select_legacy_session",
    "select_session",
    "session_request",
]
