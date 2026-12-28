"""The store behind a durable product session: created and bound, or opened
and checked, before the session exists.

A product store's header (``native/durable/product_binding.py``) binds its
path, workspace, model selection, tool catalog and request template. This
module writes that header (:func:`create_store`, :func:`create_bound_store`,
:func:`memory_store`) and proves it at an open under the writer lease
(:func:`open_store`): the binding, a migrated history's route and seed, the
ordinary binding's tool catalog (DE44p) and the open-time repairs. What an
open finds is one :class:`ProductStore`; ``DurableProductSession`` takes it
from there and never opens or creates a store itself.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar, cast

from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
    snapshot_provider_request,
)
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.tools.base import ToolDefinition

from .native.durable.bash_guard import BackgroundBashJob
from .native.durable.canonical_codec import decode_canonical, encode_canonical
from .native.durable.fit_images import fit_images_extension
from .native.durable.generation import check_seed_anchors
from .native.durable.inspection_read import entries, tasks
from .native.durable.inspection_values import InspectionError
from .native.durable.legacy_import import import_record
from .native.durable.ownership import StoreGuardHeld, StoreOwnedElsewhere
from .native.durable.product_acquisition import acquire
from .native.durable.product_activity import (
    Binding,
    binding_option,
    mark_writer,
    require_binding,
)
from .native.durable.product_binding import (
    _SESSION_ID,
    adopt_initial,
    header,
    link_legacy_retries,
    select_run,
    settle_stranded_run,
)
from .native.durable.product_settings import stored as stored_settings
from .native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
    DurableRunSelection,
    UnsupportedDurableCapability,
)
from .native.durable.recovery_catalog import HEADER, RecoveryCatalog
from .native.durable.reports import OnReport, Report, safe_report
from .native.durable.resolution_values import ResolutionError
from .native.durable.session import SessionClosedError
from .native.durable.session_core import Session, SyncTx
from .native.durable.sqlite import open_sqlite_storage
from .native.durable.storage import Storage
from .native.durable.tasks import Task
from .native.durable.tool_execution import (
    ToolRegistration,
    _capture_tool,
    _Tool,
    builtin_registrations,
)
from .native.durable.tool_execution import (
    _tool_definition as captured_definition,
)
from .native.durable.tool_resolution import catalog_registrations
from .native.durable.tool_values import _model_declaration

T = TypeVar("T")
Tree = dict[str, Any]

# DE44c: the header of an ephemeral product binds this path, which can never
# name a file (``/dev/null`` is no directory); nothing opens it.
MEMORY_PATH = Path("/dev/null/pipy-memory-session")


# Whether an open may change the model of a store bound to another one than its
# profile's: never, only the API of the same model, or to any model.
ModelSwitch = Literal["no", "api", "model"]


def store_paths(path: Path, workspace: Path) -> tuple[Path, Path]:
    if type(path) is not type(Path()) or type(workspace) is not type(Path()):
        raise DurableProductError("invalid_request")
    # Preserve the database basename for the existing owner's symlink/hardlink
    # checks; only directory aliases are canonicalized here.
    return path.absolute().parent.resolve() / path.name, workspace.resolve()


def tool_definition(
    tools: Mapping[str, ToolRegistration] | None,
    workspace: Path,
    agent: AgentSource | None = None,
) -> _Tool:
    try:
        # DE24e2b: the agent registry's executable tools join the catalog.
        registrations = catalog_registrations(
            builtin_registrations() if tools is None else tools, agent
        )
        # Without an agent no registry brings the hook that fits images (B38).
        # The built-in tools stay out: ``read`` fits its own images.
        callers = {
            name: each.auto_resize
            for name, each in registrations.items()
            if not each.implementation.startswith("pipy.native.")
        }
        return _capture_tool(
            registrations,
            workspace_root=workspace,
            own=(fit_images_extension(only=callers),) if callers else (),
        )
    except Exception:  # noqa: BLE001 - private registration payloads stay private
        raise UnsupportedDurableCapability from None


def tool_tree(definition: Task[Any, Any, Any]) -> Tree:
    assert definition.support is not None
    return definition.support.to_tree()


def bound_template(
    profile: DurableProviderProfile,
    workspace: Path,
    tool: Task[Any, Any, Any],
    request_template: AgentProviderRequestSnapshot | None,
    system_prompt: str = "",
) -> AgentProviderRequestSnapshot:
    try:
        advertised = tuple(
            cast(ToolDefinition, decode_canonical(raw["advertised"]))
            for raw in tool_tree(tool)["tools"].values()
        )
        if request_template is None:
            request_template = snapshot_provider_request(
                ProviderRequest(
                    system_prompt,
                    "",
                    profile._selection[0],
                    profile._selection[1],
                    workspace,
                    available_tools=advertised,
                )
            )
        # Canonical ingress rejects live callbacks and preserves equality-excluded fields.
        result = decode_canonical(encode_canonical(request_template))
        if type(result) is not AgentProviderRequestSnapshot:
            raise UnsupportedDurableCapability
        request = result.request
        if (
            request.cwd != workspace
            or request.session_id is not None
            or request.user_prompt
            or request.messages
            or (request.provider_name, request.model_id) != profile._selection[:2]
            or tuple(_model_declaration(tool) for tool in request.available_tools)
            != tuple(_model_declaration(tool) for tool in advertised)
        ):
            raise UnsupportedDurableCapability
        check_seed_anchors(request)
        return result
    except Exception:  # noqa: BLE001 - no request contents in errors
        raise UnsupportedDurableCapability from None


def _session_id_option(session_id: object) -> None:
    """DE44a: a born-durable store's outer identity, a safe native ID or none."""
    if session_id is not None and (
        type(session_id) is not str or not _SESSION_ID.fullmatch(session_id)
    ):
        raise DurableProductError("invalid_request")


def agent_option(agent: object) -> None:
    """DE25c: an exact agent source or none, refused before any store."""
    if agent is not None and type(agent) is not AgentSource:
        raise UnsupportedDurableCapability


@dataclass(frozen=True, slots=True)
class ProductStore:
    """An open store and what its header bound the session to."""

    session: Session
    path: Path
    workspace: Path
    tool: _Tool
    conversation_id: int
    # The agent the session runs with, and the pair the open was given: the
    # selection's and the history agent (a transition opens with them).
    agent: AgentSource | None = None
    agents: tuple[AgentSource | None, AgentSource | None] = (None, None)
    # DE43c5: the stored settings, read at the open.
    configured: Tree = field(default_factory=dict)
    # A migrated native session (DE41) that is not seeded yet: the proven
    # seed entry its first admission appends, or the reason its imported
    # history cannot become a model context (no input or run then).
    legacy_seed: Tree | None = None
    imported_refusal: str | None = None
    # The ordinary binding (DE44p): a store bound with another catalog
    # takes this open's at the next run boundary.
    rebinds: bool = False
    # The store is bound to another model than the open's profile, which the
    # open may switch it to: the session does so before it is returned.
    switching: bool = False

    def header(self) -> Tree:
        """The committed header, its binding proved again (on the line)."""
        return header(self.session._owner.storage, self.path, self.workspace)

    def live_tasks(self) -> bool:
        """Whether any task is not terminal (on the line)."""
        return any(
            row["state"]["status"] != "terminal"
            for row in tasks(self.session._owner.storage)
        )


def product_error(error: BaseException) -> DurableProductError:
    """``error`` as the payload-free refusal a caller sees."""
    if isinstance(error, DurableProductError):
        return DurableProductError(error.code, reason=error.reason)
    if isinstance(error, (InspectionError, ResolutionError)):
        return DurableProductError(error.code)
    if isinstance(error, SessionClosedError):
        return DurableProductError("closed")
    return DurableProductError()


async def _acquire(
    opener: Callable[[], Storage],
    setup: Callable[[Session], T],
    on_report: OnReport | None,
) -> tuple[Session, T]:
    binding: list[T] = []
    try:
        session = await acquire(
            opener, lambda owner: binding.append(setup(owner)), on_report
        )
        return session, binding[0]
    except StoreGuardHeld as error:
        raise DurableProductError("store_guard_held", guard=error) from None
    except StoreOwnedElsewhere:
        # Another process owns the store as writer (DE44g): the refusal
        # names it, as inspection and the viewer do. Other ownership
        # failures (a lock file replaced meanwhile) stay ``unavailable``.
        raise DurableProductError("busy") from None
    except DurableProductError:
        raise
    except Exception:  # noqa: BLE001 - storage failures never expose paths or payloads
        raise DurableProductError from None


async def _acquire_existing(
    path: Path, setup: Callable[[Session], T], on_report: OnReport | None
) -> tuple[Session, T]:
    def warn(text: str) -> None:
        error = BackgroundBashJob(text)
        safe_report(on_report, Report("host_error", error, callback="env"))

    try:
        return await _acquire(
            lambda: open_sqlite_storage(
                str(path),
                mode="open",
                schema_policy="validate_current",
                # Without a sink nobody would read the warning: refused then.
                on_background_job=None if on_report is None else warn,
            ),
            setup,
            on_report,
        )
    except DurableProductError:
        if not os.path.lexists(path):
            # A missing store a DE41 route selects needs recovery.
            _refuse_routed_path(path)
        raise


def _create_binding(
    tx: SyncTx,
    path: Path,
    workspace: Path,
    profile: DurableProviderProfile,
    definition: Task[Any, Any, Any],
    template: AgentProviderRequestSnapshot,
    legacy_import: str | None = None,
    session_id: str | None = None,
) -> int:
    draft = tx.doc(HEADER)
    conversation = tx.create_conversation({"kind": "ownerless"})
    marker = {} if legacy_import is None else {"legacy_import": legacy_import}
    if session_id is not None:
        marker["session_id"] = session_id
    draft.update(
        {
            **marker,
            "version": 1,
            "path": str(path),
            "workspace": str(workspace),
            "conversation": conversation.id,
            "selection": list(profile._selection),
            "tools": tool_tree(definition),
            "template": encode_canonical(template),
            "initial_entry": None,
            "initial_generation": None,
        }
    )
    return conversation.id


def _binding_inputs(
    path: Path,
    workspace: Path,
    profile: DurableProviderProfile,
    request_template: AgentProviderRequestSnapshot | None,
    tools: Mapping[str, ToolRegistration] | None,
    agent: AgentSource | None = None,
    system_prompt: str = "",
) -> tuple[Path, Path, _Tool, Task[Any, Any, Any], AgentProviderRequestSnapshot]:
    if type(profile) is not DurableProviderProfile or profile._unbound:
        raise UnsupportedDurableCapability
    path, workspace = store_paths(path, workspace)
    tool = tool_definition(tools, workspace, agent)
    definition = captured_definition(tool)
    template = bound_template(
        profile, workspace, definition, request_template, system_prompt
    )
    return path, workspace, tool, definition, template


def create_bound_store(
    storage_path: Path,
    bound_path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    request_template: AgentProviderRequestSnapshot | None,
    tools: Mapping[str, ToolRegistration] | None,
    legacy_import: str | None = None,
    extra: Callable[[SyncTx], None] = lambda _tx: None,
    session_id: str | None = None,
    agent: AgentSource | None = None,
    system_prompt: str = "",
) -> Path:
    """Create a closed store at ``storage_path`` whose header binds ``bound_path``.

    The header names either the imported session in ``legacy_import``, which
    product openers of every version refuse until its route selects it, or
    a born-durable session's outer ``session_id`` (DE44a), which openers
    that predate the key refuse; exactly one of them is given.

    Synchronous and off the event loop. The header and ``extra`` commit
    together; the canonical bound path is returned. ``storage_path`` must be
    a private name that no product open uses.
    """
    if (legacy_import is None) == (session_id is None):
        raise DurableProductError("invalid_request")
    _session_id_option(session_id)
    agent_option(agent)
    bound, workspace, _tool, definition, template = _binding_inputs(
        bound_path, workspace, profile, request_template, tools, agent, system_prompt
    )
    raw = open_sqlite_storage(str(storage_path), mode="create", durability="full")
    try:
        session = Session(raw)
    except BaseException:
        raw.close()
        raise
    try:

        def create(tx: SyncTx) -> None:
            _create_binding(
                tx,
                bound,
                workspace,
                profile,
                definition,
                template,
                legacy_import,
                session_id,
            )
            extra(tx)

        session.commit(create)
    finally:
        session.close()
    return bound


def unseeded(value: Tree) -> bool:
    """An imported store before its first admission (DE41)."""
    return "legacy_import" in value and "legacy_seed" not in value


def system_rows(storage: Storage, value: Tree) -> bool:
    """Whether the bound conversation's history has ``pi.system`` entries
    (an agent's prompt sections and tool declarations) or imported system
    messages, which an agent adopts without writing one (DE44r). A child's
    copied system messages (DE44q) count as its parent's did, and a child
    whose parent's history had them is marked so (``history_agent``, also
    when its copied context has none, as after a reset): the child binds
    the agent its parent binds, so it sends the parent's request."""
    from .native.agent.messages import AgentSystemMessage
    from .native.durable.canonical_codec import decode_canonical
    from .native.durable.context import SYSTEM_KIND
    from .native.durable.legacy_import import CHILD_KIND
    from .native.legacy_seed import SeedRefused, imported_transcript, seed_draft

    if value.get("history_agent") is True:
        return True
    for record in entries(storage, value["conversation"]).values():
        row = cast(Tree, record.to_tree())
        if row["kind"] == SYSTEM_KIND or (
            row["kind"] == CHILD_KIND
            and type(decode_canonical(row["model"][0])) is AgentSystemMessage
        ):
            return True

    def draft() -> Tree | None:
        try:
            return seed_draft(storage)[0]
        except SeedRefused:
            return None

    imported = imported_transcript(storage, value, value["conversation"], draft)
    return any(type(message) is AgentSystemMessage for message in imported)


def _seeding(
    storage: Storage, value: Tree, path: Path, *, agent: bool
) -> Tree | str | None:
    """For an activated store not seeded yet, its proven seed entry or why
    its imported history cannot be seeded (DE41); else nothing. With an
    ``agent`` it adopts the imported declarations (DE44r)."""
    from .native.legacy_seed import SeedRefused, legacy_seed

    if not _imported(storage, value, path) or "legacy_seed" in value:
        return None
    try:
        return legacy_seed(storage, value, agent=agent)
    except SeedRefused as refused:
        return refused.reason


class HistoryNotProjectable(DurableProductError):
    """The ordinary JSON mode's open (DE44d) found committed history the
    event projection cannot show (a fork's inherited history); raised
    after the open-time repairs and before the activity marker, an
    ``incompatible`` refusal."""

    def __init__(self) -> None:
        super().__init__("incompatible")


def _other_model(
    profile: DurableProviderProfile | None, value: Tree, switch_model: ModelSwitch
) -> bool:
    """Whether the store is bound to another model than ``profile``'s,
    which only an open that may switch it accepts."""
    if profile is None or list(profile._selection) == value["selection"]:
        return False
    if switch_model == "no":
        raise DurableProductError("incompatible")
    if switch_model == "api" and value["selection"][:2] != list(profile._selection[:2]):
        # Another process switched the session after this start read its model.
        raise SessionModelRefused(value["selection"], "this session now uses")
    return True


def _no_unfinished_run(storage: Storage, value: Tree, switching: bool) -> None:
    """Refuse ``switching`` the model under a run that still needs it."""
    if switching and any(
        row["state"]["status"] != "terminal" for row in tasks(storage)
    ):
        raise SessionModelRefused(
            value["selection"], "an unfinished run needs this session's model"
        )


def _projectable(storage: Storage, conversation_id: int, required: bool) -> None:
    if not required:
        return
    from .native.durable.completed_values import capture
    from .native.durable.event_projection import CommittedEventProjection

    class _Drop:
        def emit(self, event: object) -> None:
            return None

    # A capture failure keeps its own error; only a readable snapshot the
    # projection rejects is ``HistoryNotProjectable``.
    snapshot = capture(storage, conversation_id)
    try:
        CommittedEventProjection(conversation_id, _Drop()).apply(snapshot)
    except ValueError:
        raise HistoryNotProjectable from None


class SessionModelRefused(DurableProductError):
    """An open refused because of the model the store is bound to: an
    ``incompatible`` refusal whose ``detail`` says why and names it."""

    def __init__(self, selection: Sequence[str], why: str) -> None:
        from .native.session_tree_commands import sanitize_label_text

        super().__init__("incompatible")
        model = sanitize_label_text(f"{selection[0]}/{selection[1]}")
        self.detail = f"{self.code}: {why} {model}"


def open_refusal(error: Any) -> str:
    """What a route prints for a refusal (an error with a ``code``): the
    code, and the reason where the session's model is the reason."""
    refused = error.detail if isinstance(error, SessionModelRefused) else error.code
    return str(refused)


class ToolCatalogNotBound(DurableProductError):
    """The ordinary binding's open (DE44c) found a store without the
    ordinary tool stops (DE44i: a store the explicit SDK created with tools)
    whose catalog has tools or differs from the open's (an ordinary store
    takes another catalog at its next run boundary, DE44p); raised before
    any session write, an ``incompatible`` refusal."""

    def __init__(self) -> None:
        super().__init__("incompatible")


def _bound_tools(
    value: Tree, tool: _Tool, required: bool, storage: Storage
) -> Tree | None:
    """The ordinary binding's catalog check: the catalog to rebind the
    store to at a run boundary (DE44p), ``None`` when it is the store's."""
    if not required:
        return None
    from .native.durable.tool_stops import stored

    try:
        current = tool_tree(captured_definition(tool))
        same = RecoveryCatalog.capture(value, current).unchanged
        # Tools run on the ordinary binding only under its stored stops: a
        # store without them (the explicit SDK's) keeps its catalog.
        ordinary = stored(storage) is not None
    except (ValueError, TypeError, KeyError, DurableProductError):
        raise ToolCatalogNotBound from None
    if same and (ordinary or not current["tools"]):
        return None
    if not ordinary:
        raise ToolCatalogNotBound
    return current


def _open_catalog(
    tx: SyncTx,
    storage: Storage,
    value: Tree,
    tool: _Tool,
    required: bool,
    agents: tuple[AgentSource | None, AgentSource | None],
) -> AgentSource | None:
    """At an open (DE44p): the ordinary binding's catalog check and, when
    the store is idle, its rebind; the agent the session runs with (the
    history agent for a store whose history carries ``pi.system`` entries,
    when the selection binds none)."""
    current = _bound_tools(value, tool, required, storage)
    if current is not None:
        rebind_idle(tx.doc(HEADER), storage, value, current)
    agent, history_agent = agents
    if agent is None and history_agent is not None and system_rows(storage, value):
        return history_agent
    return agent


def rebind_idle(
    header: Any, storage: Storage, value: Tree, current: Tree, *, seeding: bool = False
) -> bool:
    """Rebind the catalog when no run is live (DE44p); else the rebind
    waits for the next run boundary. A compaction offers no tools, so a
    live one does not hold it back. An imported store not seeded yet is
    rebound only by its ``seeding`` admission, whose commit writes first."""
    from .native.durable.catalog_rebinding import rebind_catalog

    rows = tasks(storage)
    if (unseeded(value) and not seeding) or any(
        row["state"]["status"] != "terminal" and row["kind"] != "pi.compaction"
        for row in rows
    ):
        return False
    rebind_catalog(header, value, current, max((row["id"] for row in rows), default=0))
    return True


def _imported(storage: Storage, value: Tree, path: Path) -> bool:
    """Staged native history (DE41) opens only once its route selects it."""
    legacy = value.get("legacy_import")
    record = import_record(storage)
    if legacy is None and record is None:
        _refuse_routed_path(path)
        return False
    if (
        legacy is None
        or record is None
        or record.get("identity") != legacy
        or not _route_selects(legacy, path, record)
    ):
        raise DurableProductError("staged_import")
    return True


def _refuse_routed_path(path: Path) -> None:
    """A path a DE41 route selects holds that session's store or nothing."""
    from .native.session_routes import RouteRecoveryRequired, routes_selecting
    from .native.session_writer_fence import WriterFenceUnavailable

    try:
        selected = routes_selecting(path)
    except RouteRecoveryRequired:
        raise DurableProductError("recovery_required") from None
    except WriterFenceUnavailable:
        # Without a writer lock directory no session can have been migrated.
        return
    if selected:
        raise DurableProductError("recovery_required")


def _route_selects(identity: str, path: Path, record: Tree) -> bool:
    from .native.session_routes import RouteRecoveryRequired, read_route

    try:
        route = read_route(identity, settle=True)
    except RouteRecoveryRequired:
        raise DurableProductError("recovery_required") from None
    if route is None or route.store != "sqlite" or route.path != str(path):
        return False
    # The route names the copy it selected; another stage at that path with
    # the same session ID is not it.
    if (record.get("source"), record.get("sha256")) != (route.source, route.sha256):
        raise DurableProductError("recovery_required")
    return True


async def create_store(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    request_template: AgentProviderRequestSnapshot | None,
    tools: Mapping[str, ToolRegistration] | None,
    agent: AgentSource | None,
    on_report: OnReport | None,
) -> ProductStore:
    """A new SQLite store at ``path``, open as its writer."""
    path, workspace, tool, definition, template = _binding_inputs(
        path, workspace, profile, request_template, tools, agent
    )
    # A missing store a route still selects is recovered, not recreated.
    _refuse_routed_path(path)

    def create(tx: SyncTx) -> int:
        return _create_binding(tx, path, workspace, profile, definition, template)

    session, conversation_id = await _acquire(
        lambda: open_sqlite_storage(str(path), mode="create", durability="full"),
        lambda opened: opened.commit(create),
        on_report,
    )
    return ProductStore(
        session, path, workspace, tool, conversation_id, agent, (agent, None)
    )


async def memory_store(
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    tools: Mapping[str, ToolRegistration] | None,
    system_prompt: str,
    tool_stops: bool,
    agent: AgentSource | None,
    on_report: OnReport | None,
) -> ProductStore:
    """An ephemeral store bound to :data:`MEMORY_PATH`; ``tool_stops``
    stores the ordinary loop's (DE44i)."""
    from .native.durable.memory import MemoryStorage
    from .native.durable.tool_stops import write_ordinary

    path, workspace, tool, definition, template = _binding_inputs(
        MEMORY_PATH, workspace, profile, None, tools, agent, system_prompt
    )

    def create(tx: SyncTx) -> int:
        created = _create_binding(tx, path, workspace, profile, definition, template)
        if tool_stops:
            write_ordinary(tx)
        return created

    session, conversation_id = await _acquire(
        MemoryStorage, lambda opened: opened.commit(create), on_report
    )
    return ProductStore(
        session, path, workspace, tool, conversation_id, agent, (agent, None)
    )


async def open_store(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile | None,
    tools: Mapping[str, ToolRegistration] | None,
    selection: DurableRunSelection | None,
    agents: tuple[AgentSource | None, AgentSource | None],
    expected_binding: Binding | None,
    require_bound_tools: bool,
    require_projection: bool,
    switch_model: ModelSwitch,
    on_report: OnReport | None,
) -> ProductStore:
    """An existing SQLite store, open as its writer: one commit proves the
    binding and applies the open-time repairs, before the activity marker
    ranks the session. ``agents`` is the selection's and the history agent."""
    binding_option(expected_binding)
    if (
        profile is not None
        and (type(profile) is not DurableProviderProfile or profile._unbound)
        or selection is not None
        and type(selection) is not DurableRunSelection
    ):
        raise UnsupportedDurableCapability
    path, workspace = store_paths(path, workspace)
    tool = tool_definition(tools, workspace, agents[0])

    def setup(session: Session) -> ProductStore:
        storage = session._owner.storage

        def validate(tx: SyncTx) -> ProductStore:
            value = header(storage, path, workspace)
            require_binding(value, path, expected_binding)
            # DE44p: another catalog at a run boundary.
            agent = _open_catalog(tx, storage, value, tool, require_bound_tools, agents)
            seeding = _seeding(storage, value, path, agent=agent is not None)
            configured = dict(stored_settings(storage))
            if selection is not None:
                select_run(storage, value, selection, legacy=True)
            switching = _other_model(profile, value, switch_model)
            if "initial_request_id" in value:
                adopt_initial(tx, storage, value)
            else:
                settle_stranded_run(tx, storage, value)
            _no_unfinished_run(storage, value, switching)
            return ProductStore(
                session,
                path,
                workspace,
                tool,
                cast(int, value["conversation"]),
                agent,
                agents,
                configured,
                None if isinstance(seeding, str) else seeding,
                seeding if isinstance(seeding, str) else None,
                require_bound_tools,
                switching,
            )

        def relink(tx: SyncTx) -> None:
            # Retries from before DE19c get their run link once (idempotent).
            link_legacy_retries(tx, storage, header(storage, path, workspace))

        opened = session.commit(validate)
        try:
            session.commit(relink)
        except DurableProductError:
            # Missing or conflicting retry evidence leaves the store unlinked:
            # open and inspection stay available, while resume, retry and
            # admission refuse it (S6).
            pass
        # DE44d: after the open-time repairs, under the lease and before
        # the activity marker, so a refusal ranks nothing.
        _projectable(storage, opened.conversation_id, require_projection)
        # A guarded operation: close (also after a cancelled open) waits
        # for it, so the lease is held until the marker is written.
        session.commit(lambda _tx: mark_writer(session, path, workspace))
        return opened

    _session, opened = await _acquire_existing(path, setup, on_report)
    return opened
