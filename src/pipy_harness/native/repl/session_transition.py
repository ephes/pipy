"""Native owner for in-lifetime product-session transitions.

This deliberately contains no facade or transport imports.  It owns canonical
durable-path claims and composes the existing tree, extension-gate and history
rebuild callbacks supplied by the REPL wiring root.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pipy_harness.native.session_tree import NativeSessionTree


@dataclass(frozen=True, slots=True)
class ProductSessionTarget:
    session_id: str
    session_path: Path | None
    leaf_id: str | None


@dataclass(frozen=True, slots=True)
class ProductSessionTransitionResult:
    operation: Literal["fork", "clone", "import", "new", "switch"]
    status: Literal["completed", "refused"]
    active: ProductSessionTarget
    previous: ProductSessionTarget | None
    refusal: (
        Literal[
            "ephemeral_source",
            "missing_leaf",
            "unknown_entry",
            "extension_refusal",
            "lease_conflict",
        ]
        | None
    )


@dataclass(frozen=True, slots=True)
class ProductSessionTransitionFailure:
    operation: Literal["fork", "clone", "import", "new", "switch"]
    retained: ProductSessionTarget
    stage: Literal["load", "create", "publish", "rebuild"]
    published: bool


class ProductSessionTransitionError(RuntimeError):
    def __init__(self, failure: ProductSessionTransitionFailure) -> None:
        self.failure = failure
        super().__init__(
            f"product session {failure.operation} failed during {failure.stage}"
        )


_LEASE_LOCK = threading.Lock()
_LEASES: dict[Path, object] = {}


def _already_active(
    source: NativeSessionTree,
    previous: ProductSessionTarget,
    expected_id: str | None,
) -> ProductSessionTransitionResult:
    """Complete a switch to the active path only for the displayed session."""
    try:
        # The displayed session, or one written since, may have replaced the
        # active file; the cached tree alone cannot tell.
        source.require_identity(expected_id)
        source.require_writer()
    except (ValueError, OSError):
        raise ProductSessionTransitionError(
            ProductSessionTransitionFailure("switch", previous, "load", False)
        ) from None
    return ProductSessionTransitionResult(
        "switch", "completed", previous, previous, None
    )


class _CanonicalSessionLease:
    __slots__ = ("path", "_token", "owned_tree")

    def __init__(self, path: Path, token: object) -> None:
        self.path = path
        self.owned_tree: NativeSessionTree | None = None
        self._token: object | None = token

    def finish(self) -> None:
        with _LEASE_LOCK:
            token = self._token
            if token is None:
                return
            self._token = None
            if _LEASES.get(self.path) is token:
                del _LEASES[self.path]
            owned_tree, self.owned_tree = self.owned_tree, None
        if owned_tree is not None:
            owned_tree.close_writer()


class CanonicalSessionLeaseRegistry:
    @classmethod
    def claim_initial(cls, tree: NativeSessionTree) -> _CanonicalSessionLease | None:
        """Bind an admitted host tree, preserving caller ownership when borrowed."""
        if tree.path is None or not tree.persist:
            return None
        lease = cls.claim(tree.path)
        try:
            tree.require_writer()
            if tree.close_writer_with_session:
                lease.owned_tree = tree
            return lease
        except BaseException:
            lease.finish()
            raise

    @staticmethod
    def claim(path: Path) -> _CanonicalSessionLease:
        key = path.expanduser().resolve()
        token = object()
        with _LEASE_LOCK:
            if key in _LEASES:
                raise RuntimeError("persistent product session is already active")
            _LEASES[key] = token
        return _CanonicalSessionLease(key, token)


class CanonicalSessionLeaseSlot:
    """The sole mutable current-lease owner for one public lifetime."""

    __slots__ = ("_initial_bound", "_lock", "_current")

    def __init__(self, lease: _CanonicalSessionLease | None = None) -> None:
        self._lock = threading.Lock()
        self._current = lease
        self._initial_bound = lease is not None

    def bind_initial(self, lease: _CanonicalSessionLease | None) -> None:
        """Install the construction-time lease before a lifetime can start."""

        with self._lock:
            if self._initial_bound:
                raise RuntimeError("initial session lease is already bound")
            self._initial_bound = True
            self._current = lease

    def current_path(self) -> Path | None:
        with self._lock:
            return None if self._current is None else self._current.path

    def prepare(self, path: Path) -> "_LeaseHandoff":
        return _LeaseHandoff(self, CanonicalSessionLeaseRegistry.claim(path))

    def _publish(self, candidate: _CanonicalSessionLease) -> None:
        with self._lock:
            old = self._current
            self._current = candidate
        if old is not None:
            old.finish()

    def finish(self) -> None:
        with self._lock:
            current = self._current
            self._current = None
        if current is not None:
            current.finish()


class _LeaseHandoff:
    """Construction-thread, single-writer candidate claim before publication."""

    __slots__ = ("_slot", "lease", "_done")

    def __init__(
        self, slot: CanonicalSessionLeaseSlot, lease: _CanonicalSessionLease
    ) -> None:
        self._slot = slot
        self.lease = lease
        self._done = False

    def publish(self) -> None:
        if self._done:
            raise RuntimeError("candidate lease handoff is already complete")
        self._done = True
        self._slot._publish(self.lease)

    def abort(self) -> None:
        if not self._done:
            self._done = True
            self.lease.finish()


def target_for(tree: NativeSessionTree) -> ProductSessionTarget:
    return ProductSessionTarget(tree.header.id, tree.path, tree.leaf_id)


SessionLifecycleReason = Literal["new", "resume", "fork"]

_REASONS: dict[str, SessionLifecycleReason] = {
    "new": "new",
    "switch": "resume",
    "import": "resume",
    "fork": "fork",
    "clone": "fork",
}


def _no_lifecycle(_reason: SessionLifecycleReason, _path: Path | None) -> None:
    return None


def rebuild_replaced_session(
    rebuild_history: Callable[[], None],
    sync_settings: Callable[[], None],
    reset_registrations: Callable[[], None],
    replace_mcp: Callable[[], None],
) -> None:
    """A published session replacement: history, model and thinking, the
    extensions' registrations, then the MCP servers.

    Pi creates a whole runtime for ``/resume``, ``/fork``, ``/clone``,
    ``/new`` and import, which restores the session's model and level
    (``core/sdk.ts``), loads the extensions again and closes and starts its
    MCP servers again. pipy keeps its extensions loaded and forgets what
    they registered after loading (tools, tool renderer resolvers, MCP
    servers), so the servers start from what they registered while
    loading; the transition coordinator runs this after publishing.
    """

    rebuild_history()
    sync_settings()
    reset_registrations()
    replace_mcp()


@dataclass(frozen=True, slots=True)
class SessionTransitionCoordinator:
    """Typed true-idle transition port, composed from existing owners.

    A replacement that passed its gates tells the extensions as Pi's
    ``AgentSessionRuntime`` does: ``session_shutdown`` with the reason and
    the file of the session that follows, just before the tree is
    published (the callback also delivers what the handlers sent to the
    outgoing session), and ``session_start`` with the reason and the file of the
    session before, once the history, settings and tools of the new session
    are in place (``session_shutdown(reason, target)``,
    ``session_start(reason, previous)``). A refused or failed gate sends
    neither.
    """

    workspace: Path
    get_tree: Callable[[], NativeSessionTree]
    set_tree: Callable[[NativeSessionTree], None]
    session_before_fork: Callable[[str | None], bool]
    session_before_switch: Callable[[str], bool]
    rebuild: Callable[[], None]
    clear_extension_inputs: Callable[[], None]
    session_shutdown: Callable[[SessionLifecycleReason, Path | None], None] = (
        _no_lifecycle
    )
    session_start: Callable[[SessionLifecycleReason, Path | None], None] = _no_lifecycle

    def _replace_tree(
        self,
        operation: Literal["fork", "clone", "import", "new", "switch"],
        candidate: NativeSessionTree,
    ) -> None:
        """``session_shutdown``, then the candidate becomes the session."""

        self.session_shutdown(_REASONS[operation], candidate.path)
        self.set_tree(candidate)

    def _rebuild(
        self,
        operation: Literal["fork", "clone", "import", "new", "switch"],
        previous: ProductSessionTarget,
    ) -> None:
        """The new session's state, then ``session_start``."""

        self.rebuild()
        self.clear_extension_inputs()
        self.session_start(_REASONS[operation], previous.session_path)

    def new_external(
        self, *, leases: CanonicalSessionLeaseSlot
    ) -> ProductSessionTransitionResult:
        """Create and adopt one empty persistent tree at external true idle."""

        return self._new(
            leases=leases,
            before_switch=self.session_before_switch,
            allow_ephemeral=False,
            translate_failures=True,
        )

    def new_terminal(
        self,
        *,
        leases: CanonicalSessionLeaseSlot,
        before_switch: Callable[[str], bool],
    ) -> ProductSessionTransitionResult:
        """Replace the terminal tree through its presentation-aware gate."""

        return self._new(
            leases=leases,
            before_switch=before_switch,
            allow_ephemeral=True,
            translate_failures=False,
        )

    def new_admitted(  # pragma: no cover - future D6b3 private seam
        self, *, leases: CanonicalSessionLeaseSlot
    ) -> ProductSessionTransitionResult:
        """Use after a future transport has retained its exact control claim."""

        return self._new(
            leases=leases,
            before_switch=self.session_before_switch,
            allow_ephemeral=False,
            translate_failures=True,
        )

    def _new(  # noqa: C901
        self,
        *,
        leases: CanonicalSessionLeaseSlot,
        before_switch: Callable[[str], bool],
        allow_ephemeral: bool,
        translate_failures: bool,
    ) -> ProductSessionTransitionResult:

        box: list[ProductSessionTransitionResult] = []
        error: list[BaseException] = []

        def work() -> None:  # noqa: C901
            try:
                source = self.get_tree()
                previous = target_for(source)
                if source.path is None or not source.persist:
                    if not allow_ephemeral:
                        box.append(
                            ProductSessionTransitionResult(
                                "new", "refused", previous, None, "ephemeral_source"
                            )
                        )
                        return
                    if leases.current_path() is not None:
                        raise ProductSessionTransitionError(
                            ProductSessionTransitionFailure(
                                "new", previous, "publish", False
                            )
                        )
                    if not before_switch("new"):
                        box.append(
                            ProductSessionTransitionResult(
                                "new", "refused", previous, None, "extension_refusal"
                            )
                        )
                        return
                    if translate_failures:
                        try:
                            candidate = NativeSessionTree.create(
                                self.workspace, persist=False
                            )
                        except BaseException:  # noqa: BLE001 - typed public failure
                            raise ProductSessionTransitionError(
                                ProductSessionTransitionFailure(
                                    "new", previous, "create", False
                                )
                            ) from None
                    else:
                        candidate = NativeSessionTree.create(
                            self.workspace, persist=False
                        )
                    self._publish_ephemeral_and_rebuild(
                        candidate, previous, translate_failures=translate_failures
                    )
                    box.append(
                        ProductSessionTransitionResult(
                            "new", "completed", target_for(candidate), previous, None
                        )
                    )
                    return
                source_path = source.path.expanduser().resolve()
                if leases.current_path() != source_path:
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            "new", previous, "publish", False
                        )
                    )
                if not before_switch("new"):
                    box.append(
                        ProductSessionTransitionResult(
                            "new", "refused", previous, None, "extension_refusal"
                        )
                    )
                    return
                if translate_failures:
                    try:
                        candidate = NativeSessionTree.create(
                            self.workspace, session_dir=source_path.parent
                        )
                    except BaseException:  # noqa: BLE001 - typed public failure
                        raise ProductSessionTransitionError(
                            ProductSessionTransitionFailure(
                                "new", previous, "create", False
                            )
                        ) from None
                else:
                    candidate = NativeSessionTree.create(
                        self.workspace, session_dir=source_path.parent
                    )
                candidate_path = candidate.path
                if candidate_path is None:
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            "new", previous, "create", False
                        )
                    )
                try:
                    handoff = leases.prepare(candidate_path)
                except RuntimeError:
                    box.append(
                        ProductSessionTransitionResult(
                            "new", "refused", previous, None, "lease_conflict"
                        )
                    )
                    return
                self._publish_and_rebuild(
                    candidate,
                    previous,
                    operation="new",
                    handoff=handoff,
                    translate_failures=translate_failures,
                )
                box.append(
                    ProductSessionTransitionResult(
                        "new", "completed", target_for(candidate), previous, None
                    )
                )
            except BaseException as exc:  # noqa: BLE001 - preserve typed error
                error.append(exc)

        work()
        if error:
            raise error[0]
        return box[0]

    def _publish_ephemeral_and_rebuild(
        self,
        candidate: NativeSessionTree,
        previous: ProductSessionTarget,
        *,
        translate_failures: bool,
    ) -> None:
        try:
            self._replace_tree("new", candidate)
        except BaseException:  # noqa: BLE001 - preserve terminal failure
            if not translate_failures:
                raise
            raise ProductSessionTransitionError(
                ProductSessionTransitionFailure("new", previous, "publish", False)
            ) from None
        try:
            self._rebuild("new", previous)
        except BaseException:  # noqa: BLE001 - preserve terminal failure
            if not translate_failures:
                raise
            raise ProductSessionTransitionError(
                ProductSessionTransitionFailure(
                    "new", target_for(candidate), "rebuild", True
                )
            ) from None

    def switch_external(
        self, session_path: Path, *, leases: CanonicalSessionLeaseSlot
    ) -> ProductSessionTransitionResult:
        """Strict-load and adopt one exact durable target at external true idle."""

        return self._switch(
            session_path, leases=leases, before_switch=self.session_before_switch
        )

    def switch_terminal(
        self,
        session_path: Path,
        *,
        expected_id: str | None = None,
        leases: CanonicalSessionLeaseSlot,
        before_switch: Callable[[str], bool],
    ) -> ProductSessionTransitionResult:
        """Adopt a terminal-resolved target with its presentation-aware gate."""

        return self._switch(
            session_path,
            leases=leases,
            before_switch=before_switch,
            expected_id=expected_id,
        )

    def switch_admitted(  # pragma: no cover - future D6b3 private seam
        self, session_path: Path, *, leases: CanonicalSessionLeaseSlot
    ) -> ProductSessionTransitionResult:
        """Use after a future transport has retained its exact control claim."""

        return self._switch(
            session_path, leases=leases, before_switch=self.session_before_switch
        )

    def import_terminal(
        self,
        *,
        leases: CanonicalSessionLeaseSlot,
        before_switch: Callable[[], bool],
        stage: Callable[[], NativeSessionTree | None],
    ) -> ProductSessionTransitionResult | None:
        """Adopt a terminal-staged persistent import through the current slot.

        Terminal presentation owns confirmation, the detailed hook target, and
        permissive file staging.  This owner only validates the current source
        slot before that hook, then claims and state-first publishes its staged
        durable candidate.
        """

        source = self.get_tree()
        previous = target_for(source)
        source_path = (
            source.path.expanduser().resolve()
            if source.path is not None and source.persist
            else None
        )
        if source_path is None:
            if leases.current_path() is not None:
                raise ProductSessionTransitionError(
                    ProductSessionTransitionFailure(
                        "import", previous, "publish", False
                    )
                )
        elif leases.current_path() != source_path:
            raise ProductSessionTransitionError(
                ProductSessionTransitionFailure("import", previous, "publish", False)
            )
        if not before_switch():
            return ProductSessionTransitionResult(
                "import", "refused", previous, None, "extension_refusal"
            )

        candidate = stage()
        if candidate is None:
            return None
        candidate_path = candidate.path
        if candidate_path is None or not candidate.persist:
            raise ProductSessionTransitionError(
                ProductSessionTransitionFailure("import", previous, "create", False)
            )
        try:
            handoff = leases.prepare(candidate_path)
        except RuntimeError:
            return ProductSessionTransitionResult(
                "import", "refused", previous, None, "lease_conflict"
            )
        self._publish_and_rebuild(
            candidate,
            previous,
            operation="import",
            handoff=handoff,
            translate_failures=False,
        )
        return ProductSessionTransitionResult(
            "import", "completed", target_for(candidate), previous, None
        )

    def _switch(
        self,
        session_path: Path,
        *,
        expected_id: str | None = None,
        leases: CanonicalSessionLeaseSlot,
        before_switch: Callable[[str], bool],
    ) -> ProductSessionTransitionResult:

        target_path = session_path.expanduser().resolve()
        box: list[ProductSessionTransitionResult] = []
        error: list[BaseException] = []

        def work() -> None:  # noqa: C901
            try:
                source = self.get_tree()
                previous = target_for(source)
                source_path = (
                    source.path.expanduser().resolve()
                    if source.path is not None and source.persist
                    else None
                )
                if source_path == target_path:
                    box.append(_already_active(source, previous, expected_id))
                    return
                if leases.current_path() != source_path:
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            "switch", previous, "publish", False
                        )
                    )
                if not before_switch(str(target_path)):
                    box.append(
                        ProductSessionTransitionResult(
                            "switch", "refused", previous, None, "extension_refusal"
                        )
                    )
                    return
                try:
                    handoff = leases.prepare(target_path)
                except RuntimeError:
                    box.append(
                        ProductSessionTransitionResult(
                            "switch", "refused", previous, None, "lease_conflict"
                        )
                    )
                    return
                try:
                    candidate = NativeSessionTree.open(handoff.lease.path, strict=True)
                    handoff.lease.owned_tree = candidate
                    candidate.require_identity(expected_id)
                    header_cwd = Path(candidate.header.cwd)
                    if (
                        not header_cwd.is_absolute()
                        or header_cwd.expanduser().resolve() != self.workspace
                    ):
                        raise ValueError("native session workspace does not match")
                except BaseException:  # noqa: BLE001 - translate public failure
                    handoff.abort()
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            "switch", previous, "load", False
                        )
                    ) from None
                self._publish_and_rebuild(
                    candidate, previous, operation="switch", handoff=handoff
                )
                box.append(
                    ProductSessionTransitionResult(
                        "switch", "completed", target_for(candidate), previous, None
                    )
                )
            except BaseException as exc:  # noqa: BLE001 - preserve typed error
                error.append(exc)

        work()
        if error:
            raise error[0]
        return box[0]

    def _publish_and_rebuild(
        self,
        candidate: NativeSessionTree,
        previous: ProductSessionTarget,
        *,
        operation: Literal["import", "new", "switch"],
        handoff: _LeaseHandoff,
        translate_failures: bool = True,
    ) -> None:
        handoff.lease.owned_tree = candidate
        try:
            self._replace_tree(operation, candidate)
        except BaseException:  # noqa: BLE001 - preserve terminal failure
            handoff.abort()
            if not translate_failures:
                raise
            raise ProductSessionTransitionError(
                ProductSessionTransitionFailure(operation, previous, "publish", False)
            ) from None
        handoff.publish()
        try:
            self._rebuild(operation, previous)
        except BaseException:  # noqa: BLE001 - preserve terminal failure
            if not translate_failures:
                raise
            raise ProductSessionTransitionError(
                ProductSessionTransitionFailure(
                    operation, target_for(candidate), "rebuild", True
                )
            ) from None

    def fork_external(
        self,
        entry_id: str | None,
        *,
        operation: Literal["fork", "clone"],
        leases: CanonicalSessionLeaseSlot,
    ) -> ProductSessionTransitionResult:
        """Use the facade's completed synchronous drive as the idle proof.

        No queue/admission guard is held while callbacks, I/O, lease work, tree
        publication, or history rebuild occur.
        """
        return self._fork(
            entry_id,
            operation=operation,
            leases=leases,
            before_fork=self.session_before_fork,
            translate_failures=True,
        )

    def fork_terminal(
        self,
        entry_id: str | None,
        *,
        operation: Literal["fork", "clone"],
        leases: CanonicalSessionLeaseSlot,
        before_fork: Callable[[str | None], bool],
    ) -> ProductSessionTransitionResult:
        """Fork through the terminal's presentation-aware extension gate."""

        return self._fork(
            entry_id,
            operation=operation,
            leases=leases,
            before_fork=before_fork,
            translate_failures=False,
        )

    def fork_admitted(  # pragma: no cover - future D6b3 private seam
        self,
        entry_id: str | None,
        *,
        operation: Literal["fork", "clone"],
        leases: CanonicalSessionLeaseSlot,
    ) -> ProductSessionTransitionResult:
        """Use after a future transport has retained its exact control claim."""
        return self._fork(
            entry_id,
            operation=operation,
            leases=leases,
            before_fork=self.session_before_fork,
            translate_failures=True,
        )

    def _fork(  # noqa: C901
        self,
        entry_id: str | None,
        *,
        operation: Literal["fork", "clone"],
        leases: CanonicalSessionLeaseSlot,
        before_fork: Callable[[str | None], bool],
        translate_failures: bool,
    ) -> ProductSessionTransitionResult:
        box: list[ProductSessionTransitionResult] = []
        error: list[BaseException] = []

        def work() -> None:  # noqa: C901
            try:
                source = self.get_tree()
                previous = target_for(source)
                if source.path is None or not source.persist:
                    box.append(
                        ProductSessionTransitionResult(
                            operation, "refused", previous, None, "ephemeral_source"
                        )
                    )
                    return
                source_path = source.path.expanduser().resolve()
                if leases.current_path() != source_path:
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            operation, previous, "publish", False
                        )
                    )
                if entry_id is None:
                    selected = source.leaf_id
                    if selected is None:
                        box.append(
                            ProductSessionTransitionResult(
                                operation, "refused", previous, None, "missing_leaf"
                            )
                        )
                        return
                else:
                    selected = entry_id
                    if not source.has_entry(selected):
                        box.append(
                            ProductSessionTransitionResult(
                                operation, "refused", previous, None, "unknown_entry"
                            )
                        )
                        return
                if not before_fork(selected):
                    box.append(
                        ProductSessionTransitionResult(
                            operation, "refused", previous, None, "extension_refusal"
                        )
                    )
                    return
                if translate_failures:
                    try:
                        child = NativeSessionTree.fork_from_snapshot(
                            source,
                            self.workspace,
                            leaf_id=selected,
                            session_dir=source_path.parent,
                        )
                    except BaseException:  # noqa: BLE001 - translated at public boundary
                        raise ProductSessionTransitionError(
                            ProductSessionTransitionFailure(
                                operation, previous, "create", False
                            )
                        ) from None
                else:
                    child = NativeSessionTree.fork_from_snapshot(
                        source,
                        self.workspace,
                        leaf_id=selected,
                        session_dir=source_path.parent,
                    )
                child_path = child.path
                if child_path is None:
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            operation, previous, "create", False
                        )
                    )
                try:
                    handoff = leases.prepare(child_path)
                except RuntimeError:
                    box.append(
                        ProductSessionTransitionResult(
                            operation, "refused", previous, None, "lease_conflict"
                        )
                    )
                    return
                handoff.lease.owned_tree = child
                try:
                    self._replace_tree(operation, child)
                except BaseException:  # noqa: BLE001 - translated at public boundary
                    handoff.abort()
                    if not translate_failures:
                        raise
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            operation, previous, "publish", False
                        )
                    ) from None
                handoff.publish()
                try:
                    self._rebuild(operation, previous)
                except BaseException:  # noqa: BLE001 - translated at public boundary
                    if not translate_failures:
                        raise
                    raise ProductSessionTransitionError(
                        ProductSessionTransitionFailure(
                            operation, target_for(child), "rebuild", True
                        )
                    ) from None
                box.append(
                    ProductSessionTransitionResult(
                        operation, "completed", target_for(child), previous, None
                    )
                )
            except BaseException as exc:  # noqa: BLE001 - preserve callback error
                error.append(exc)

        work()
        if error:
            raise error[0]
        return box[0]
