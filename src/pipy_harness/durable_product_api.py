"""Opt-in async native durable product session; legacy SDK remains separate.

This facade owns one SQLite/Session and at most its existing scheduler host.
Submit admits one literal input. Only explicit resume enables execution.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import functools
import inspect
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentTranscriptMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
    snapshot_provider_request,
)
from pipy_harness.native.durable.conversation_inputs import (
    InputDraft,
    admit_product_queue,
    register_product,
)
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.tools.base import ToolDefinition

from .native.durable import product_forks
from .native.durable.agent_settings import SettingsSource
from .native.durable.canonical_codec import decode_canonical, encode_canonical
from .native.durable.changed_frontier import changed_frontier
from .native.durable.completed_projection import (
    CompletedWatch,
    ProjectionClosed,
    observe_completed,
)
from .native.durable.completed_values import capture
from .native.durable.conversation_reset import admit_reset
from .native.durable.conversation_tree import ChildCursor, Children, ConversationTree
from .native.durable.custom_messages import (
    CustomEntryRecord,
    CustomMessageRecord,
    custom_entry_draft,
    custom_message_entry,
)
from .native.durable.documents import Doc, define_doc
from .native.durable.generation import (
    PARTIAL_DOC,
    check_seed_anchors,
    message_entry,
    partial_blocks,
)
from .native.durable.generation_tasks import GENERATION_NAME
from .native.durable.generation_transport import host_thread, owned_call
from .native.durable.inbox import (
    DEFAULT_QUEUE_MODES,
    INBOX,
    input_entry,
    queue_modes,
)
from .native.durable.input_references import store_reference
from .native.durable.inspection import ainspect_live, ainspect_task
from .native.durable.inspection_read import (
    entries,
    peek_document,
    round_facts,
    tasks,
)
from .native.durable.inspection_values import (
    InspectionError,
    InspectionPage,
    InspectionSupport,
    TaskInspection,
)
from .native.durable.legacy_import import SEED_KIND, import_record
from .native.durable.ordinary_abort import mark_scope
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
    bound_seed,
    earlier_binding,
    generation_run,
    header,
    link_legacy_retries,
    link_retry,
    owns_round,
    retry_edges,
    run_membership,
    run_seed,
    seed,
    select_run,
    settle_stranded_run,
)
from .native.durable.product_compaction import (
    DurableCompaction,
    admitted_compaction,
    compacting,
    drained_by,
    latest_active,
    live_compactions,
    other_live_work,
    product_settings,
    terminal_compaction,
    waited_compaction,
)
from .native.durable.product_operation import RunOperation
from .native.durable.product_settings import (
    change as settings_change,
)
from .native.durable.product_settings import (
    follow as follow_settings,
)
from .native.durable.product_settings import (
    overlay,
)
from .native.durable.product_settings import (
    stored as stored_settings,
)
from .native.durable.product_values import (
    DurableAdjudication,
    DurableAdmission,
    DurableConfiguration,
    DurableProductError,
    DurableProviderProfile,
    DurableRunResult,
    DurableRunSelection,
    UnsupportedDurableCapability,
    product_task_id,
)
from .native.durable.product_wake import ProductWake
from .native.durable.records import (
    OMITTED,
    ConversationId,
    EntryRecord,
    SubmissionRecord,
    TaskId,
    safe_integer,
)
from .native.durable.recovery_catalog import HEADER, RecoveryCatalog
from .native.durable.reports import OnReport
from .native.durable.resolution import GENERATION_ADMISSION, _winner
from .native.durable.resolution_values import ResolutionError, ResolutionResult
from .native.durable.restart_policy import RestartPolicy
from .native.durable.scheduler import TaskScheduler, UnsupportedTaskExecution
from .native.durable.session import SessionClosedError
from .native.durable.session_core import AsyncTx, Session, SyncTx
from .native.durable.sqlite import open_sqlite_storage
from .native.durable.storage import Cursor, Storage
from .native.durable.submissions import (
    DEFAULT_AFTER_FAILED_RUN,
    LIVE,
    ForeignTransaction,
    admit_in,
    after_failed_run,
    doc_stored,
    idle_boundary,
    open_run,
    request_key,
    same_type,
    scoped_record,
    start_continue,
    unanswered_reason,
    wait_submission,
)
from .native.durable.task_values import identity
from .native.durable.tasks import Task
from .native.durable.tool_execution import (
    RECEIPT_DOC,
    ToolRegistration,
    _capture_tool,
    _Tool,
    builtin_registrations,
)
from .native.durable.tool_execution import (
    _tool_definition as _captured_tool_definition,
)
from .native.durable.tool_recovery import committed, counter
from .native.durable.tool_resolution import catalog_registrations
from .native.durable.tool_values import _model_declaration
from .native.durable.tx import AdmissionPending, Draft, ReadAfterWrite

T = TypeVar("T")
Tree = dict[str, Any]


def _observe_error(done: asyncio.Task[Any]) -> None:
    if not done.cancelled():
        done.exception()


def _paths(path: Path, workspace: Path) -> tuple[Path, Path]:
    if type(path) is not type(Path()) or type(workspace) is not type(Path()):
        raise DurableProductError("invalid_request")
    # Preserve the database basename for the existing owner's symlink/hardlink
    # checks; only directory aliases are canonicalized here.
    return path.absolute().parent.resolve() / path.name, workspace.resolve()


def _tool_definition(
    tools: Mapping[str, ToolRegistration] | None,
    workspace: Path,
    agent: AgentSource | None = None,
) -> _Tool:
    try:
        # DE24e2b: the agent registry's executable tools join the catalog.
        return _capture_tool(
            catalog_registrations(
                builtin_registrations() if tools is None else tools, agent
            ),
            workspace_root=workspace,
        )
    except Exception:  # noqa: BLE001 - private registration payloads stay private
        raise UnsupportedDurableCapability from None


def _tool_tree(definition: Task[Any, Any, Any]) -> Tree:
    assert definition.support is not None
    return definition.support.to_tree()


def _template(
    profile: DurableProviderProfile,
    workspace: Path,
    tool: Task[Any, Any, Any],
    request_template: AgentProviderRequestSnapshot | None,
    system_prompt: str = "",
) -> AgentProviderRequestSnapshot:
    try:
        advertised = tuple(
            cast(ToolDefinition, decode_canonical(raw["advertised"]))
            for raw in _tool_tree(tool)["tools"].values()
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


def _user_message(content: str | AgentUserMessage) -> AgentUserMessage:
    try:
        message = (
            AgentUserMessage(ProductContent(content))
            if type(content) is str
            else content
        )
        decoded = decode_canonical(encode_canonical(message))
        if type(decoded) is not AgentUserMessage:
            raise DurableProductError("invalid_request")
    except Exception:  # noqa: BLE001 - no accepted input in error text
        raise DurableProductError("invalid_request") from None

    assert type(decoded) is AgentUserMessage
    return decoded


class NextTurnSource(Protocol):
    """The custom messages an ordinary route holds for the next run (DE44zf):
    ``peek`` the waiting ones in the order they were sent, ``taken`` once a
    commit placed exactly those."""

    def peek(self) -> tuple[CustomMessageRecord, ...]: ...

    def taken(self, records: tuple[CustomMessageRecord, ...]) -> None: ...


class HeldInput(Protocol):
    """One input an ordinary route's extensions queued (DE44zg): its own
    request key (a repeated admission replays), its user message, the
    application entry it is placed under (``None``: ``pi.user``) and its
    mode (``steer``, ``followUp`` or ``prompt``; each a run of its own,
    DE44zi)."""

    @property
    def key(self) -> str: ...

    @property
    def message(self) -> AgentUserMessage: ...

    @property
    def entry(self) -> dict[str, Any] | None: ...

    @property
    def mode(self) -> str: ...

    @property
    def provider_text(self) -> str | None: ...


class HeldInputs(NextTurnSource, Protocol):
    """A route's ``NextTurnSource`` that also holds inputs (DE44zg):
    ``inputs`` in the order the ordinary queue takes them, ``prepared`` as
    the ordinary loop prepares a taken input, ``retain`` once the run one
    starts is admitted (DE44zi), ``taken_input`` once one is admitted,
    ``bind`` to whether a run executes (the ordinary ``in_agent_turn``)."""

    def inputs(self) -> tuple[HeldInput, ...]: ...

    def taken_input(self, item: HeldInput) -> None: ...

    def prepared(self, item: HeldInput) -> HeldInput | None: ...

    def retain(self, item: HeldInput) -> None: ...

    def retain_before(self, mark: int, item: HeldInput | None = None) -> None: ...

    def intake(self, mark: int | None = None) -> int: ...

    def take_outboxes(self) -> None: ...

    def entries(self) -> tuple[CustomEntryRecord, ...]: ...

    def taken_entry(self, entry: CustomEntryRecord) -> None: ...

    def notify(self, text: str) -> None: ...

    def bind(self, executing: Callable[[], bool]) -> None: ...


def _started(started: list[bool] | None, admitted: DurableAdmission) -> None:
    """Record that an idle admission's commit started a run (DE44zi)."""
    if started is not None and admitted.generation_task_id is not None:
        started.append(True)


async def _place_custom(
    tx: AsyncTx,
    cid: int,
    context: tuple[tuple[CustomMessageRecord, ...], list[bool]] | None,
    admitted: DurableAdmission,
) -> None:
    """Place a new run's next-turn custom messages after its input entry, in
    the admission's commit (Pi ``_startRun``: after the starting message);
    an input queued behind kept items that starts no run places none."""
    if context is None or admitted.generation_task_id is None:
        return
    records, placed = context
    for record in records:
        await tx.append_entry(cid, custom_message_entry(record))
    if records:
        placed.append(True)


async def _referenced(
    tx: AsyncTx,
    admission: DurableAdmission,
    message: AgentUserMessage | None,
    provider_text: str | None,
) -> DurableAdmission:
    """``admission`` with its input's ``@path`` provider text recorded
    (DE44t), in the admission's commit."""
    if provider_text is not None:
        assert message is not None
        await store_reference(
            tx,
            admission.conversation_id,
            admission.submission_id,
            message.content.value,
            provider_text,
        )
    return admission


def _provider_text(value: object) -> str | None:
    """A checked ``provider_text`` (DE44t): text a user message can carry."""
    if value is None:
        return None
    try:
        if type(value) is not str:
            raise TypeError
        AgentUserMessage(ProductContent(value))
    except (TypeError, ValueError):
        raise DurableProductError("invalid_request") from None
    return value


def _input_policy(when_idle: object, when_busy: object) -> None:
    if when_idle not in (None, "reject") or when_busy not in (
        None,
        "steer",
        "followUp",
        "reject",
    ):
        raise DurableProductError("invalid_request")


def _input_receipt(record: SubmissionRecord) -> DurableAdmission:
    fields = record.to_tree()
    return DurableAdmission(
        safe_integer(fields["conversationId"]),
        safe_integer(fields["entry"]) if "entry" in fields else None,
        safe_integer(fields["runId"]) if "runId" in fields else None,
        record.id,
    )


HOST_PREFIX = "host."
_HOST_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def _never_checkpoint(_value: object, _ops: object, _info: object) -> bool:
    return False


@functools.lru_cache(maxsize=128)
def _host_document_cached(name: str) -> Doc[Tree]:
    return define_doc(
        HOST_PREFIX + name,
        1,
        "conversation",
        dict,
        "latest",
        "initial",
        checkpoint_when=_never_checkpoint,
    )


def _host_document(name: object) -> Doc[Tree]:
    """The ``host.<name>`` conversation document of a host commit."""
    if type(name) is not str or _HOST_NAME.fullmatch(name) is None:
        raise DurableProductError("invalid_request")
    return _host_document_cached(name)


@dataclass(slots=True)
class _HostScope:
    """The host commit a task runs in; product calls from it are reentrant."""

    product: DurableProductSession
    active: bool = True


# Every host commit the current task runs in, outermost first: a commit
# nested in another product's callback keeps the outer product reentrant.
_HOST_COMMIT: contextvars.ContextVar[tuple[_HostScope, ...]] = contextvars.ContextVar(
    "pipy_durable_host_commit", default=()
)


class DurableHostTransaction:
    """The transaction a ``commit(callback)`` callback receives (Pi ``Tx``, narrowed).

    It admits through the product's shared admission and writes only the
    host's own data: ``host.<name>`` documents of the product conversation
    and display-only entries. It is valid only while its callback runs; a
    later call refuses ``invalid_request``.
    """

    __slots__ = ("_cid", "_open", "_product", "_tx")

    def __init__(
        self, product: DurableProductSession, tx: AsyncTx, cid: int | None = None
    ) -> None:
        self._product = product
        self._tx = tx
        self._open = True
        # The conversation bound when the commit started (a fork rebinds it).
        self._cid = product._conversation_id if cid is None else cid

    def _live(self) -> None:
        if not self._open:
            raise DurableProductError("invalid_request")
        if asyncio.get_running_loop() is not self._product._loop:
            raise DurableProductError("wrong_loop")

    async def _guarded(self, work: Callable[[], Awaitable[T]]) -> T:
        self._live()
        try:
            return await work()
        except DurableProductError:
            raise
        except (ForeignTransaction, ReadAfterWrite):
            # An admission after the commit's first table write (Pi
            # ReadAfterWrite) or outside its own commit.
            raise DurableProductError("invalid_request") from None
        except SessionClosedError:
            raise DurableProductError("closed") from None
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            raise DurableProductError from None

    async def submit(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        when_idle: str | None = None,
        when_busy: str | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Admit one input in this commit (Pi ``submit(tx, draft)``).

        The same rules as ``DurableProductSession.submit``; it must precede
        the commit's first table write, also another admission's.
        """
        _options(unsupported)
        if content is None:
            raise DurableProductError("invalid_request")
        return await self._guarded(
            lambda: self._product._submit_in_commit(
                self._tx,
                content,
                request_id=request_id,
                when_idle=when_idle,
                when_busy=when_busy,
            )
        )

    async def submit_continue(
        self, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """Admit a continue in this commit (``submit_continue``'s rules)."""
        _options(unsupported)
        return await self._guarded(
            lambda: self._product._submit_in_commit(
                self._tx, kind="continue", request_id=request_id
            )
        )

    async def document(self, name: str) -> Draft:
        """The mutable ``host.<name>`` document of the product conversation.

        A JSON object, empty until first written; changes commit with this
        transaction. ``name`` is 1-128 ASCII letters, digits, ``_``, ``.``
        or ``-`` and does not start with ``.`` or ``-``.
        """
        token = _host_document(name)

        async def acquire() -> Draft:
            draft: Draft = await self._tx.doc(token, conversation_id=self._cid)
            return draft

        return await self._guarded(acquire)

    async def append_entry(self, kind: str, data: object = OMITTED) -> int:
        """Append a display-only entry; returns its entry ID.

        ``kind`` is the host's own (not ``pi.`` or ``pipy.``); ``data`` is
        JSON. The entry carries no model message: the model's context does
        not include it; the completed view returns it under ``displays``.
        As in Pi, it may precede the conversation's first admission.
        """
        cid = self._cid
        if (
            type(kind) is not str
            or not kind
            or kind.startswith(("pi.", "pipy."))
            or kind == SEED_KIND
        ):
            raise DurableProductError("invalid_request")
        draft: Tree = {"kind": kind}
        if data is not OMITTED:
            draft["data"] = data
        try:
            # Validate before the table write, so a refusal writes nothing.
            EntryRecord({**draft, "id": 1, "conversationId": cid})
        except Exception:  # noqa: BLE001 - no host data in errors
            raise DurableProductError("invalid_request") from None

        async def append() -> int:
            record: EntryRecord = await self._tx.append_entry(cid, draft)
            return record.id

        return await self._guarded(append)


@dataclass(frozen=True, slots=True)
class DurableSubmission:
    """One conversation's submission, reacquired by ID on each open Session."""

    id: int
    _product: DurableProductSession = field(repr=False)

    async def status(self) -> SubmissionRecord:
        return await self._product.submission_status(self.id)

    async def wait(self) -> SubmissionRecord:
        return await self._product.wait_submission(self.id)


class DurableProductSession:
    """Caller-loop affiliated, owned selected-run lifetime."""

    def __init__(
        self,
        session: Session,
        path: Path,
        workspace: Path,
        profile: DurableProviderProfile | None,
        tool: _Tool,
        selection: DurableRunSelection | None,
        restart_limit: object = 5,
        *,
        conversation_id: int,
        agent: AgentSource | None = None,
        settings: SettingsSource = None,
        configured: Tree | None = None,
    ) -> None:
        self._conversation_id = conversation_id
        # DE43c5: the committed product settings document, read at open and
        # replaced by each settings commit before it releases the line.
        self._configured: Tree = dict(configured or {})
        follow_settings(session, self._adopt_settings)
        # A model change's profile, taken when its header commit publishes.
        self._rebinding: DurableProviderProfile | None = None
        follow_settings(session, self._adopt_binding, HEADER.kind)
        # DE29h: the compaction policy source (product default: Pi's values
        # with ``enabled: false``), never persisted; the stored
        # auto-compaction and auto-retry switches read over it (DE43c5).
        self._host_settings = product_settings(settings)
        self._settings = overlay(self._host_settings, lambda: self._configured)
        # The admission and inspection definition; each scheduler builds its
        # own with the queue modes it captures.
        self._compaction = (
            None if profile is None else profile._compaction_definition(self._settings)
        )
        # DE25c: the host's agent source, never persisted (like the profile).
        self._agent = agent
        self._restart_policy = RestartPolicy(restart_limit)
        self._session, self._path, self._workspace = session, path, workspace
        self._tool_driver = tool
        self._profile, self._tool, self._selection = (
            profile,
            _captured_tool_definition(tool),
            selection,
        )
        self._catalog: RecoveryCatalog | None = None
        self._loop = asyncio.get_running_loop()
        self._control = asyncio.Lock()
        self._operations: set[asyncio.Task[Any]] = set()
        self._watches: list[CompletedWatch] = []
        self._scheduler: TaskScheduler | None = None
        self._closing = False
        # compact() calls from admission to result: like a resume, they may
        # drive the scheduler, which runs every live task, so no fresh start
        # commits meanwhile (DE43c3).
        self._compaction_work: set[asyncio.Task[DurableCompaction]] = set()
        # The last ordinary admission (DE43c3): each one waits for it.
        self._admission_tail: asyncio.Task[DurableAdmission] | None = None
        self._close_work: asyncio.Task[None] | None = None
        self._current: RunOperation | None = None
        # Compactions a busy compact() admitted wait here for a resume().
        self._resume_waiters: list[asyncio.Future[None]] = []
        # Handoff drives of such compactions in progress (private for RPC).
        self._handoff_drives = 0
        # The handoffs that hold the product control or queue for it.
        self._handoffs: set[asyncio.Task[DurableCompaction | None]] = set()
        # Compaction drives under the control (idle ``compact()`` and
        # handoffs): they execute runs, unlike a reset or a host commit.
        self._compaction_drives = 0
        # Runs past their preflight whose scheduler executes (``abort``).
        self._checked_drives = 0
        # Host queue settings for the inbox boundaries (Pi steeringMode and
        # followUpMode). Changing them requires durable configuration.
        self._queue_modes: tuple[str, str] = DEFAULT_QUEUE_MODES
        # Pi HarnessSettings.afterFailedRun, private with the queue modes.
        # Captured with them when a resume first opens the scheduler.
        self._after_failed_run: str = DEFAULT_AFTER_FAILED_RUN
        self._policy_in_use: str | None = None
        # A migrated native session (DE41) that is not seeded yet: the proven
        # seed entry its first admission appends, or the reason its imported
        # history cannot become a model context (no input or run then).
        self._legacy_seed: Tree | None = None
        # An ordinary start configured before an import's seeding admission,
        # which stores it (DE44m).
        self._seeding_start: tuple[str | None, int | None] | None = None
        # The seeding admission changed the header under an open scheduler.
        self._catalog_stale = False
        # The ordinary binding (DE44p): a store bound with another catalog
        # takes this session's at the next run boundary; the agent and the
        # history agent it was opened with (a transition opens with them).
        self._rebinds = False
        self._agents: tuple[AgentSource | None, AgentSource | None] = (agent, None)
        self._imported_refusal: str | None = None
        # The ordinary route's ``before_agent_start`` hooks (DE44zc).
        self._before_run: Callable[[str, bool], str | None] | None = None
        # The ordinary route's next-turn custom messages (DE44zf).
        self._next_turn: NextTurnSource | None = None
        # The ordinary route's catalog rebound within its lifetime (DE44zh).
        self._catalog_source: Callable[[], Any] | None = None

    def _check(self, method: str, *, closing: bool = False) -> None:
        if asyncio.get_running_loop() is not self._loop:
            raise DurableProductError("wrong_loop")
        if any(scope.active and scope.product is self for scope in _HOST_COMMIT.get()):
            # The callback (or a task it started) would wait for its own commit.
            raise DurableProductError("reentrant")
        self._session._refuse_reentry(method)
        if any(
            asyncio.current_task() is watch._consumer_task for watch in self._watches
        ):
            raise DurableProductError("reentrant")
        if self._closing and not closing:
            raise DurableProductError("closed")

    def _adopt_seeding(self, found: Tree | str) -> None:
        if isinstance(found, str):
            self._imported_refusal = found
        else:
            self._legacy_seed = found

    def _mutation_gate(self) -> None:
        if self._closing:
            raise DurableProductError("closed")
        if self._imported_refusal is not None:
            raise DurableProductError("imported_history", reason=self._imported_refusal)

    @staticmethod
    def _product_error(error: BaseException) -> DurableProductError:
        if isinstance(error, DurableProductError):
            return DurableProductError(error.code, reason=error.reason)
        if isinstance(error, (InspectionError, ResolutionError)):
            return DurableProductError(error.code)
        if isinstance(error, SessionClosedError):
            return DurableProductError("closed")
        return DurableProductError()

    def _spawn(
        self,
        body: Callable[[], Awaitable[T]],
        install: Callable[[asyncio.Task[T]], None] | None = None,
        *,
        track: bool = True,
    ) -> asyncio.Task[T]:
        gate = self._loop.create_future()

        async def gated() -> T:
            await gate
            return await body()

        offered = gated()
        try:
            work = asyncio.create_task(offered)
        except BaseException:
            offered.close()
            raise
        work.add_done_callback(_observe_error)
        if track:
            self._operations.add(work)
            work.add_done_callback(self._operations.discard)
        try:
            if install is not None:
                install(work)
        except BaseException:
            # The task remains owned/observed until its still-gated cancellation
            # settles. No body or native effect has been entered.
            work.cancel()
            raise
        gate.set_result(None)
        return work

    def _start_owned(self, body: Callable[[], Awaitable[T]]) -> asyncio.Task[T]:
        self._mutation_gate()

        async def serialized() -> T:
            async with self._control:
                self._mutation_gate()
                try:
                    return await body()
                except (DurableProductError, InspectionError, ResolutionError):
                    raise
                except SessionClosedError:
                    raise DurableProductError("closed") from None
                except Exception:  # noqa: BLE001 - private backend payloads stay private
                    raise DurableProductError from None

        return self._spawn(serialized)

    async def _owned(self, body: Callable[[], Awaitable[T]]) -> T:
        return await asyncio.shield(self._start_owned(body))

    @staticmethod
    async def _settle(work: asyncio.Task[Any]) -> None:
        # Ownership barriers cannot be shortened by cancellation of a waiter.
        joined = asyncio.gather(work, return_exceptions=True)
        while not joined.done():
            try:
                await asyncio.shield(joined)
            except asyncio.CancelledError:
                continue
        joined.result()

    async def _read(self, job: Callable[[], T]) -> T:
        try:
            return await owned_call(lambda: self._session.read_on_line(job))
        except DurableProductError:
            raise
        except SessionClosedError:
            raise DurableProductError("closed") from None
        except Exception:  # noqa: BLE001 - guarded metadata errors remain payload-free
            raise DurableProductError from None

    def _header(self) -> Tree:
        return header(self._session._owner.storage, self._path, self._workspace)

    def _support(self) -> InspectionSupport:
        return InspectionSupport(self._definitions())

    def _definitions(self) -> tuple[Task[Any, Any, Any], ...]:
        definitions: tuple[Task[Any, Any, Any], ...] = (
            (self._tool,)
            if self._profile is None
            else (self._profile._agent_definition(self._agent is not None), self._tool)
        )
        if self._compaction is not None:
            definitions += (self._compaction,)
        if self._agent is not None:
            # DE25c: run-end tasks are the agent registry's extension tasks.
            snapshot = self._agent.registry.snapshot()
            found = (snapshot.task(name) for name in snapshot.task_names())
            definitions += tuple(task for task in found if task is not None)
        return definitions

    async def submit(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        when_idle: str | None = None,
        when_busy: str | None = None,
        provider_text: str | None = None,
        held_mark: int | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Admit one input in its own commit (Pi ``Conversation.submit``).

        ``when_idle="reject"`` refuses an idle conversation with ``idle``
        before any write. Busy input queues as a follow-up by default.
        ``when_busy`` accepts ``followUp``, ``steer``, or ``reject``.
        ``provider_text`` (DE44t, the ordinary routes' ``@path`` excerpts)
        is what every request of the run the input is placed in sends
        instead of its text; it is stored privately with the submission and
        no view shows it. A known request keeps what it was admitted with.
        On an ordinary route, the run a new input starts retains the
        extension steer or follow-up held first before ``held_mark`` (where
        the route took the prompt, ``NextTurnMessages.intake``; else now),
        DE44zi ``retain_before``, once the commit that started it stands; a
        replay or a queued input retains nothing.
        """
        _options(unsupported)
        self._check("durable_submit")
        self._mutation_gate()
        _input_policy(when_idle, when_busy)
        held = self._held_inputs()
        started = None
        if held is not None:
            mark = held.intake(held_mark)
            started = partial(held.retain_before, mark)
        return await self._submit(
            InputDraft(
                "input",
                request_key(request_id),
                _user_message(content),
                when_idle=when_idle,
                when_busy=when_busy,
                provider_text=provider_text,
                started=started,
            )
        )

    def _held_inputs(self) -> HeldInputs | None:
        """The ordinary route's held inputs (DE44zg), ``None`` without."""
        source = self._next_turn
        if source is None or getattr(source, "inputs", None) is None:
            return None
        return cast(HeldInputs, source)

    async def submit_continue(
        self, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """Start a run on the context as it is (Pi ``submit({type: "continue"})``).

        Idle only (``busy`` otherwise). Items an earlier run left queued are
        placed first and join the run; the continue places no entry. A context
        with nothing to answer ends the run ``nothing_to_answer`` at its first
        resume, without a provider request.
        """
        _options(unsupported)
        self._check("durable_submit")
        self._mutation_gate()
        return await self._submit(InputDraft("continue", request_key(request_id)))

    async def commit(
        self,
        callback: Callable[[DurableHostTransaction], T | Awaitable[T]],
        **unsupported: object,
    ) -> T:
        """Run ``callback(host_tx)`` in one commit (Pi ``harness.commit``).

        Returns the callback's value once the commit is durable. ``host_tx``
        admits with ``submit``/``submit_continue`` (before the commit's first
        table write, with the same busy policy as ``submit``), writes ``host.``
        documents and appends display-only entries. A raise, also a caught
        admission failure after its first write, stores nothing: the
        callback's own exception reaches the caller unchanged, a refused
        commit raises ``DurableProductError``. The callback must not call
        this product session (``reentrant``). The commit only admits: the
        run still needs ``resume()``.
        """
        _options(unsupported)
        self._check("durable_commit")
        self._mutation_gate()
        if not callable(callback):
            raise DurableProductError("invalid_request")
        return await asyncio.shield(self._spawn(lambda: self._host_commit(callback)))

    async def record_shell(self, entry: Tree) -> int:
        """Commit a terminal shell line's record (DE44zl) in the bound
        conversation; returns its entry ID.

        ``entry`` is a ``!`` line's ``pipy.bash-execution`` draft (its model
        is the user message every later request carries) or a ``!!`` line's
        display-only ``bashExecution`` draft (``local_shell_record``). As
        Pi's ``recordBashResult`` outside streaming it is appended between
        runs: ``busy`` while a run, a resume or a compaction is live (also
        one not driven yet), nothing written.
        A migrated store's first write is its seed (DE41), so an unseeded
        one is seeded in the same commit."""
        self._check("durable_commit")
        self._mutation_gate()
        draft = _shell_draft(entry)

        async def append(tx: AsyncTx) -> int:
            value = self._header()
            cid = value["conversation"]
            storage = self._session._owner.storage
            latest = value.get("latest_generation")
            if (
                (latest is not None and run_membership(storage, cid, latest)["active"])
                or other_live_work(storage, cid)
                or live_compactions(storage, cid)
            ):
                raise DurableProductError("busy")
            await tx.conversation(cid)
            if _unseeded(value):
                await self._seed_import(tx, storage, value)
            record: EntryRecord = await tx.append_entry(cid, draft)
            return record.id

        async def commit() -> int:
            if self._executing():
                raise DurableProductError("busy")
            return await self._paused_commit(append)

        # At the call too: a resume, and a compaction from its call to its
        # result, hold the control for their whole work.
        if self._executing() or self._compaction_work:
            raise DurableProductError("busy")
        return await self._owned(commit)

    async def _seed_import(self, tx: AsyncTx, storage: Storage, value: Tree) -> None:
        """A shell record's commit on an unseeded migrated store (DE44zl):
        the seed first, as the first admission writes it."""
        if self._legacy_seed is None:
            raise DurableProductError("imported_history")
        seeded = await tx.append_entry(value["conversation"], self._legacy_seed)
        (await tx.doc(HEADER))["legacy_seed"] = seeded.id
        template = decode_canonical(value["template"])
        assert type(template) is AgentProviderRequestSnapshot
        await self._store_seeding_start(tx, storage, value, template)

    async def _host_commit(
        self, callback: Callable[[DurableHostTransaction], T | Awaitable[T]]
    ) -> T:
        self._mutation_gate()
        scope = _HostScope(self)
        token = _HOST_COMMIT.set((*_HOST_COMMIT.get(), scope))
        raised: list[BaseException] = []

        async def change(tx: AsyncTx) -> T:
            host = DurableHostTransaction(self, tx, self._bound())
            try:
                value = callback(host)
                if inspect.isawaitable(value):
                    return cast(T, await value)
                return value
            except BaseException as error:
                raised.append(error)
                raise
            finally:
                host._open = False

        try:
            result: T = await self._session.acommit(change)
            return result
        except BaseException as error:
            if isinstance(error, asyncio.CancelledError) or any(
                error is own for own in raised
            ):
                raise
            if isinstance(error, AdmissionPending):
                # The callback returned while its admission still ran.
                raise DurableProductError("invalid_request") from None
            raise self._product_error(error) from None
        finally:
            scope.active = False
            _HOST_COMMIT.reset(token)

    async def _submit(self, draft: InputDraft) -> DurableAdmission:
        """Admit in call order: each admission waits for the previous one.

        The path is chosen before the first await. With no admission ahead
        and nothing executing, the admission queues on the product control
        at once, so a ``resume()`` called after it runs what it admits.
        Otherwise it waits for the admission ahead, then meets the active
        run on the Session line (Pi ``admitSubmission``): a known key
        replays and an active run queues the input. An idle result waits for
        the owner of execution and admits there; a continue during a
        ``resume()`` is ``busy`` (that resume would otherwise run it).
        """
        previous = self._admission_tail
        if previous is not None and previous.done():
            previous = None
        # Decided at call time: a continue called during a resume() stays
        # busy even if that resume ends before the admission ahead of it.
        resuming = self._resuming()
        if previous is None and not self._executing():
            work = self._start_owned(lambda: self._admit(draft))
        else:
            ahead = [previous]
            previous = None
            work = self._spawn(lambda: self._admit_after(ahead, draft, resuming))
        self._admission_tail = work

        def finished(done: asyncio.Task[DurableAdmission]) -> None:
            # Neither a finished tail nor its failure keeps payloads alive.
            if self._admission_tail is done:
                self._admission_tail = None

        work.add_done_callback(finished)
        return await asyncio.shield(work)

    async def _admit_after(
        self,
        ahead: list[asyncio.Task[DurableAdmission] | None],
        draft: InputDraft,
        resuming_at_call: bool,
    ) -> DurableAdmission:
        previous = ahead.pop()
        if previous is not None:
            await asyncio.wait([previous])
            # A failure's traceback keeps this frame: drop the predecessor.
            previous = None
        if resuming_at_call or self._executing():
            # A known key replays; an active run queues an input and refuses
            # a continue ``busy``, also one an idle compact() drives.
            try:
                return await self._admit(draft, pause=False, busy_only=True)
            except DurableProductError as error:
                if error.code != "idle" or draft.when_idle == "reject":
                    raise
                if draft.kind == "continue" and resuming_at_call:
                    raise DurableProductError("busy") from None
            # The final boundary committed first: the idle admission waits
            # for the owner. The old resume must never drive an unrelated input.
        return await self._owned(lambda: self._admit(draft))

    def _resuming(self) -> bool:
        return self._current is not None and not self._current.task.done()

    def _resume_executing(self) -> bool:
        """A ``resume()`` holds the product control and executes (private
        for the RPC ``isStreaming``; one waiting for the control does not)."""
        return (
            self._resuming() and self._current is not None and self._current.executing
        )

    def _pending_compactions(self) -> list[asyncio.Task[DurableCompaction]]:
        return [work for work in self._compaction_work if not work.done()]

    def _executing(self) -> bool:
        """A ``resume()`` or a compaction drive owns execution. Another
        holder of the product control (a reset, a host or idle admission)
        executes nothing: an admission queues behind it on the control, ahead
        of a later ``resume()``."""
        return self._resuming() or self._compaction_drives > 0

    async def _replays(self, draft: InputDraft) -> bool:
        """Whether ``draft``'s request ID is already admitted (of any kind:
        the admission answers it, or refuses the conflict)."""
        key = draft.key
        if key is None:
            return False

        def known() -> bool:
            cid = self._header()["conversation"]
            storage = self._session._owner.storage
            return storage.submission_by_request(ConversationId(cid), key) is not None

        return await self._read(known)

    async def _lookup(self, kind: str, key: str) -> SubmissionRecord | None:
        def lookup() -> SubmissionRecord | None:
            cid = self._header()["conversation"]
            return same_type(
                self._session._owner.storage.submission_by_request(
                    ConversationId(cid), key
                ),
                kind,
            )

        return await self._read(lookup)

    async def _admit(
        self,
        draft: InputDraft,
        *,
        pause: bool = True,
        busy_only: bool = False,
        explicit: bool = False,
    ) -> DurableAdmission:
        if pause and self._scheduler is not None:
            await self._scheduler.apause()
        system = None
        held: tuple[CustomMessageRecord, ...] = ()
        starts = (
            draft.kind == "input"
            and draft.when_idle != "reject"
            and not (busy_only or explicit)
        )
        if pause and not (busy_only or explicit) and not await self._replays(draft):
            # An idle input or continue: the run it starts takes a catalog
            # the route bound again (DE44zh); a known request replays its
            # admission and writes nothing (review round 1).
            await self._take_catalog()
        if starts:
            # Before the refusal mapping: a hook's refusal names its event.
            system = await self._before_run_system(draft)
            # Pi ``_startRun``: the next-turn messages waiting now, also
            # those the hooks just sent, join the run (DE44zf).
            if self._next_turn is not None:
                held = self._next_turn.peek()
        placed: list[bool] = []
        started: list[bool] = []

        async def admission(tx: AsyncTx) -> DurableAdmission:
            placed.clear()
            started.clear()
            return await self._admission(
                tx,
                draft.kind,
                draft.message,
                draft.key,
                draft.when_idle,
                when_busy=draft.when_busy,
                busy_only=busy_only,
                explicit=explicit,
                provider_text=draft.provider_text,
                system=system,
                context=(held, placed),
                entry=draft.entry,
                started=started,
            )

        try:
            admitted: DurableAdmission = await self._session.acommit(admission)
        except Exception as error:  # noqa: BLE001 - public refusal codes only
            raise self._product_error(error) from None
        if placed and self._next_turn is not None:
            # Committed with the run: never held or delivered again.
            self._next_turn.taken(held)
        if started and draft.started is not None:
            # This commit started the run (DE44zi: its retained handoff).
            draft.started()
        return admitted

    async def _before_run_system(self, draft: InputDraft) -> str | None:
        """The system record of the run an idle input starts (DE44zc): the
        prompt the ordinary route's ``before_agent_start`` hooks leave for
        the template's, run once here, before the admission's commit, which
        keeps it with the run (recovery never runs them again for it). A
        known request replays its admission and runs no hook; an input the
        commit queues behind an active run drops the result, as the ordinary
        loop runs no hook for a queued input."""
        before_run = self._before_run
        if before_run is None:
            return None
        if draft.key is not None and await self._lookup("input", draft.key):
            return None
        value = self._header()
        latest = value.get("latest_generation")
        storage = self._session._owner.storage
        if (
            latest is not None
            and run_membership(storage, value["conversation"], latest)["active"]
        ):
            # Queued on the active run (the commit decides again).
            return None
        from .native.durable.start_configuration import with_prompt
        from .native.provider_construction import resolve_transcript_compat

        template = decode_canonical(value["template"])
        assert type(template) is AgentProviderRequestSnapshot
        if self._seeding_start is not None and _unseeded(value):
            # A migrated store's start is stored by its seeding admission.
            template = with_prompt(template, self._seeding_start[0])
        profile = self._profile
        mid_convo = profile is not None and (
            resolve_transcript_compat(
                profile._driver.spec
            ).supports_mid_convo_system_messages
        )
        return await host_thread(before_run, template.request.system_prompt, mid_convo)

    async def _submit_in_commit(
        self,
        tx: object,
        content: str | AgentUserMessage | None = None,
        *,
        kind: str = "input",
        request_id: str | None = None,
        when_idle: str | None = None,
        when_busy: str | None = None,
    ) -> DurableAdmission:
        """Admit inside the caller's ``acommit()`` (Pi ``submit(tx, draft)``).

        The admission is stored or lost with that commit and must precede its
        first table write, another admission's included. It writes only: the
        run still needs an explicit ``resume()``. Hosts reach it through
        ``commit()`` (DE43e); DE31's invocation handle reuses it.
        """

        async def admit(owned: AsyncTx) -> DurableAdmission:
            if asyncio.get_running_loop() is not self._loop:
                raise DurableProductError("wrong_loop")
            self._mutation_gate()
            if kind not in ("input", "continue"):
                raise DurableProductError("invalid_request")
            _input_policy(when_idle, when_busy)
            key = request_key(request_id)
            if kind == "continue":
                if (
                    content is not None
                    or when_idle is not None
                    or when_busy is not None
                ):
                    raise DurableProductError("invalid_request")
                message = None
            else:
                if content is None:
                    raise DurableProductError("invalid_request")
                message = _user_message(content)
            return await self._admission(
                owned,
                kind,
                message,
                key,
                when_idle,
                when_busy=when_busy,
                in_commit=True,
            )

        return await admit_in(self._session, tx, admit)

    async def _admission(
        self,
        tx: AsyncTx,
        kind: str,
        message: AgentUserMessage | None,
        key: str | None,
        when_idle: str | None,
        *,
        when_busy: str | None = None,
        in_commit: bool = False,
        busy_only: bool = False,
        explicit: bool = False,
        provider_text: str | None = None,
        system: str | None = None,
        context: tuple[tuple[CustomMessageRecord, ...], list[bool]] | None = None,
        entry: dict[str, Any] | None = None,
        started: list[bool] | None = None,
    ) -> DurableAdmission:
        """The admission both entry points share (Pi ``admitSubmission``).

        A known request ID returns its submission before any check or write.
        Active runs receive queued inputs. Once a run settles, a finishing
        resume still owns execution. A host transaction cannot wait for it
        while holding the Session line, so it refuses a fresh idle start.
        A new input's ``provider_text`` is checked after that and recorded
        in the same commit (DE44t). ``context``: the next-turn custom
        messages a new run's input carries (DE44zf), placed after its entry
        in this commit, and a list that records whether they were placed.
        ``entry``: the application kind and data an input is placed under
        (Pi ``InputEntry``; DE44zg: an extension's custom message), else
        ``pi.user``. ``started`` records that this commit started a run
        (DE44zi).
        """
        value = self._header()
        cid = value["conversation"]
        storage = self._session._owner.storage
        if key is not None:
            existing = same_type(await tx.submission_by_request(cid, key), kind)
            if existing is not None:
                return _input_receipt(existing)
        provider_text = _provider_text(provider_text)
        latest = value.get("latest_generation")
        if (
            kind == "input"
            and latest is not None
            and run_membership(storage, cid, latest)["active"]
        ):
            # The run's retry evidence must validate before the first write,
            # as for an idle admission: a store that refuses its runs takes
            # no input either.
            retry_edges(storage, value)
            return await _referenced(
                tx,
                await admit_product_queue(
                    tx,
                    cid,
                    InputDraft(kind, key, message, entry, when_busy=when_busy),
                ),
                message,
                provider_text,
            )
        if in_commit and (self._resuming() or self._pending_compactions()):
            # The owner of execution would run a fresh start; the commit
            # holds the Session line and cannot wait for it.
            raise DurableProductError("already_admitted" if kind == "input" else "busy")
        self._admission_gates(
            value, kind, when_idle, busy_only=busy_only, explicit=explicit
        )
        # A new run, also one behind kept items, takes this catalog (DE44p).
        value = await self._boundary_catalog(tx, value)
        if (
            kind == "input"
            and doc_stored(tx, INBOX, cid)
            and (await tx.doc(INBOX, conversation_id=cid))["items"]
        ):
            # Items a failed run kept go first (DE19d), also behind a continue
            # that ran before any input set the initial binding. Idle, the
            # busy policy does not apply: the input follows them (Pi).
            queued = await admit_product_queue(
                tx,
                cid,
                InputDraft(kind, key, message, entry, system=system),
                idle_modes=queue_modes(self._queue_modes),
            )
            _started(started, queued)
            await _place_custom(tx, cid, context, queued)
            return await _referenced(tx, queued, message, provider_text)
        await tx.conversation(cid)
        template = decode_canonical(value["template"])
        assert type(template) is AgentProviderRequestSnapshot
        if _unseeded(value):
            # The first write after DE41 activation: the imported history
            # becomes the context in the commit of the first admission.
            if self._legacy_seed is None:
                raise DurableProductError("imported_history")
            seeded = await tx.append_entry(cid, self._legacy_seed)
            (await tx.doc(HEADER))["legacy_seed"] = seeded.id
            template = await self._store_seeding_start(tx, storage, value, template)
        saved = peek_document(storage, LIVE, cid)
        failure = None if saved is None else saved["value"].get("runFailure")
        if kind == "continue":
            placed = await start_continue(
                tx, cid, key, queue_modes(self._queue_modes), template, failure
            )
            return _input_receipt(placed)
        assert message is not None
        placed_entry = await tx.append_entry(
            cid,
            message_entry(message) if entry is None else input_entry(message, entry),
        )
        task_id = await tx.create_task(
            GENERATION_ADMISSION,
            encode_canonical(seed(template, message, system)),
            ownership={"kind": "conversation"},
            conversation_id=cid,
            trace=None,
        )
        placed = await open_run(
            tx,
            cid,
            placed_entry.id,
            task_id,
            key,
            clear_failure=failure is not None,
            system=system,
        )
        binding = await tx.doc(HEADER)
        if value["initial_generation"] is None:
            binding.update(
                {"initial_entry": placed_entry.id, "initial_generation": task_id}
            )
        binding["latest_generation"] = task_id
        admitted = _input_receipt(placed)
        _started(started, admitted)
        await _place_custom(tx, cid, context, admitted)
        return await _referenced(tx, admitted, message, provider_text)

    def _admission_gates(
        self,
        value: Tree,
        kind: str,
        when_idle: str | None,
        *,
        busy_only: bool = False,
        explicit: bool = False,
    ) -> None:
        """Busy, idle and product refusals, all before the first write.

        ``busy_only`` (an ordinary admission while execution is owned) ends
        with ``idle`` where an idle admission would start, after the same
        legacy and busy refusals as the admission itself. ``explicit`` marks
        ``steer``/``follow_up``, which tell a legacy store's states apart."""
        storage = self._session._owner.storage
        latest = value.get("latest_generation")
        cid = value["conversation"]
        if value["initial_generation"] is not None and latest is None:
            # An older unkeyed store retains its single input; a continue
            # waits until its generation ended.
            if kind == "input":
                if explicit:
                    raise DurableProductError(
                        "incompatible" if latest_active(storage, value) else "idle"
                    )
                raise DurableProductError("already_admitted")
            if any(row["state"]["status"] != "terminal" for row in tasks(storage)):
                raise DurableProductError("busy")
        # Continue, reset, fork and clone all require the same idle gate.
        if (
            kind == "continue"
            and latest is not None
            and run_membership(storage, cid, latest)["active"]
        ):
            raise DurableProductError("busy")
        if when_idle == "reject" or busy_only:
            raise DurableProductError("idle")
        template = decode_canonical(value["template"])
        assert type(template) is AgentProviderRequestSnapshot
        try:
            check_seed_anchors(template.request)
        except Exception:  # noqa: BLE001 - no request contents in errors
            # A template stored before DE21 checked seed anchors would fault
            # its generation before the provider; refuse it here instead.
            raise DurableProductError("incompatible") from None
        if latest is not None or value["initial_generation"] is not None:
            # Retry edges must validate: since DE19c a retry keeps its run, so
            # a later run, also in a session with tools, never enters its
            # request.
            retry_edges(storage, value)
            # A live conversation compaction (DE29h) is not a run: Pi admits
            # beside it, and the next resume drives both.
            if other_live_work(storage, cid):
                raise DurableProductError("incompatible")

    async def _run_unanswered(self, task_id: int) -> str | None:
        """Why the run ``task_id`` names ended without an answer, or None.

        Private for the CLI: a generation can complete while its run ended
        unanswered (a queued reset after tools, Pi runFailure). SDK callers
        read the inputs' settlements through their submissions.
        """
        self._check("durable_run_unanswered")
        task = product_task_id(task_id)
        return await self._read(
            lambda: unanswered_reason(
                self._session._owner.storage, self._conversation_id, task
            )
        )

    async def _submission_record(self, submission_id: int) -> SubmissionRecord | None:
        self._check("durable_submission")
        sid = product_task_id(submission_id)
        return await self._read(
            lambda: scoped_record(
                self._session._owner.storage, self._conversation_id, sid
            )
        )

    async def get_submission(self, submission_id: int) -> DurableSubmission | None:
        record = await self._submission_record(submission_id)
        return None if record is None else DurableSubmission(record.id, self)

    async def submission_status(self, submission_id: int) -> SubmissionRecord:
        record = await self._submission_record(submission_id)
        if record is None:
            raise DurableProductError("not_found")
        return record

    async def wait_submission(self, submission_id: int) -> SubmissionRecord:
        self._check("durable_submission_wait")
        sid = product_task_id(submission_id)
        try:
            return await wait_submission(self._session, self._conversation_id, sid)
        except Exception as error:  # noqa: BLE001 - expose only public refusal codes
            raise self._product_error(error) from None

    async def inspect(
        self,
        task_id: int | None = None,
        *,
        limit: int = 128,
        cursor: Cursor | None = None,
    ) -> TaskInspection | InspectionPage | None:
        self._check("durable_inspect")
        if (
            type(limit) is not int
            or not 1 <= limit <= 128
            or cursor is not None
            and type(cursor) is not Cursor
            or task_id is not None
            and (cursor is not None or limit != 128)
        ):
            raise DurableProductError("invalid_request")
        if task_id is not None:
            task_id = product_task_id(task_id)
        value = await self._read(self._header)
        if task_id is None:
            return await ainspect_live(
                self._session,
                conversation_id=value["conversation"],
                limit=limit,
                cursor=cursor,
                support=self._support(),
                restart_limit=self._restart_policy,
            )
        row = await ainspect_task(
            self._session,
            task_id,
            support=self._support(),
            restart_limit=self._restart_policy,
        )
        if row is not None and row.conversation_id != value["conversation"]:
            raise DurableProductError("incompatible")
        return row

    async def observe_completed(self) -> CompletedWatch:
        self._check("durable_observe_completed")
        value = await self._read(self._header)
        watch = await observe_completed(self._session, value["conversation"])
        if self._closing:
            watch.stop()
            raise DurableProductError("closed")
        # Watches that ended and run no callback are not kept (the reentry
        # check needs only running callbacks): a caller that replaces its
        # watch (the TUI after each fork) would otherwise retain every old
        # snapshot until close.
        self._watches[:] = [
            w
            for w in self._watches
            if not w._closed.done() or w._consumer_task is not None
        ]
        self._watches.append(watch)
        return watch

    def _selected(self, selection: DurableRunSelection | None) -> tuple[Tree, Tree]:
        value = self._header()
        return value, select_run(self._session._owner.storage, value, selection)

    async def _scheduler_for_run(
        self, value: Tree, catalog: RecoveryCatalog
    ) -> TaskScheduler:
        if self._profile is None:
            raise DurableProductError("profile_required")
        if list(self._profile._selection) != value["selection"]:
            raise DurableProductError("incompatible")
        profile = self._profile
        if self._scheduler is None:
            scheduler = await owned_call(
                lambda: TaskScheduler(
                    self._session,
                    (*self._builtins(profile, catalog, self._after_failed_run),),
                    restart_limit=self._restart_policy,
                    agent=self._agent,
                )
            )
            self._catalog = catalog
            self._policy_in_use = after_failed_run(self._after_failed_run)
            self._scheduler = scheduler
            # DE31b: a task's handle admits here through ``_admission``.
            register_product(scheduler, self)
            await scheduler.aopen()
        elif self._catalog != catalog:
            raise DurableProductError("incompatible")
        return self._scheduler

    def _builtins(
        self, profile: DurableProviderProfile, catalog: RecoveryCatalog, policy: str
    ) -> tuple[Task[Any, Any, Any], ...]:
        """The scheduler's built-in definitions for ``profile``: the
        generation reads the stored thinking level and auto-retry (DE43c5)."""
        return (
            profile._bound_definition(
                catalog,
                queue_modes(self._queue_modes),
                after_failed_run(policy),
                agent=self._agent is not None,
                thinking_source=lambda: self._configured.get("thinkingLevel"),
                retry_source=lambda: self._configured.get("autoRetry"),
            ),
            _captured_tool_definition(replace(self._tool_driver, catalog=catalog)),
            profile._compaction_definition(
                self._settings, queue_modes(self._queue_modes)
            ),
        )

    def _preflight_ownership(self, root: Tree) -> tuple[list[Tree], list[Tree]]:
        storage = self._session._owner.storage
        rows = tasks(storage)
        allowed = {root["id"]}
        live_children = [
            row
            for row in rows
            if row.get("owner") == root["id"] and row["state"]["status"] != "terminal"
        ]
        checkpoint = root["state"].get("checkpoint", {})
        # DE29h: a generation waiting for its blocking or overflow
        # compaction has no round to read.
        waited = waited_compaction(root)
        # DE25c: a drained generation waits on its run-end tasks, which the
        # agent's afterRun hooks asked for; they are of any extension kind.
        run_end = (
            set(checkpoint.get("tasks", ()))
            if checkpoint.get("phase") == "drain"
            else set()
        )
        if run_end:
            allowed.update(run_end)
        elif waited is None and (
            live_children
            or root["state"]["status"] == "waiting"
            or checkpoint.get("phase") in ("tools", "blocked")
        ):
            doc, _, _, _ = round_facts(storage, root, rows)
            allowed.update(doc["value"]["tools"])
        for row in rows:
            if row["state"]["status"] == "terminal" or admitted_compaction(row, root):
                # DE29h: a compaction of this conversation, or the one the
                # generation waits for, runs on the product's scheduler.
                continue
            if (
                row["conversationId"] != root["conversationId"]
                or row["id"] not in allowed
            ):
                raise DurableProductError("foreign_live_task")
            if row["id"] != root["id"] and (
                row.get("owner") != root["id"]
                or row["kind"] != self._tool.name
                and row["id"] not in run_end
            ):
                raise DurableProductError("foreign_live_task")

        return rows, live_children

    def _preflight(self, root: Tree, value: Tree) -> RecoveryCatalog:
        _, live_children = self._preflight_ownership(root)
        storage = self._session._owner.storage

        try:
            catalog = RecoveryCatalog.capture(
                value, _tool_tree(self._tool), self._rebinds
            )
            for row in live_children:
                if row["state"].get("checkpoint", {}).get("phase") != "execute":
                    continue
                saved = peek_document(
                    storage, RECEIPT_DOC, row["conversationId"], row["id"]
                )
                raw = {} if saved is None else saved["value"]
                if type(raw) is dict and not raw and "restarts" in row:
                    counter(row["restarts"])
            # A run recovers unchanged when this catalog has every tool of
            # the one it was bound with (it may have more, DE44p).
            if not catalog.covers:
                self._recovery_preflight(storage, root, live_children, catalog)
            return catalog
        except (ValueError, TypeError, KeyError, IndexError):
            raise DurableProductError("incompatible") from None

    def _recovery_preflight(
        self,
        storage: Storage,
        root: Tree,
        children: list[Tree],
        catalog: RecoveryCatalog,
    ) -> None:
        # No old provider request, pre-intent child or mixed safe replay can
        # enter the exception. Refusal occurs before the scheduler is opened.
        if (
            self._rebinds
            and root["state"].get("checkpoint", {}).get("phase") != "tools"
            and not children
            and not (
                root["abortRequested"]
                or root["background"]
                or root.get("abandonOnRestart")
            )
        ):
            # DE44p: on the ordinary binding a run before its tool round asks
            # with its catalog narrowed to this one (``next_snapshot``).
            return
        if (
            root["state"].get("checkpoint", {}).get("phase") != "tools"
            or root["abortRequested"]
            or root["background"]
            or root.get("abandonOnRestart")
        ):
            raise DurableProductError("incompatible")
        rows = tasks(storage)
        _, assistant, snapshot, _ = round_facts(storage, root, rows)
        # The admission's own changed-catalog frontier predicate (DE13e).
        changed_frontier(storage, root, rows, catalog)
        catalog.next_snapshot(self._header(), root["conversationId"], snapshot)
        for row in children:
            frame = row["state"]["checkpoint"]
            # At the restart limit a call ends without running again, so it
            # needs no current capability (R15-2b); a pre-intent call too.
            # On the ordinary binding a pre-intent call resolves against
            # this catalog, as Pi's ``resolveTool``: a tool it lacks or
            # changed settles ``tool_unavailable`` (DE44p).
            limited = self._limit_ends(row) or (
                self._rebinds and frame["phase"] == "call"
            )
            if not (limited and frame["phase"] == "call"):
                decision = committed(storage, row, _tool_tree(self._tool), catalog.row)
                if decision.disposition == "replay" and not limited:
                    raise DurableProductError("incompatible")
            if frame["phase"] == "execute":
                call_id = row["input"]["callId"]
                call = next(
                    c
                    for c in assistant.tool_calls
                    if c.provider_correlation_id == call_id
                )
                catalog.validate_intent(frame["intent"], call.tool_name)

    def _limit_ends(self, row: Tree) -> bool:
        """Whether this owner's restart limit ends the call when it next runs.

        Opening the scheduler first counts the restart of a cold running row.
        Only a count the ending can record qualifies: any other row keeps its
        existing classification, so a valid receipt still settles first.
        """
        restarts = row.get("restarts", 0)
        if row["state"]["status"] == "running" and type(restarts) is int:
            restarts += 1
        try:
            counter(restarts)
        except ValueError:
            return False
        return restarts > 0 and self._restart_policy.reached({"restarts": restarts})

    def _run_selection(
        self, selection: DurableRunSelection | None
    ) -> DurableRunSelection | None:
        selection = self._selection if selection is None else selection
        if selection is not None and type(selection) is not DurableRunSelection:
            raise DurableProductError("invalid_request")
        return selection

    def _own_close_stop(self, operation: RunOperation, error: BaseException) -> bool:
        if not (
            operation.close_requested
            and self._close_work is not None
            and self._closing
            and self._session.failure is None
        ):
            return False
        if isinstance(error, ProjectionClosed):
            return error.reason in ("stopped", "ended")
        return self._product_error(error).code == "closed"

    def _start_operation(self, selection: DurableRunSelection | None) -> RunOperation:
        self._mutation_gate()
        operation: RunOperation | None = None

        def install(work: asyncio.Task[DurableRunResult]) -> None:
            nonlocal operation
            operation = RunOperation(selection, work)
            self._current = operation
            waiters, self._resume_waiters = self._resume_waiters, []
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_result(None)

        async def serialized() -> DurableRunResult:
            assert operation is not None
            async with self._control:
                operation.executing = True
                try:
                    self._mutation_gate()
                    return await self._run_to_rest(selection)
                except BaseException as error:
                    if isinstance(error, asyncio.CancelledError):
                        raise
                    raise self._operation_failure(operation, error) from None

        self._spawn(serialized, install)
        assert operation is not None
        return operation

    def _operation_failure(
        self, operation: RunOperation, error: BaseException
    ) -> DurableProductError:
        if self._own_close_stop(operation, error):
            return DurableProductError("closed")
        return self._product_error(error)

    async def resume(
        self, selection: DurableRunSelection | None = None, **unsupported: object
    ) -> DurableRunResult:
        _options(unsupported)
        self._check("durable_resume")
        self._mutation_gate()
        selection = self._run_selection(selection)
        current = self._current
        if current is not None and not current.task.done():
            if current.selection != selection:
                raise DurableProductError("selection_required")
            work = current.task
        else:
            work = self._start_operation(selection).task
        return await asyncio.shield(work)

    def _admission_check(self) -> None:
        self._mutation_gate()
        if self._session.failure is not None:
            raise DurableProductError("closed")

    async def _run(
        self,
        selection: DurableRunSelection | None,
        compactions: tuple[int, ...] = (),
        *,
        boundary: bool = True,
        live: bool = True,
    ) -> DurableRunResult:
        if self._scheduler is not None:
            await self._scheduler.apause()
        await self._refresh_catalog()
        if boundary and selection is None and await self._read(self._deferred_boundary):
            await self._commit_deferred_boundary()
        value, root = await self._read(lambda: self._selected(selection))
        # DE29h: a live conversation compaction (also one a reopen finds)
        # runs on this scheduler; the run returns once it is terminal.
        storage = self._session._owner.storage
        own = compactions
        if self._profile is not None and live:
            # Without a profile nothing can run them; a terminal run still
            # returns its committed result.
            compactions = (
                *compactions,
                *await self._read(
                    lambda: live_compactions(storage, value["conversation"])
                ),
            )
        # Read here and once more for the result: every commit wakes the wait
        # through the bridge, and a read per commit (a running tool's
        # progress) would take the whole history each time.
        watch = await observe_completed(
            self._session, value["conversation"], live=False
        )
        self._watches.append(watch)
        wake = asyncio.Event()

        async def read(_: object) -> None:
            return None

        watch.start(read)

        bridge = ProductWake(self._session, wake)
        watcher = asyncio.create_task(watch.wait_closed())
        closed = asyncio.create_task(self._session.await_closed())
        scheduler = None
        checked = False
        try:
            if root["state"]["status"] != "terminal" or compactions:
                if self._profile is None:
                    raise DurableProductError("profile_required")
                catalog = await self._read(lambda: self._preflight(root, value))
                scheduler = await self._scheduler_for_run(value, catalog)
                await scheduler.apause()
                self._admission_check()
                # Its preflight passed: this drive retires marked work.
                self._checked_drives += 1
                checked = True
                scheduler.resume()
            self._admission_check()
            return await self._wait_result(
                root,
                value,
                watch,
                wake,
                watcher,
                closed,
                follow=scheduler is not None and selection is None,
                compactions=frozenset(compactions),
                drained=frozenset(compactions) if own else None,
            )
        finally:
            self._checked_drives -= checked
            bridge.stop()
            watch.stop()
            with contextlib.suppress(ValueError):  # observe_completed may prune it
                self._watches.remove(watch)
            watcher.cancel()
            closed.cancel()
            await asyncio.gather(watcher, closed, return_exceptions=True)
            if scheduler is not None:
                try:
                    await scheduler.apause()
                except SessionClosedError:
                    if not self._closing or self._session.failure is not None:
                        raise

    async def _run_to_rest(
        self,
        selection: DurableRunSelection | None,
        compactions: tuple[int, ...] = (),
        *,
        boundary: bool = True,
    ) -> DurableRunResult:
        """``_run`` until no run newer than its result exists after its pause.

        After the pause, still under the product control, a compaction
        summary that finished between the run's last check and the pause
        may have started a run (DE29c drain), or a boundary a successor; it
        may even have ended already. Under the control nothing else starts
        one (idle admissions wait for the control, a host commit refuses a
        fresh start while this executes), so it belongs to this resume or
        drive: execute it too (or read its result) and return the newest.
        """
        result = await self._run(selection, compactions, boundary=boundary)
        while (
            selection is None
            and result.status != "held"
            and await self._read(lambda: self._newer_run(result.task_id))
        ):
            # Follow the newer run only: the compactions the first pass
            # waited for are terminal, and one admitted since finishes
            # through its own call (or the next resume), not this one. A
            # terminal newer run is only read: no deferred boundary is
            # committed and the scheduler stays paused.
            result = await self._run(None, (), boundary=False, live=False)
        return result

    def _newer_run(self, returned: int) -> bool:
        latest = self._header().get("latest_generation")
        return latest is not None and latest > returned

    async def _wait_result(
        self,
        root: Tree,
        value: Tree,
        watch: CompletedWatch,
        wake: asyncio.Event,
        watcher: asyncio.Task[Any],
        closed: asyncio.Task[Any],
        *,
        follow: bool = False,
        compactions: frozenset[int] = frozenset(),
        drained: frozenset[int] | None = None,
    ) -> DurableRunResult:
        storage = self._session._owner.storage

        def still_compacting() -> bool:
            return any(
                terminal_compaction(storage, task_id) is None for task_id in compactions
            )

        while True:
            wake.clear()
            # Read the awaited compactions before the run: a drain commits
            # the compaction's end and its run's start together, so a
            # terminal compaction read first guarantees the successor read
            # after it sees that run.
            pending = bool(compactions) and await self._read(still_compacting)
            metadata, held = await self._root_state(root, value)
            if follow and metadata.status == "terminal":
                successor = await self._read(lambda: self._successor(root))
                if successor is not None and drained is not None:
                    # ``compact()`` executes only the runs a compaction's
                    # summary started (DE29c drain; any compaction, its
                    # scheduler ran them all) and the runs their endings
                    # start, not one another admission started meanwhile.
                    # The successor is the latest run: follow its chain
                    # back, as earlier links may have ended unobserved.
                    found, placers = successor, drained
                    chain = await self._read(
                        lambda: drained_by(storage, value, found["id"], placers)
                    )
                    if chain is not None:
                        drained = drained | chain
                    else:
                        successor = None
                if successor is not None:
                    # A boundary started the next run in the commit that
                    # ended this one; the same explicit resume executes it.
                    root = successor
                    continue
            settled = (metadata.status == "terminal" or held) and not pending
            if settled:
                snapshot = await watch.drain()
                return DurableRunResult(
                    root["id"],
                    "terminal" if metadata.status == "terminal" else "held",
                    metadata,
                    snapshot,
                )
            changed = asyncio.create_task(wake.wait())
            try:
                ready, _ = await asyncio.wait(
                    (changed, watcher, closed), return_when=asyncio.FIRST_COMPLETED
                )
                if watcher in ready or closed in ready:
                    raise DurableProductError("closed")
            finally:
                changed.cancel()
                await asyncio.gather(changed, return_exceptions=True)

    async def _root_state(self, root: Tree, value: Tree) -> tuple[Any, bool]:
        metadata = await ainspect_task(
            self._session,
            root["id"],
            support=self._support(),
            restart_limit=self._restart_policy,
        )
        if metadata is None:
            raise DurableProductError("incompatible")
        held = _holds(metadata.reason) and metadata.status != "terminal"
        if not held and metadata.status != "terminal":
            cursor = None
            while True:
                page = await ainspect_live(
                    self._session,
                    conversation_id=value["conversation"],
                    cursor=cursor,
                    support=self._support(),
                    restart_limit=self._restart_policy,
                )
                held = any(_holds(row.reason) for row in page.tasks)
                if held or page.next is None:
                    break
                cursor = page.next
            if held:
                # The hold may have committed after the first parent read.
                # Preserve the parent's own derived reason, not a child's.
                metadata = await ainspect_task(
                    self._session,
                    root["id"],
                    support=self._support(),
                    restart_limit=self._restart_policy,
                )
                if metadata is None:
                    raise DurableProductError("incompatible")
        return metadata, held

    async def _commit_deferred_boundary(self) -> None:
        cid = self._conversation_id
        modes = queue_modes(self._queue_modes)
        # The open scheduler's generations settle failures under the policy
        # they captured; the deferred boundary follows the same one.
        policy = after_failed_run(self._policy_in_use or self._after_failed_run)

        async def boundary(tx: AsyncTx) -> bool:
            # Recheck on the line in this commit, before any table write: no
            # other commit can change the transcript in between.
            try:
                ready = self._deferred_boundary()
            except Exception:  # noqa: BLE001 - an unreadable store writes nothing
                return False
            if not ready:
                return False
            value = await self._boundary_catalog(tx, self._header())
            if not RecoveryCatalog.capture(value, _tool_tree(self._tool)).unchanged:
                # A live task keeps the catalog it was bound with.
                return False
            return await idle_boundary(tx, cid, modes, policy)

        started: bool = await self._session.acommit(boundary)
        del started
        # A rebound catalog becomes the open scheduler's before it runs.
        await self._refresh_catalog()

    async def _boundary_catalog(self, tx: AsyncTx, value: Tree) -> Tree:
        """At a run boundary on the ordinary binding (DE44p): a store bound
        with another catalog takes this session's when no task is live; the
        header value the boundary seeds from."""
        if not self._rebinds:
            return value
        current = _tool_tree(self._tool)
        from .native.durable.catalog_rebinding import catalog_differs

        if not catalog_differs(value, current):
            return value
        header_doc = await tx.doc(HEADER)
        storage = self._session._owner.storage
        if not _rebind_idle(header_doc, storage, value, current, seeding=True):
            return value
        self._catalog_stale = True
        return cast(Tree, header_doc.snapshot().thaw())

    def _deferred_boundary(self) -> bool:
        """Whether the latest run ended with items queued behind it."""
        if self._profile is None:
            return False
        value = self._header()
        latest = value.get("latest_generation")
        storage = self._session._owner.storage
        if (
            latest is None
            or run_membership(storage, value["conversation"], latest)["active"]
        ):
            return False
        saved = peek_document(storage, INBOX, value["conversation"])
        if saved is None or not saved["value"]["items"]:
            return False
        # A retry newer than the latest run needs its explicit selection
        # first; a boundary must not start a run past it (DE19c).
        if any(new_id > latest for new_id in retry_edges(storage, value)):
            return False
        # The run's result must be readable before the boundary writes.
        capture(storage, value["conversation"])
        # The ordinary binding takes its catalog at the boundary (DE44p).
        return (
            self._rebinds
            or RecoveryCatalog.capture(value, _tool_tree(self._tool)).unchanged
        )

    def _successor(self, root: Tree) -> Tree | None:
        latest = self._header().get("latest_generation")
        if latest is None or latest <= root["id"]:
            return None
        row = self._session._owner.storage.task(TaskId(latest))
        if row is None:
            raise DurableProductError("incompatible")
        return cast(Tree, row.to_tree())

    async def adjudicate_interrupted(
        self, task_id: int, *, nonce: str, **unsupported: object
    ) -> DurableAdjudication:
        """Explicitly end an uncertain historical attempt without invoking it.

        Replaying a validated decision may be auth-free. Fresh admission needs
        a matching profile; only a later explicit resume can execute a provider.
        """
        from .native.durable.historical_evidence import AUDIT

        _options(unsupported)
        task_id = self._operator_admit("durable_adjudicate_interrupted", task_id, nonce)
        return await self._decide(task_id, nonce, AUDIT)

    async def verify_blocked(
        self,
        task_id: int,
        *,
        nonce: str,
        witness: str | Path | None = None,
        **unsupported: object,
    ) -> DurableAdjudication:
        """Verify a stored receipt or a local witness export for this blocked call."""
        from .native.durable.historical_evidence import VERIFICATION

        _options(unsupported)
        task_id = self._operator_admit("durable_verify_blocked", task_id, nonce)
        if witness is not None and not isinstance(witness, (str, Path)):
            raise DurableProductError("not_supported")
        return await self._decide(
            task_id, nonce, VERIFICATION, None if witness is None else Path(witness)
        )

    def _operator_admit(self, method: str, task_id: int, nonce: str) -> int:
        self._check(method)
        self._mutation_gate()
        task_id = product_task_id(task_id)
        DurableRunSelection(task_id, nonce)
        return task_id

    async def _decide(
        self, task_id: int, nonce: str, family: Any, witness_path: Path | None = None
    ) -> DurableAdjudication:
        from .native.durable import adjudication
        from .native.durable.verification_witness import Witness, read_witness

        def target(witness: Witness | None) -> Any:
            value = self._header()
            if (
                self._profile is not None
                and list(self._profile._selection) != value["selection"]
            ):
                raise DurableProductError("incompatible")
            storage = self._session._owner.storage
            found = adjudication.winner(storage, value, task_id, nonce, family, witness)
            if found is not None:
                return found
            if self._profile is None:
                raise DurableProductError("profile_required")
            adjudication.refuse_second_decision(storage, value, task_id)
            current = _tool_tree(self._tool)
            catalog = RecoveryCatalog.capture(value, current, self._rebinds)
            if self._scheduler is not None and self._catalog != catalog:
                raise DurableProductError("incompatible")
            return adjudication.prepare(
                storage, self._path, self._workspace, task_id, current, family, witness
            )

        async def authorize() -> DurableAdjudication:
            try:
                adjudication.metadata(self._scheduler, drained=False)
                if self._scheduler is not None:
                    await self._scheduler.apause()
                adjudication.metadata(self._scheduler)
                # Keep private fixed policy codes across this operation only.
                witness = (
                    None
                    if witness_path is None
                    else await owned_call(lambda: read_witness(witness_path))
                )
                chosen = await owned_call(
                    lambda: self._session.read_on_line(lambda: target(witness))
                )
                if type(chosen) is DurableAdjudication:
                    return chosen
                return await owned_call(
                    lambda: adjudication.commit(
                        self._session,
                        self._path,
                        self._workspace,
                        _tool_tree(self._tool),
                        chosen,
                        nonce,
                        self._scheduler,
                        family,
                    )
                )
            except ResolutionError as error:
                raise DurableProductError(error.code) from None

        return await self._owned(authorize)

    async def authorize_retry(
        self, task_id: int, *, nonce: str, **unsupported: object
    ) -> ResolutionResult:
        _options(unsupported)
        self._check("durable_authorize_retry")
        self._mutation_gate()
        task_id = product_task_id(task_id)
        DurableRunSelection(task_id, nonce)

        async def authorize() -> ResolutionResult:
            value = await self._read(self._header)
            catalog = RecoveryCatalog.capture(
                value, _tool_tree(self._tool), self._rebinds
            )
            if not catalog.unchanged:
                raise DurableProductError("incompatible")
            scheduler = await self._scheduler_for_run(value, catalog)
            await scheduler.apause()

            row, request, winner = await self._read(
                lambda: self._retry_proposal(value, task_id, nonce)
            )
            if winner is not None:
                return winner
            if earlier_binding(value, task_id):
                # DE43c5: its run was seeded before a model change; the
                # rebound generation cannot send the old model's request.
                raise DurableProductError("incompatible")

            await self._read(lambda: self._retry_preflight(value, row))
            target = await scheduler.aresolution_target(task_id)
            from .native.durable.resolution import aresolve

            def link(tx: SyncTx, new_id: int) -> None:
                # The retry's run link commits with its audit edge (DE19c).
                storage = self._session._owner.storage
                link_retry(tx, storage, self._header(), task_id, new_id)

            return await aresolve(
                scheduler,
                target,
                nonce=nonce,
                new_request=cast(AgentProviderRequestSnapshot | None, request),
                link=link if request is not None else None,
            )

        return await self._owned(authorize)

    def _retry_proposal(
        self, value: Tree, task_id: int, nonce: str
    ) -> tuple[Tree, object, ResolutionResult | None]:
        storage = self._session._owner.storage
        row_record = storage.task(TaskId(task_id))
        if (
            row_record is None
            or row_record.to_tree()["conversationId"] != value["conversation"]
        ):
            raise DurableProductError("incompatible")
        row = cast(Tree, row_record.to_tree())
        edges = retry_edges(storage, value)
        request = None
        if row["kind"] == GENERATION_NAME:
            # The retried request is the seed of the source's run (DE19c);
            # only a product run's generation or a validated retry qualifies.
            run_id = (
                generation_run(storage, value, task_id)
                if value.get("latest_generation") is not None
                else None
            )
            if run_id is None:
                if task_id != value["initial_generation"] and task_id not in edges:
                    raise DurableProductError("incompatible")
                request = bound_seed(storage, value)
            elif task_id != run_id and task_id not in edges:
                raise DurableProductError("incompatible")
            else:
                request = run_seed(storage, value, run_id)
        proposed = {
            "source_task_id": task_id,
            "new_request": None if request is None else encode_canonical(request),
        }
        winner = _winner(storage, value["conversation"], nonce, proposed)
        if winner is not None:
            return row, request, winner
        if request is not None:
            if any(source == task_id for source, _ in edges.values()):
                raise DurableProductError("successor_exists")
            if any(
                r["kind"] == GENERATION_NAME
                and r["id"] != task_id
                and r["state"]["status"] != "terminal"
                for r in tasks(storage)
            ):
                raise DurableProductError("foreign_live_task")
        return row, request, None

    def _retry_preflight(self, value: Tree, row: Tree) -> None:
        root = row
        if row["kind"] != GENERATION_NAME:
            parent = self._session._owner.storage.task(TaskId(row["owner"]))
            if parent is None:
                raise DurableProductError("incompatible")
            root = cast(Tree, parent.to_tree())
            if not owns_round(self._session._owner.storage, value, root["id"]):
                raise DurableProductError("incompatible")
        self._preflight_ownership(root)

    def _start_close(self) -> asyncio.Task[None]:
        self._check("durable_close", closing=True)
        if self._close_work is not None:
            return self._close_work

        def install(work: asyncio.Task[None]) -> None:
            self._close_work = work
            self._closing = True

        async def finish() -> None:
            try:
                try:
                    self._session.request_close()
                    if self._current is not None:
                        self._current.close_requested = True
                    for watch in self._watches:
                        watch.stop()
                finally:
                    await self._session.aclose()
            finally:
                # Native errors stay on this same close task, after every
                # admitted owner physically retires. Close never joins itself.
                for work in tuple(self._operations):
                    await self._settle(work)

        return self._spawn(finish, install, track=False)

    async def close(self) -> None:
        """Retire physical ownership, then report a native close failure."""
        await asyncio.shield(self._start_close())

    async def __aenter__(self) -> DurableProductSession:
        self._check("durable_enter")
        return self

    async def __aexit__(self, *args: object) -> None:
        work = self._start_close()
        interrupted = False
        while not work.done():
            try:
                await asyncio.shield(work)
            except asyncio.CancelledError:
                interrupted = True
        work.result()
        if interrupted and not (len(args) > 1 and args[1] is not None):
            raise asyncio.CancelledError

    # -- fork, reset and tree (DE30f) ----------------------------------------

    def _bound(self) -> int:
        """The bound conversation as committed (read on the line)."""
        saved = peek_document(self._session._owner.storage, HEADER, None)  # type: ignore[arg-type]
        if saved is None or type(saved["value"]) is not dict:
            return self._conversation_id
        return safe_integer(saved["value"]["conversation"])

    async def reset(
        self,
        handoff: str | None = None,
        *,
        request_id: str | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Start a new context (Pi ``Conversation.reset``) in its own commit.

        Writes Pi's ``pi.reset`` entry, opened by ``handoff`` as a user
        message when given. Idle with an empty inbox it is appended at once;
        behind items a failed run kept, a final boundary places them and
        starts their run, which ``resume()`` executes (DE30d). A reset
        refuses ``busy`` while a run is active or a resume runs. A known
        ``request_id`` returns its submission first. The receipt names the
        reset's entry and no generation.
        """
        _options(unsupported)
        self._check("durable_reset")
        self._mutation_gate()
        if handoff is not None:
            product_forks.handoff_text(handoff)
        key = request_key(request_id)
        if self._current is not None and not self._current.task.done():
            if key is not None:
                record = await self._lookup("write", key)
                if record is not None:
                    return _input_receipt(record)
            raise DurableProductError("busy")

        async def admit(tx: AsyncTx) -> DurableAdmission:
            value = self._header()
            cid = value["conversation"]
            if key is not None:
                known = same_type(await tx.submission_by_request(cid, key), "write")
                if known is not None:
                    return _input_receipt(known)
            product_forks.seeded(value)
            self._admission_gates(value, "continue", None)
            record = await admit_reset(
                tx,
                cid,
                handoff,
                request_id=key,
                queue_modes=queue_modes(self._queue_modes),
            )
            return _input_receipt(record)

        return await self._owned(lambda: self._paused_commit(admit))

    async def handoff(
        self, text: str, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """``reset(text)``: a new context opened by ``text`` (Pi's handoff)."""
        _options(unsupported)
        self._check("durable_reset")
        return await self.reset(product_forks.handoff_text(text), request_id=request_id)

    async def fork(self, entry_id: int, **unsupported: object) -> int:
        """Fork the bound conversation at ``entry_id`` and bind the fork.

        One commit creates an ownerless child at the entry (visible from the
        conversation, else ``invalid_request``) with its built-in documents
        and rebinds this session to it; later admissions, runs, reads and
        reopens use the fork, whose context is the parent's at the entry.
        Returns the fork's conversation ID. ``busy`` while a run is active,
        a resume runs or items a failed run kept are queued.
        """
        _options(unsupported)
        self._check("durable_fork")
        self._mutation_gate()
        at = product_forks.entry_id(entry_id)
        return await self._rebind(lambda storage, cid: at)

    async def clone(self, **unsupported: object) -> int:
        """``fork`` at the newest entry visible from the bound conversation;
        ``invalid_request`` when it has none."""
        _options(unsupported)
        self._check("durable_fork")
        self._mutation_gate()

        def newest(storage: Storage, cid: int) -> int:
            found = product_forks.newest_entry(storage, cid)
            if found is None:
                raise DurableProductError("invalid_request")
            return found

        return await self._rebind(newest)

    async def _rebind(self, target: Callable[[Storage, int], int]) -> int:
        if self._current is not None and not self._current.task.done():
            raise DurableProductError("busy")

        async def fork(tx: AsyncTx) -> int:
            value = self._header()
            storage = self._session._owner.storage
            # Before the entry lookup: an unseeded migrated store has no
            # entries yet, and its refusal is ``imported_history``.
            product_forks.seeded(value)
            at = target(storage, value["conversation"])
            self._admission_gates(value, "continue", None)
            return await product_forks.fork_binding(tx, storage, value, at)

        async def commit() -> int:
            child = await self._paused_commit(fork)
            self._conversation_id = child
            return child

        return await self._owned(commit)

    async def _paused_commit(self, change: Callable[[AsyncTx], Awaitable[T]]) -> T:
        if self._scheduler is not None:
            await self._scheduler.apause()
        result: T = await self._session.acommit(change)
        return result

    def _configurable(
        self, profile: DurableProviderProfile | None, fields: Tree
    ) -> None:
        """``configure``'s refusals of a model or setting change."""
        if profile is not None and self._profile is None:
            raise DurableProductError("profile_required")
        if self._imported_refusal is not None and (profile is not None or fields):
            # An unseeded store's first write must be its seed (DE41): a
            # model or setting committed before it would leave the store
            # irreversible, and no run would take it (DE44zk).
            raise DurableProductError("imported_history", reason=self._imported_refusal)

    @property
    def imported_refusal(self) -> str | None:
        """Why a migrated store's imported history cannot be seeded (DE41),
        else ``None``: such a store takes no input, and a configuration
        written before its seed would leave it irreversible (DE44zk)."""
        return self._imported_refusal

    async def imported_history(self) -> tuple[AgentTranscriptMessage, ...]:
        """The imported native branch a migrated store's bound conversation
        starts with (DE41), for display (DE44f): the messages of its seed
        entry, or before the first admission the seed that admission would
        append. Empty for any other store, for an imported history that
        cannot be seeded, and for a conversation that does not see the
        seed. Reads only: nothing is seeded or written."""
        self._check("durable_imported_history")
        from .native.legacy_seed import imported_transcript

        def read() -> tuple[AgentTranscriptMessage, ...]:
            storage = self._session._owner.storage
            value = self._header()
            return imported_transcript(
                storage, value, value["conversation"], lambda: self._legacy_seed
            )

        return await self._read(read)

    async def tree(
        self,
        *,
        limit: int = product_forks.DEFAULT_TREE_LIMIT,
        order: str = "ascending",
        **unsupported: object,
    ) -> ConversationTree:
        """The bound conversation's tree (DE30e): its path to the root and
        the first ``limit`` (1-256) of its fork children in ``order``."""
        _options(unsupported)
        self._check("durable_tree")
        job = product_forks.tree_job(self._session, self._conversation_id, limit, order)
        return product_forks.found_tree(await self._read(job))

    async def children(
        self,
        conversation_id: int | None = None,
        *,
        limit: int = product_forks.DEFAULT_TREE_LIMIT,
        cursor: ChildCursor | None = None,
        order: str | None = None,
        **unsupported: object,
    ) -> Children:
        """One page of a conversation's fork children (the bound one by
        default); ``cursor`` continues a ``tree()`` or ``children()`` page.
        ``not_found`` for an unknown conversation."""
        _options(unsupported)
        self._check("durable_tree")
        cid = self._conversation_id if conversation_id is None else conversation_id
        job = product_forks.children_job(self._session, cid, limit, cursor, order)
        return product_forks.found_children(await self._read(job))

    async def compact(
        self, instructions: str | None = None, **unsupported: object
    ) -> DurableCompaction:
        """Compact the conversation's context (Pi ``Conversation.compact``).

        Admits a manual ``pi.compaction`` in one commit and returns its
        outcome once it is terminal. Idle, it drives the scheduler itself:
        a summary that drains items a failed run kept starts their run,
        which this call executes with the runs that run's ending starts, but
        no run another admission started meanwhile. It also executes a run
        another compaction's summary starts while it drives; one admitted
        meanwhile that is still pending when it returns finishes through its
        own call. While a ``resume()``
        executes, that run's scheduler takes it and the summary queues for
        the run's next boundary; this call waits, and drives what is left
        once the run returns. If the latest run is still active then (a
        refused or failed ``resume()``, or a run admitted since), this call
        stays pending until the next explicit ``resume()`` finishes it.
        Refusals before any write: ``busy`` (a run is
        active but not executing; ``resume()`` first), ``no_input``,
        ``profile_required``, ``invalid_request``, and the drive's preflight
        (``foreign_live_task``, ``incompatible`` for a changed catalog).
        """
        _options(unsupported)
        self._check("durable_compact")
        self._mutation_gate()
        if instructions is not None and type(instructions) is not str:
            raise DurableProductError("invalid_request")
        if self._profile is None:
            raise DurableProductError("profile_required")
        try:
            current = self._current
            if current is None or current.task.done():
                work = self._start_owned(lambda: self._compact_idle(instructions))
            else:
                work = self._spawn(lambda: self._compact_busy(instructions))
            # From admission until its result this compaction may drive the
            # scheduler: fresh starts wait for it or refuse meanwhile.
            self._compaction_work.add(work)
            work.add_done_callback(self._compaction_work.discard)
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - payload-free refusals only
            raise self._product_error(error) from None

    async def _admit_compaction(self, instructions: str | None, *, busy: bool) -> int:
        """The manual compaction and its ``pipy.live`` status in one commit,
        after the product's checks on the line (Pi ``createCompaction``)."""
        from .native.durable.compaction_task import create_compaction

        self._mutation_gate()
        profile, definition = self._profile, self._compaction
        assert profile is not None and definition is not None
        storage = self._session._owner.storage

        def admit(tx: SyncTx) -> int:
            value = self._header()
            if list(profile._selection) != value["selection"]:
                raise DurableProductError("incompatible")
            root = select_run(storage, value, None)
            if not busy:
                if latest_active(storage, value):
                    raise DurableProductError("busy")
                # The checks the drive's preflight makes (foreign live work,
                # a changed tool catalog), before anything is written.
                self._preflight(root, value)
            return create_compaction(
                tx, definition, value["conversation"], "manual", instructions
            )

        return await owned_call(lambda: self._session.commit(admit))

    async def _compact_busy(self, instructions: str | None) -> DurableCompaction:
        task_id = await self._admit_compaction(instructions, busy=True)
        return await self._compaction_result(task_id)

    async def _compact_idle(self, instructions: str | None) -> DurableCompaction:
        if self._catalog_pending() and await self.queued():
            # The summary would start the run of a failed run's kept inputs
            # with the catalog bound before a ``/mcp`` change (the editor,
            # line mode and SDK let it pass while they wait): refused before
            # any write; the next idle admission takes the change and runs
            # them (DE44zh review rounds 4 and 5).
            raise DurableProductError("incompatible")
        task_id = await self._admit_compaction(instructions, busy=False)
        return await self._drive_compaction(task_id)

    async def _drive_compaction(self, task_id: int) -> DurableCompaction:
        """Run the scheduler until the compaction is terminal (under the
        control). No deferred boundary is committed first: a summary that
        drains kept items starts their run itself (DE29c), so on the ordinary
        binding the catalog is rebound first (DE44p)."""
        await self._rebind_before_compaction()
        self._compaction_drives += 1
        try:
            await self._run_to_rest(None, (task_id,), boundary=False)
        finally:
            self._compaction_drives -= 1
        storage = self._session._owner.storage
        done = await self._read(lambda: terminal_compaction(storage, task_id))
        if done is None:
            raise DurableProductError("unavailable")
        return done

    async def _rebind_before_compaction(self) -> None:
        """A compaction offers no tools, but its summary may start the run
        of kept items from the header: take this catalog first when no run
        is live (DE44p)."""
        if not self._rebinds:
            return

        async def rebind(tx: AsyncTx) -> bool:
            value = self._header()
            return await self._boundary_catalog(tx, value) is not value

        rebound: bool = await self._session.acommit(rebind)
        del rebound
        await self._refresh_catalog()

    async def _drive_when_idle(self, task_id: int) -> DurableCompaction | None:
        # Under the control: no admission can start a run meanwhile. Another
        # drive may have finished this compaction while it waited for it.
        storage = self._session._owner.storage
        done = await self._read(lambda: terminal_compaction(storage, task_id))
        if done is not None:
            return done
        if await self._read(lambda: latest_active(storage, self._header())):
            return None
        self._handoff_drives += 1
        try:
            return await self._drive_compaction(task_id)
        finally:
            self._handoff_drives -= 1

    async def _compacting(self) -> bool:
        """Pi ``isCompacting``: the committed ``pipy.live`` lists a
        compaction status. Private for the RPC ``get_state``."""
        self._check("durable_compacting")
        storage = self._session._owner.storage
        return await self._read(lambda: compacting(storage, self._conversation_id))

    async def _request_known(self, request_id: str) -> bool:
        """A committed submission of this conversation holds ``request_id``
        (private for the ordinary RPC's input check, DE44e: a resend of a
        known key is answered with its submission, never checked again)."""
        self._check("durable_request_known")
        key = request_key(request_id)
        assert key is not None
        return await self._lookup("input", key) is not None

    async def _compaction_result(self, task_id: int) -> DurableCompaction:
        """Wait for a compaction admitted during a ``resume()``; once that
        resume returns with the compaction still live, drive it. The drive
        resumes the whole scheduler: while the latest run is active (a
        refused or failed resume, or a run admitted since) only the next
        explicit ``resume()`` executes it, the compaction waits for that."""
        storage = self._session._owner.storage
        wake = asyncio.Event()
        bridge = ProductWake(self._session, wake)
        closed = asyncio.create_task(self._session.await_closed())
        try:
            while True:
                wake.clear()
                done = await self._read(lambda: terminal_compaction(storage, task_id))
                if done is not None:
                    return done
                started = asyncio.get_running_loop().create_future()
                self._resume_waiters.append(started)
                try:
                    done = await self._handoff_step(task_id, started, wake, closed)
                finally:
                    if started in self._resume_waiters:
                        self._resume_waiters.remove(started)
                if done is not None:
                    return done
        finally:
            bridge.stop()
            closed.cancel()
            await asyncio.gather(closed, return_exceptions=True)

    async def _handoff_step(
        self,
        task_id: int,
        started: asyncio.Future[None],
        wake: asyncio.Event,
        closed: asyncio.Task[Any],
    ) -> DurableCompaction | None:
        """Drive the compaction if no resume is registered and the latest run
        is inactive; otherwise wait for a change, that resume, or a new one."""
        current = self._current
        if current is None or current.task.done():
            handoff = self._start_owned(lambda: self._drive_when_idle(task_id))
            self._handoffs.add(handoff)
            handoff.add_done_callback(self._handoffs.discard)
            driven = await asyncio.shield(handoff)
            if driven is not None or self._resuming():
                return driven
            ending: asyncio.Future[Any] = started
        else:
            ending = current.task
        changed = asyncio.create_task(wake.wait())
        try:
            await asyncio.wait(
                (changed, closed, ending), return_when=asyncio.FIRST_COMPLETED
            )
            if closed.done():
                raise DurableProductError("closed")
        finally:
            changed.cancel()
            await asyncio.gather(changed, return_exceptions=True)
        return None

    async def steer(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        provider_text: str | None = None,
    ) -> DurableAdmission:
        """Queue input for the active run's next postTools or final boundary
        (``provider_text`` as for ``submit``)."""
        return await self._busy_input("steer", content, request_id, provider_text)

    async def follow_up(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        provider_text: str | None = None,
    ) -> DurableAdmission:
        """Queue input for the active run's final boundary (``provider_text``
        as for ``submit``)."""
        return await self._busy_input("followUp", content, request_id, provider_text)

    async def _busy_input(
        self,
        mode: str,
        content: str | AgentUserMessage,
        request_id: str | None,
        provider_text: str | None = None,
    ) -> DurableAdmission:
        self._check("durable_busy_input")
        self._mutation_gate()
        if not (
            (type(content) is str and content) or type(content) is AgentUserMessage
        ):
            raise DurableProductError("invalid_request")
        draft = InputDraft(
            "input",
            request_key(request_id),
            _user_message(content),
            when_idle="reject",
            when_busy=mode,
            provider_text=provider_text,
        )
        return await asyncio.shield(
            self._spawn(lambda: self._admit(draft, pause=False, explicit=True))
        )

    async def admit_held_inputs(self) -> tuple[DurableAdmission, ...]:
        """Admit the inputs the ordinary route's extensions queued (DE44zg),
        one commit each, in the order the ordinary queue takes them, each as
        a run of its own once the conversation is idle (DE44zi): the
        ordinary loop takes every extension steer, follow-up and prompt as
        an accepted input of its own after the active run ended, with its
        ``input`` hooks and references (``prepared``), its run's
        ``before_agent_start`` hooks and the next-turn messages waiting.
        While a run is admitted or executes they wait on the route. A run
        that starts retains the next steer or follow-up (``retain``). An
        input is forgotten once its commit stands; each keeps one request
        key, so an admission repeated after a failure replays. The outboxes
        are taken first (``take_outboxes``), as the ordinary loop's intake
        does, and the held entries commit before each input. The runs still
        need ``resume()``. Returns the admissions made."""
        self._check("durable_submit")
        held = self._held_inputs()
        if held is None:
            return ()
        held.take_outboxes()
        admitted: list[DurableAdmission] = []
        # An entry a command appends while this admits (RPC runs commands
        # beside it) commits before the inputs taken after it.
        while await self._append_held_entries(held) and (waiting := held.inputs()):
            item = waiting[0]
            self._mutation_gate()
            key = request_key(item.key)
            assert key is not None
            # A committed input replays (its caller may have ended before it
            # was forgotten), whatever the conversation does now; only the
            # commit that starts a run retains (``started``).
            if await self._lookup("input", key) is None and await self._busy_now():
                break
            # Its ``input`` hooks and references meet it once.
            ready = held.prepared(item)
            if ready is None:
                held.taken_input(item)
                continue
            # An entry appended meanwhile commits first; the input taken
            # stays taken (what its hooks queued does not overtake it).
            if held.entries() and not await self._append_held_entries(held):
                break
            try:
                admission = await self._submit(
                    InputDraft(
                        "input",
                        key,
                        ready.message,
                        item.entry,
                        when_busy="reject",
                        provider_text=ready.provider_text,
                        started=partial(held.retain, item),
                    )
                )
            except DurableProductError as error:
                if error.code == "busy":
                    break
                held.taken_input(item)
                raise
            held.taken_input(item)
            admitted.append(admission)
        return tuple(admitted)

    async def _append_held_entries(self, held: HeldInputs) -> bool:
        """Commit the ``ctx.append_entry`` records the route holds (DE44zi),
        one display-only entry each, in the order appended, before the
        inputs (the ordinary session appends one when the command runs,
        before the runs of what it queued); ``False`` while a run is
        admitted or executes (they wait, and so do the inputs). Each is
        forgotten before its commit, so none is stored twice; one held while
        these commit commits after them. On a migrated store before its
        first admission (the imported history is placed by that admission)
        it is dropped by name."""
        while waiting := held.entries():
            if await self._busy_now():
                return False
            entry = waiting[0]
            self._mutation_gate()
            held.taken_entry(entry)
            if _unseeded(await self._read(self._header)):
                held.notify(
                    "extension command: 1 custom entry dropped (a migrated "
                    "session places its imported history with its first "
                    "prompt)"
                )
                continue
            try:
                await asyncio.shield(self._spawn(partial(self._append, entry)))
            except BaseException:
                held.notify(
                    "extension command: 1 custom entry dropped (its commit failed)"
                )
                raise
        return True

    async def _append(self, entry: CustomEntryRecord) -> int:
        """Append ``entry`` as a display-only ``pipy.custom-entry`` to the
        bound conversation in a commit of its own (Pi ``appendEntry``)."""
        self._mutation_gate()
        draft = custom_entry_draft(entry)

        async def change(tx: AsyncTx) -> int:
            record: EntryRecord = await tx.append_entry(self._bound(), draft)
            return record.id

        try:
            appended: int = await self._session.acommit(change)
        except Exception as error:  # noqa: BLE001 - public refusal codes only
            raise self._product_error(error) from None
        return appended

    async def _busy_now(self) -> bool:
        """Whether a run is admitted or executes: an input the extensions
        queued waits for the idle conversation (DE44zi)."""
        storage = self._session._owner.storage
        return self._executing() or await self._read(
            lambda: latest_active(storage, self._header())
        )

    async def queued(self) -> tuple[tuple[int, str, str], ...]:
        """The bound conversation's queued busy input (DE44s), in queue
        order: ``(submission ID, "steer" or "followUp", text)`` for each
        ``pi.inbox`` input item (Pi ``getSteeringMessages`` and
        ``getFollowUpMessages``). A queued write is not input and is left
        out; an image's text is its text block."""
        self._check("durable_queued")
        cid = await self._read(self._bound)
        found = await self._session.asnapshot(INBOX, conversation_id=cid)
        items = [] if found is None else cast(Tree, found.value.thaw())["items"]
        return tuple(
            (item["id"], item["mode"], _input_text(item["content"]))
            for item in items
            if item["mode"] in ("steer", "followUp")
        )

    async def withdraw(self, submission_id: int) -> str:
        """Pi ``Submission.abort`` for the bound conversation (DE44s): a
        queued input settles ``unanswered`` (``aborted``) and leaves the
        inbox in one commit, ``aborted``; a placed one answers
        ``already_placed``, a settled one ``settled``, another
        conversation's or an unknown one ``not_found``. The run goes on."""
        from .native.durable.conversation_children import withdraw

        self._check("durable_withdraw")
        self._mutation_gate()
        sid = product_task_id(submission_id)

        async def change(tx: AsyncTx) -> str:
            return await withdraw(tx, sid, self._bound())

        async def commit() -> str:
            try:
                return await self._session.acommit(change)
            except Exception as error:  # noqa: BLE001 - public refusal codes only
                raise self._product_error(error) from None

        return await asyncio.shield(self._spawn(commit))

    async def streamed(self) -> tuple[tuple[str, str], ...]:
        """The latest run's streamed partial as the Session holds it now
        (DE26, DE44s): its ``("text" | "thinking", text)`` runs, held in
        memory before they are stored, ``()`` once the attempt's outcome
        cleared them. Never committed history: the attempt's outcome or the
        recovery of a stored partial commits the answer."""
        self._check("durable_streamed")
        latest = (await self._read(self._header)).get("latest_generation")
        if latest is None:
            return ()
        found = await self._session.asnapshot(PARTIAL_DOC, task_id=latest)
        if found is None:
            return ()
        return tuple(partial_blocks(cast(Tree, found.value.thaw())["blocks"]))

    async def inject(self, *args: object, **kwargs: object) -> None:
        raise UnsupportedDurableCapability

    async def abort(self, **unsupported: object) -> None:
        """Abort the conversation's live work (Pi ``Conversation.abort``).

        One commit marks every live foreground task of the conversation (the
        run's generation, its tool calls, a live compaction) and withdraws
        its queued inputs; the generation's abort handler then ends the run
        ``aborted``. This call executes nothing itself: a ``resume()`` or a
        compaction drive that executes runs the cleanup, and this call waits
        for it (its pause joins the work physically). Otherwise the next
        ``resume()`` runs the cleanup (abort handlers only; the selected
        ``resume(selection)`` for an authorized retry). With nothing live it
        only withdraws the queued inputs. An input admitted after the mark
        stays queued for the next run. Refusals before any write:
        ``profile_required`` (live work and no profile), the resume
        preflight's ``foreign_live_task`` and ``incompatible`` (also for a
        changed tool catalog, whose recovery cannot clean up a marked run,
        invalid retry evidence or a changed task version), unless a
        ``resume()`` or compaction drive past its own preflight executes;
        ``closed``;
        ``incompatible`` for options.
        """
        _options(unsupported)
        await self._abort_reached()

    async def _abort_reached(self) -> tuple[int, ...]:
        """``abort()`` returning the marked task IDs (private for the RPC
        ``abort``)."""
        self._check("durable_abort")
        self._mutation_gate()
        return await asyncio.shield(self._spawn(self._abort))

    async def _abort(self) -> tuple[int, ...]:
        cid = self._conversation_id
        definitions = {identity(d.name): d for d in self._definitions()}

        async def mark(tx: AsyncTx) -> tuple[int, ...]:
            return await mark_scope(
                tx, cid, False, definitions, check=self._abort_check
            )

        try:
            reached: tuple[int, ...] = await self._session.acommit(mark)
        except UnsupportedTaskExecution:
            # A task whose definition version differs (as a resume refuses).
            raise DurableProductError("incompatible") from None
        except Exception as error:  # noqa: BLE001 - payload-free refusals
            raise self._product_error(error) from None
        # A resume or a compaction drive executing now retires the marked
        # work; a compaction call parked until the next resume drives none.
        while reached and self._executing():
            current = None if self._current is None else self._current.task
            work = [
                w
                for w in (current, *self._pending_compactions())
                if w is not None and not w.done()
            ]
            if not work:
                break
            await asyncio.wait(work, return_when=asyncio.FIRST_COMPLETED)
        return reached

    async def _abort_pending(self, reached: tuple[int, ...]) -> bool:
        """Whether marked work is still live (private for the RPC ``abort``)."""
        storage = self._session._owner.storage

        def live() -> bool:
            return any(
                (found := storage.task(TaskId(id))) is not None
                and cast(Tree, found.to_tree())["state"]["status"] != "terminal"
                for id in reached
            )

        return await self._read(live)

    def _abort_check(self, reached: tuple[int, ...]) -> None:
        """On the line, before the mark's first write: refuse what no
        ``resume()`` could clean up afterwards (its preflight's checks)."""
        if not reached:
            return
        if self._checked_drives:
            # A resume or compaction drive past its preflight executes: its
            # scheduler retires the marked work, nested calls included.
            return
        if self._profile is None:
            raise DurableProductError("profile_required")
        storage = self._session._owner.storage
        value = self._header()
        try:
            # The retry evidence a resume validates; a valid retry's run
            # needs its explicit selection, which the next resume gives.
            select_run(storage, value, None)
        except DurableProductError as error:
            if error.code != "selection_required":
                raise
        catalog = RecoveryCatalog.capture(value, _tool_tree(self._tool), self._rebinds)
        for id in reached:
            found = storage.task(TaskId(id))
            row = None if found is None else cast(Tree, found.to_tree())
            if (
                row is not None
                and row["kind"] == GENERATION_NAME
                and "owner" not in row
            ):
                catalog = self._preflight(row, value)
        if not catalog.unchanged:
            # A changed catalog's recovery refuses a marked root.
            raise DurableProductError("incompatible")

    async def abort_retry(self, *args: object, **kwargs: object) -> None:
        """Refused ``incompatible`` (DE43c4): no durable cancellation of one
        retry attempt exists yet (DE17 backoff, DE19c operator retries)."""
        raise UnsupportedDurableCapability

    async def configure(
        self,
        *,
        profile: DurableProviderProfile | None = None,
        thinking: str | None = None,
        steering_mode: str | None = None,
        follow_up_mode: str | None = None,
        auto_compaction: bool | None = None,
        auto_retry: bool | None = None,
        system_prompt: str | None = None,
        tool_budget: int | None = None,
        before_run: Callable[[str, bool], str | None] | None = None,
        next_turn: NextTurnSource | None = None,
        catalog: Callable[[], Any] | None = None,
        **unsupported: object,
    ) -> None:
        """Store configuration in one commit (DE43c5; Pi
        ``Conversation.configure``).

        ``catalog`` is not stored either: on the ordinary binding (DE44zh)
        what the session asks at each idle run boundary for the catalog its
        route bound again within the lifetime (``CatalogChange``, ``None``:
        unchanged); that boundary takes it as an open with it would.

        ``before_run`` is not stored: the ordinary route's
        ``before_agent_start`` hooks (DE44zc), given the template's system
        prompt and whether the model takes mid-conversation system messages
        before each idle input's admission and returning the run's own
        prompt (``None``: unchanged), which the admission keeps.
        ``next_turn`` is not stored either: the ordinary route's custom
        messages waiting for the next run (DE44zf), which the admission of
        an idle input that starts a run places after its entry.

        ``system_prompt`` and ``tool_budget`` are an ordinary start's (DE44m,
        Pi's ``instructions`` and ``maxTurns``), committed with the other
        fields: runs seeded later use the prompt (a seeded run keeps its
        own), the budget holds from the next call decision, also while a run
        executes; a prompt change refuses ``busy`` while the open scheduler
        runs work (``native/durable/start_configuration.py``).

        Queue modes apply at the next inbox boundary, the thinking level at
        the next prepare, auto-compaction at the next prepare's threshold and
        auto-retry at the next failed attempt, also while a run executes.
        ``profile`` changes the model: only while every task is terminal and
        nothing executes (``busy`` otherwise), by rebinding the header's
        selection. ``None`` keeps a field. Refusals before any write:
        ``incompatible`` for other options, ``invalid_request`` for a bad
        value, ``busy``, ``closed``, ``imported_history`` for a model or a
        setting on a migrated store whose imported history cannot be seeded
        (the route's callbacks and start still bind).
        """
        _options(unsupported)
        self._check("durable_configure")
        if profile is not None and (
            type(profile) is not DurableProviderProfile or profile._unbound
        ):
            raise DurableProductError("invalid_request")
        if self._bind_route(before_run, next_turn, catalog):
            if (
                profile,
                thinking,
                steering_mode,
                follow_up_mode,
                auto_compaction,
                auto_retry,
                system_prompt,
                tool_budget,
            ) == (None,) * 8:
                return
        from .native.durable.start_configuration import check_start

        check_start(system_prompt, tool_budget)
        fields = settings_change(
            {
                "thinking": thinking,
                "steering_mode": steering_mode,
                "follow_up_mode": follow_up_mode,
                "auto_compaction": auto_compaction,
                "auto_retry": auto_retry,
            }
        )
        self._configurable(profile, fields)
        selection = None if profile is None else profile._selection

        # One commit decides against one committed revision: the settings
        # when no model or the bound one is named, ``busy`` for another model
        # while anything is live, else the rebind. A holder of the control
        # whose work is all terminal (a finishing resume) is waited for; the
        # rebind's own commit decides again.
        # One shielded operation: a cancelled caller withdraws neither the
        # decision nor the rebind it hands to.
        # The start (DE44m) commits with the settings or with the rebind, so
        # a refusal leaves the whole configuration untouched. A prompt
        # change, like a model change, commits under the control: a run
        # starting meanwhile captures its catalog before or after it,
        # never between the commit and the scheduler's rebinding.
        start = (system_prompt, tool_budget)
        if self._imported_refusal is not None:
            # An imported history that cannot be seeded refuses input and
            # execution, so no run would take the start; it stores none and
            # the store stays reversible (an unseeded store's first write
            # must be its seed).
            start = (None, None)

        async def apply() -> None:
            outcome = await self._store_settings(fields, selection, start)
            if outcome == "busy":
                raise DurableProductError("busy")
            if outcome == "rebind":
                assert profile is not None
                await self._owned(lambda: self._rebind_model(profile, fields, start))
            elif outcome == "restart":
                await self._owned(lambda: self._restart(profile, fields, start))

        await asyncio.shield(self._spawn(apply))

    def _bind_route(
        self,
        before_run: Callable[[str, bool], str | None] | None,
        next_turn: NextTurnSource | None,
        catalog: Callable[[], Any] | None = None,
    ) -> bool:
        """Bind what an ordinary route gives and nothing stores; whether
        it gave any."""
        if before_run is not None:
            self._before_run = before_run
        if next_turn is not None:
            self._next_turn = next_turn
            bind = getattr(next_turn, "bind", None)
            if bind is not None:
                # The ordinary ``in_agent_turn`` of a message taken now.
                bind(self._resume_executing)
        if catalog is not None:
            if not callable(catalog):
                raise DurableProductError("invalid_request")
            # Only the ordinary routes give one: the ordinary binding,
            # which rebinds at run boundaries (DE44p), also on Memory.
            self._catalog_source, self._rebinds = catalog, True
            watch = getattr(catalog, "watch", None)
            if watch is not None:
                # A changing ``/mcp`` form refuses while this session is
                # busy (DE44zh review round 2).
                watch(self._catalog_busy)
        return before_run is not None or next_turn is not None or catalog is not None

    def _catalog_pending(self) -> bool:
        """Whether the route holds a catalog this session has not taken."""
        pending = getattr(self._catalog_source, "pending", None)
        return bool(pending is not None and pending())

    def _catalog_busy(self) -> bool:
        """Whether a run or compaction executes, is queued in the scheduler,
        or waits for this session's control (any thread): a catalog the
        route binds again now would reach no run of it, and a run its
        settlement seeds keeps the old one."""
        return (
            self._executing()
            or bool(self._pending_compactions())
            or self._scheduler_runs()
        )

    async def _catalog_settled(self) -> bool:
        """Whether no run or compaction is live or queued in the store (the
        RPC route's check before a changing ``/mcp`` form, review round 2:
        a run's settlement may still finish after its end is written). A
        failed run's kept inputs count: a compaction's summary that drains
        them takes no catalog (review round 3)."""
        if self._pending_compactions():
            return False
        return not await self._read(self._live_tasks) and not await self.queued()

    async def _take_catalog(self) -> None:
        """At an idle run boundary, under the control with the scheduler
        paused (DE44zh): the catalog the ordinary route bound again within
        its lifetime becomes this session's, as an open with it would make
        it: the tools and agent (the history agent for a history with
        ``pi.system`` entries), the start's prompt stored now, the header's
        catalog rebound by the admission's boundary (DE44p). Not while a
        task is live: a run keeps the catalog it was bound with."""
        source = self._catalog_source
        if source is None or self._scheduler_runs():
            return
        if await self._read(self._live_tasks):
            return
        change = await asyncio.to_thread(source)
        if change is None:
            return
        from .native.durable.start_configuration import store_start

        tool = _tool_definition(change.tools, self._workspace, change.agent)
        storage = self._session._owner.storage

        def chosen() -> AgentSource | None:
            if change.agent is None and change.history_agent is not None:
                if _system_rows(storage, self._header()):
                    return cast("AgentSource", change.history_agent)
            return cast("AgentSource | None", change.agent)

        agent = await self._read(chosen)
        scheduler = self._scheduler
        if scheduler is not None and agent is not self._agent:
            from .native.durable.definition_publication import replace_agent

            await owned_call(lambda: replace_agent(scheduler, agent))
        self._tool_driver, self._tool = tool, _captured_tool_definition(tool)
        self._agent, self._agents = agent, (change.agent, change.history_agent)

        async def prompt(tx: AsyncTx) -> bool:
            value, start = self._header(), (change.system_prompt, None)
            if _unseeded(value):
                # Stored with the import's seeding admission (DE44m).
                self._pend(storage, value, start)
                return False
            return await store_start(tx, storage, value, *start)

        # Annotated: an unannotated ``acommit`` of a coroutine infers Never.
        stored: bool = await self._session.acommit(prompt)
        del stored
        # The open scheduler's built-ins follow at the run's refresh.
        self._catalog_stale = True

    def _scheduler_runs(self) -> bool:
        """Whether the open scheduler runs or drains anything (on the line)."""
        from .native.durable.run_slots import busy, lanes

        scheduler = self._scheduler
        if scheduler is None:
            return False
        with scheduler._guard:
            return busy(scheduler) or bool(lanes(scheduler))

    def _live_tasks(self) -> bool:
        return any(
            row["state"]["status"] != "terminal"
            for row in tasks(self._session._owner.storage)
        )

    @staticmethod
    async def _write_settings(tx: AsyncTx, fields: Tree) -> None:
        from .native.durable.product_settings import SETTINGS

        (await tx.doc(SETTINGS)).update(fields)

    def _adopt_settings(self, value: Tree) -> None:
        # The commit listener, on the line: the stored document as committed.
        self._configured = value

    def _adopt_binding(self, value: Tree) -> None:
        # The commit listener, on the line: a committed model change makes
        # its profile the product's before any later read.
        pending = self._rebinding
        if pending is not None and value.get("selection") == list(pending._selection):
            self._profile, self._rebinding = pending, None

    async def _store_settings(
        self,
        fields: Tree,
        selection: tuple[str, ...] | None,
        start: tuple[str | None, int | None] = (None, None),
    ) -> str:
        """One commit: ``"stored"`` (``fields`` and the ``start``'s budget
        written) when ``selection`` is none or the header's and the prompt
        is unchanged; for another model nothing is written and it is
        ``"busy"`` while any task is live, else ``"rebind"``. A prompt
        change (DE44m) writes nothing here: ``"busy"`` while the open
        scheduler runs work (its catalog identity holds the header), else
        ``"restart"`` for :meth:`_restart` under the control."""
        from .native.durable.start_configuration import prompt_changes, store_start

        async def write(tx: AsyncTx) -> str:
            nonlocal start
            value = self._header()
            if selection is not None and value["selection"] != list(selection):
                return "busy" if self._live_tasks() else "rebind"
            storage = self._session._owner.storage
            if _unseeded(value):
                start = self._pend(storage, value, start)
            if prompt_changes(value, start[0]):
                return "busy" if self._scheduler_runs() else "restart"
            if fields:
                await self._write_settings(tx, fields)
            changed = await store_start(tx, self._session._owner.storage, value, *start)
            assert not changed
            return "stored"

        try:
            outcome: str = await self._session.acommit(write)
        except Exception as error:  # noqa: BLE001 - payload-free refusals
            raise self._product_error(error) from None
        return outcome

    @staticmethod
    def _pending_over(
        held: tuple[str | None, int | None] | None,
        start: tuple[str | None, int | None],
    ) -> tuple[str | None, int | None]:
        """``start`` over a start ``held`` for an import's seeding
        admission, field by field."""
        held = held or (None, None)
        return (
            held[0] if start[0] is None else start[0],
            held[1] if start[1] is None else start[1],
        )

    def _pend(
        self, storage: Storage, value: Tree, start: tuple[str | None, int | None]
    ) -> tuple[None, None]:
        """On an imported store not yet seeded (on the line): an imported
        store's first write is its seed (reverse migration exports the
        writes after it), so the start waits for the seeding admission's
        commit. Each field given replaces the pending one; a start equal
        to the committed one leaves nothing pending. Nothing to write now."""
        from .native.durable.start_configuration import start_writes

        merged = self._pending_over(self._seeding_start, start)
        self._seeding_start = merged if start_writes(storage, value, *merged) else None
        return (None, None)

    async def _refresh_catalog(self) -> None:
        """Under the control, the scheduler paused: a header the seeding
        admission changed under an open scheduler becomes its catalog
        before it runs anything (DE44m)."""
        if self._catalog_stale:
            await self._follow_catalog()
            self._catalog_stale = False

    async def _store_seeding_start(
        self,
        tx: AsyncTx,
        storage: Storage,
        value: Tree,
        template: AgentProviderRequestSnapshot,
    ) -> AgentProviderRequestSnapshot:
        """In the seeding admission's commit: the ordinary start configured
        before it (DE44m); the template the admitted run is seeded from."""
        from .native.durable.start_configuration import store_start, with_prompt

        # The seed changes the header, so a scheduler opened before (a
        # refused retry opens one) takes it at its next run.
        self._catalog_stale = True
        start = self._seeding_start
        if start is None:
            return template
        await store_start(tx, storage, value, *start)
        seeded: AgentProviderRequestSnapshot = with_prompt(template, start[0])
        return seeded

    async def _restart(
        self,
        profile: DurableProviderProfile | None,
        fields: Tree,
        start: tuple[str | None, int | None],
    ) -> None:
        """Under the control (DE44m): one commit stores ``fields`` and the
        ``start`` whose prompt changes the header, ``busy`` with nothing
        written while the open scheduler runs work; then the open
        scheduler follows the new recovery catalog. No run captures a
        catalog meanwhile: each starts under the control. A ``profile``
        decided against a header a model change has since replaced is that
        model change again, decided here (:meth:`_rebind_model`)."""
        from .native.durable.start_configuration import store_start

        if profile is not None:
            selection = await self._read(lambda: self._header()["selection"])
            if selection != list(profile._selection):
                await self._rebind_model(profile, fields, start)
                return

        async def write(tx: AsyncTx) -> bool:
            if self._scheduler_runs():
                raise DurableProductError("busy")
            if fields:
                await self._write_settings(tx, fields)
            storage = self._session._owner.storage
            return await store_start(tx, storage, self._header(), *start)

        try:
            changed: bool = await self._session.acommit(write)
        except Exception as error:  # noqa: BLE001 - payload-free refusals
            raise self._product_error(error) from None
        if changed:
            await self._follow_catalog()

    async def _rebind_model(
        self,
        profile: DurableProviderProfile,
        fields: Tree,
        start: tuple[str | None, int | None] = (None, None),
    ) -> None:
        """Under the control: one commit rebinds the header's selection (the
        previous one kept in ``bindings`` for the runs it seeded) and stores
        ``fields`` and the ``start`` (DE44m); then the built-in definitions
        follow the new profile. A selection already bound (an earlier queued
        change) only stores ``fields`` and the start, like the same profile
        again."""
        from .native.durable.start_configuration import store_budget, with_prompt

        storage = self._session._owner.storage

        def template(value: Tree, prompt: str | None) -> AgentProviderRequestSnapshot:
            current = decode_canonical(value["template"])
            assert type(current) is AgentProviderRequestSnapshot
            current = with_prompt(current, prompt)
            request = replace(
                current.request,
                provider_name=profile._selection[0],
                model_id=profile._selection[1],
            )
            try:
                return _template(
                    profile,
                    self._workspace,
                    self._tool,
                    replace(current, request=request),
                )
            except DurableProductError:
                raise DurableProductError("incompatible") from None

        async def rebind(tx: AsyncTx) -> str:
            value = self._header()
            if value["selection"] == list(profile._selection):
                return await self._store_bound(tx, value, fields, start)
            if self._live_tasks():
                raise DurableProductError("busy")
            return await self._taking_pending(
                value, start, lambda taken: rebound(tx, value, taken)
            )

        async def rebound(
            tx: AsyncTx, value: Tree, start: tuple[str | None, int | None]
        ) -> str:
            rows = tasks(storage)
            newest = max((row["id"] for row in rows), default=0)
            kept = list(value.get("bindings", ()))
            binding = await tx.doc(HEADER)
            if newest > (kept[-1]["through"] if kept else 0):
                kept.append(
                    {
                        "through": newest,
                        "selection": value["selection"],
                        "template": value["template"],
                    }
                )
                binding["bindings"] = kept
            binding["selection"] = list(profile._selection)
            binding["template"] = encode_canonical(template(value, start[0]))
            if fields:
                await self._write_settings(tx, fields)
            await store_budget(tx, storage, start[1])
            self._rebinding = profile
            return "rebound"

        try:
            outcome = await self._paused_commit(rebind)
        finally:
            self._rebinding = None
        await self._after_rebind(outcome, profile)

    async def _taking_pending(
        self,
        value: Tree,
        start: tuple[str | None, int | None],
        write: Callable[[tuple[str | None, int | None]], Awaitable[str]],
    ) -> str:
        """In a model change's commit, on the line: on an import not yet
        seeded the change writes at once (limit 4), with the pending start
        under ``start``. The pending start is taken in this commit, so no
        later start sees it; a refusal leaves it pending."""
        if not _unseeded(value):
            return await write(start)
        held = self._seeding_start
        self._seeding_start = None
        try:
            return await write(self._pending_over(held, start))
        except BaseException:
            self._seeding_start = held
            raise

    async def _store_bound(
        self,
        tx: AsyncTx,
        value: Tree,
        fields: Tree,
        start: tuple[str | None, int | None],
    ) -> str:
        """A model change finding its selection already bound: ``fields``
        and the start, as for the same profile (``"restarted"`` when the
        prompt changed the header)."""
        from .native.durable.start_configuration import prompt_changes, store_start

        storage = self._session._owner.storage
        if _unseeded(value):
            start = self._pend(storage, value, start)
        if prompt_changes(value, start[0]) and self._scheduler_runs():
            raise DurableProductError("busy")
        if fields:
            await self._write_settings(tx, fields)
        changed = await store_start(tx, storage, value, *start)
        return "restarted" if changed else "stored"

    async def _after_rebind(
        self, outcome: str, profile: DurableProviderProfile
    ) -> None:
        if outcome == "rebound":
            await self._follow_profile(profile)
        elif outcome == "restarted":
            await self._follow_catalog()

    async def _follow_profile(self, profile: DurableProviderProfile) -> None:
        """After a committed model change: the compaction and the open
        scheduler's built-in definitions follow ``profile``."""
        value = await self._read(self._header)
        # The header listener took the profile when the binding published.
        assert self._profile is profile
        self._compaction = profile._compaction_definition(self._settings)
        await self._follow_catalog(value)

    async def _follow_catalog(self, value: Tree | None = None) -> None:
        """After a committed header change (a model or an ordinary start's
        prompt, DE44m): the open scheduler's built-in definitions take the
        recovery catalog of the committed header."""
        scheduler = self._scheduler
        profile = self._profile
        if scheduler is None or profile is None:
            return
        from .native.durable.definition_publication import rebind_builtins

        if value is None:
            value = await self._read(self._header)
        catalog = RecoveryCatalog.capture(value, _tool_tree(self._tool), self._rebinds)
        builtins = self._builtins(
            profile, catalog, self._policy_in_use or self._after_failed_run
        )
        await owned_call(lambda: rebind_builtins(scheduler, builtins))
        self._catalog = catalog

    async def configuration(self) -> DurableConfiguration:
        """The effective configuration: the header's selection, the stored
        settings over the host's (DE43c5)."""
        self._check("durable_configuration")
        from .native.durable.agent_settings import current_settings
        from .native.durable.compaction import compaction_policy

        # One committed revision: the header's selection and the stored
        # settings read together; the defaults are that selection's profile.
        value, stored, profile = await self._read(
            lambda: (
                self._header(),
                stored_settings(self._session._owner.storage),
                self._profile,
            )
        )
        provider, model = value["selection"][0], value["selection"][1]
        driver = None if profile is None else profile._driver
        thinking = stored.get(
            "thinkingLevel", None if driver is None else driver.thinking
        )
        compaction = compaction_policy(
            current_settings(overlay(self._host_settings, lambda: stored))(),
            provider,
            model,
        )
        return DurableConfiguration(
            provider=provider,
            model=model,
            thinking=thinking or "off",
            steering_mode=stored.get("steeringMode", self._queue_modes[0]),
            follow_up_mode=stored.get("followUpMode", self._queue_modes[1]),
            auto_compaction=bool(compaction.enabled),
            auto_retry=stored.get(
                "autoRetry", True if driver is None else driver.retry_policy.enabled
            ),
        )


def _input_text(content: object) -> str:
    """A queued item's ``UserInput`` as text: the string, or its text
    blocks (an image prompt's images are not text)."""
    if type(content) is str:
        return content
    assert type(content) is list
    return "".join(b["text"] for b in content if b.get("type") == "text")


def _options(unsupported: dict[str, object]) -> None:
    if unsupported:
        raise UnsupportedDurableCapability


def _holds(reason: str | None) -> bool:
    """Whether an inspection reason holds the run. A task marked for abort
    is settling: its abort is under way (coordinator decision 2026-12-03),
    so a resume that checks between the mark and the abort keeps waiting."""
    return reason is not None and reason != "abort_requested"


def _session_id_option(session_id: object) -> None:
    """DE44a: a born-durable store's outer identity, a safe native ID or none."""
    if session_id is not None and (
        type(session_id) is not str or not _SESSION_ID.fullmatch(session_id)
    ):
        raise DurableProductError("invalid_request")


def _agent_option(agent: object) -> None:
    """DE25c: an exact agent source or none, refused before any store."""
    if agent is not None and type(agent) is not AgentSource:
        raise UnsupportedDurableCapability


def _report_option(on_report: object) -> None:
    """DE39f: the host's report sink must be callable."""
    if not callable(on_report):
        raise UnsupportedDurableCapability


async def _acquire(
    opener: Callable[[], Storage],
    setup: Callable[[Session], T],
    on_report: OnReport | None = None,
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
            "tools": _tool_tree(definition),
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
    path, workspace = _paths(path, workspace)
    tool = _tool_definition(tools, workspace, agent)
    definition = _captured_tool_definition(tool)
    template = _template(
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
    _agent_option(agent)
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


async def create_durable_product_session(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    request_template: AgentProviderRequestSnapshot | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    restart_limit: object = 5,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    **unsupported: object,
) -> DurableProductSession:
    _options(unsupported)
    return await _create_session(
        path,
        workspace=workspace,
        profile=profile,
        request_template=request_template,
        tools=tools,
        restart_limit=restart_limit,
        agent=agent,
        settings=settings,
        on_report=None,
    )


async def create_reporting_product_session(
    on_report: OnReport, path: Path, **options: Any
) -> DurableProductSession:
    """``create_durable_product_session`` whose Session reports to
    ``on_report``: the headless and TUI hosts' report line (DE39f). Not an
    SDK option, nor re-exported by ``pipy_harness.sdk`` (DE43 decides the
    SDKs' and RPC's)."""
    _report_option(on_report)
    return await _create_session(path, on_report=on_report, **options)


async def _create_session(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    request_template: AgentProviderRequestSnapshot | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    restart_limit: object = 5,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    on_report: OnReport | None,
) -> DurableProductSession:
    _agent_option(agent)
    product_settings(settings)
    path, workspace, tool, definition, template = _binding_inputs(
        path, workspace, profile, request_template, tools, agent
    )
    # A missing store a route still selects is recovered, not recreated.
    _refuse_routed_path(path)

    def setup(session: Session) -> int:
        return session.commit(
            lambda tx: _create_binding(
                tx, path, workspace, profile, definition, template
            )
        )

    session, conversation_id = await _acquire(
        lambda: open_sqlite_storage(str(path), mode="create", durability="full"),
        setup,
        on_report,
    )
    return DurableProductSession(
        session,
        path,
        workspace,
        profile,
        tool,
        None,
        restart_limit,
        conversation_id=conversation_id,
        agent=agent,
        settings=settings,
    )


# DE44c: the header of an ephemeral product binds this path, which can never
# name a file (``/dev/null`` is no directory); nothing opens it.
MEMORY_PATH = Path("/dev/null/pipy-memory-session")


async def create_memory_product_session(
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    tools: Mapping[str, ToolRegistration] | None = None,
    system_prompt: str = "",
    restart_limit: object = 5,
    on_report: OnReport | None = None,
    tool_stops: bool = False,
    agent: AgentSource | None = None,
) -> DurableProductSession:
    """An ephemeral product session on Memory (DE44c).

    The same product as ``create_durable_product_session`` over
    ``MemoryStorage``: no store file, no lease, no route and no activity
    marker; its state lives as long as this process. The header binds
    :data:`MEMORY_PATH`. ``system_prompt`` seeds the request template, as
    the ordinary session composes it. ``on_report`` is the host's report
    sink (DE39f; the ordinary RPC route passes its report line, DE44e).
    ``tool_stops`` stores the ordinary loop's tool stops (DE44i, the
    ordinary binding's). ``agent`` adds the ordinary route's extension and
    MCP tools (DE44l), as ``create_durable_product_session``'s does.
    """
    from .native.durable.memory import MemoryStorage
    from .native.durable.tool_stops import write_ordinary

    if type(system_prompt) is not str or type(tool_stops) is not bool:
        raise DurableProductError("invalid_request")
    _agent_option(agent)
    if on_report is not None:
        _report_option(on_report)
    path, workspace, tool, definition, template = _binding_inputs(
        MEMORY_PATH, workspace, profile, None, tools, agent, system_prompt
    )

    def create(tx: SyncTx) -> int:
        created = _create_binding(tx, path, workspace, profile, definition, template)
        if tool_stops:
            write_ordinary(tx)
        return created

    def setup(session: Session) -> int:
        return session.commit(create)

    session, conversation_id = await _acquire(MemoryStorage, setup, on_report)
    return DurableProductSession(
        session,
        path,
        workspace,
        profile,
        tool,
        None,
        restart_limit,
        conversation_id=conversation_id,
        agent=agent,
    )


# Whether an open may change the model of a store bound to another one than its
# profile's: never, only the API of the same model, or to any model.
ModelSwitch = Literal["no", "api", "model"]


async def open_durable_product_session(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    selection: DurableRunSelection | None = None,
    restart_limit: object = 5,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    expected_binding: Binding | None = None,
    _require_bound_tools: bool = False,
    _require_projection: bool = False,
    _switch_model: ModelSwitch = "no",
    _history_agent: AgentSource | None = None,
    **unsupported: object,
) -> DurableProductSession:
    _options(unsupported)
    return await _open_session(
        path,
        workspace=workspace,
        profile=profile,
        tools=tools,
        selection=selection,
        restart_limit=restart_limit,
        agent=agent,
        settings=settings,
        expected_binding=expected_binding,
        on_report=None,
        require_bound_tools=_require_bound_tools,
        require_projection=_require_projection,
        switch_model=_switch_model,
        history_agent=_history_agent,
    )


async def open_reporting_product_session(
    on_report: OnReport, path: Path, **options: Any
) -> DurableProductSession:
    """``open_durable_product_session`` whose Session reports to
    ``on_report`` (host-only, as ``create_reporting_product_session``)."""
    _report_option(on_report)
    return await _open_session(path, on_report=on_report, **options)


async def _open_session(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    selection: DurableRunSelection | None = None,
    restart_limit: object = 5,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    expected_binding: Binding | None = None,
    on_report: OnReport | None,
    require_bound_tools: bool = False,
    require_projection: bool = False,
    switch_model: ModelSwitch = "no",
    history_agent: AgentSource | None = None,
) -> DurableProductSession:
    """``switch_model``: a store of another model than ``profile``'s changes
    to it (``configure(profile=...)``) before the session is returned
    (``model``), or only when its API alone differs (``api``); an unfinished
    run, which needs the old one, refuses the open.

    ``history_agent`` (the ordinary binding's, DE44p) is the agent a
    store whose history carries ``pi.system`` entries continues with when
    ``agent`` is none: without one a run could not plan the transcript's
    sections and tools to its catalog."""
    _agent_option(agent)
    _agent_option(history_agent)
    product_settings(settings)
    binding_option(expected_binding)
    if (
        profile is not None
        and (type(profile) is not DurableProviderProfile or profile._unbound)
        or selection is not None
        and type(selection) is not DurableRunSelection
    ):
        raise UnsupportedDurableCapability
    path, workspace = _paths(path, workspace)
    tool = _tool_definition(tools, workspace, agent)
    seeding: list[Tree | str] = []
    configured: Tree = {}
    switching: list[bool] = []
    chosen = [agent]

    def setup(session: Session) -> int:
        def validate(tx: SyncTx) -> int:
            value = header(session._owner.storage, path, workspace)
            require_binding(value, path, expected_binding)
            # DE44p: another catalog at a run boundary.
            chosen[0] = _open_catalog(
                tx,
                session._owner.storage,
                value,
                tool,
                require_bound_tools,
                (agent, history_agent),
            )
            seeding.extend(
                _seeding(
                    session._owner.storage, value, path, agent=chosen[0] is not None
                )
            )
            # DE43c5: the stored settings, read at open.
            configured.update(stored_settings(session._owner.storage))
            if selection is not None:
                select_run(session._owner.storage, value, selection, legacy=True)
            switching.append(_other_model(profile, value, switch_model))
            if "initial_request_id" in value:
                adopt_initial(tx, session._owner.storage, value)
            else:
                settle_stranded_run(tx, session._owner.storage, value)
            _no_unfinished_run(session._owner.storage, value, switching[-1])
            return cast(int, value["conversation"])

        def relink(tx: SyncTx) -> None:
            # Retries from before DE19c get their run link once (idempotent).
            value = header(session._owner.storage, path, workspace)
            link_legacy_retries(tx, session._owner.storage, value)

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
        _projectable(session._owner.storage, opened, require_projection)
        # A guarded operation: close (also after a cancelled open) waits
        # for it, so the lease is held until the marker is written.
        session.commit(lambda _tx: mark_writer(session, path, workspace))
        return opened

    session, conversation_id = await _acquire_existing(path, setup, on_report)
    product = DurableProductSession(
        session,
        path,
        workspace,
        profile,
        tool,
        selection,
        restart_limit,
        conversation_id=conversation_id,
        agent=chosen[0],
        settings=settings,
        configured=configured,
    )
    product._rebinds = require_bound_tools
    product._agents = (agent, history_agent)
    for found in seeding:
        product._adopt_seeding(found)
    if switching[-1]:
        assert profile is not None
        await _switch_model(product, profile, configured.get("thinkingLevel"))
    return product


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


async def _switch_model(
    product: DurableProductSession,
    profile: DurableProviderProfile,
    thinking: str | None,
) -> None:
    """Change a store opened for ``profile`` to its model, as ``set_model``
    does: a stored ``thinking`` level is clamped to it. A refusal closes
    the product."""
    from .native.thinking import clamp_thinking_level

    if thinking is not None:
        thinking = clamp_thinking_level(profile._driver.spec, thinking)
    try:
        await product.configure(profile=profile, thinking=thinking)
    except BaseException:
        await product.close()
        raise


def _system_rows(storage: Storage, value: Tree) -> bool:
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
) -> list[Tree | str]:
    """For an activated store not seeded yet, its proven seed entry or why
    its imported history cannot be seeded (DE41); else nothing. With an
    ``agent`` it adopts the imported declarations (DE44r)."""
    from .native.legacy_seed import SeedRefused, legacy_seed

    if not _imported(storage, value, path) or "legacy_seed" in value:
        return []
    try:
        return [legacy_seed(storage, value, agent=agent)]
    except SeedRefused as refused:
        return [refused.reason]


class HistoryNotProjectable(DurableProductError):
    """The ordinary JSON mode's open (DE44d) found committed history the
    event projection cannot show (a fork's inherited history); raised
    after the open-time repairs and before the activity marker, an
    ``incompatible`` refusal."""

    def __init__(self) -> None:
        super().__init__("incompatible")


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
        current = _tool_tree(_captured_tool_definition(tool))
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
        _rebind_idle(tx.doc(HEADER), storage, value, current)
    agent, history_agent = agents
    if agent is None and history_agent is not None and _system_rows(storage, value):
        return history_agent
    return agent


def _rebind_idle(
    header: Any, storage: Storage, value: Tree, current: Tree, *, seeding: bool = False
) -> bool:
    """Rebind the catalog when no run is live (DE44p); else the rebind
    waits for the next run boundary. A compaction offers no tools, so a
    live one does not hold it back. An imported store not seeded yet is
    rebound only by its ``seeding`` admission, whose commit writes first."""
    from .native.durable.catalog_rebinding import rebind_catalog

    rows = tasks(storage)
    if (_unseeded(value) and not seeding) or any(
        row["state"]["status"] != "terminal" and row["kind"] != "pi.compaction"
        for row in rows
    ):
        return False
    rebind_catalog(header, value, current, max((row["id"] for row in rows), default=0))
    return True


async def _acquire_existing(
    path: Path, setup: Callable[[Session], int], on_report: OnReport | None = None
) -> tuple[Session, int]:
    try:
        return await _acquire(
            lambda: open_sqlite_storage(
                str(path), mode="open", schema_policy="validate_current"
            ),
            setup,
            on_report,
        )
    except DurableProductError:
        if not os.path.lexists(path):
            # A missing store a DE41 route selects needs recovery.
            _refuse_routed_path(path)
        raise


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


def _shell_draft(entry: Tree) -> Tree:
    """A checked shell record draft (DE44zl), else ``invalid_request``."""
    from .native.local_shell_record import (
        BASH_EXECUTION_KIND,
        bash_execution_fields,
        shell_line_record,
    )

    try:
        # The caller's nested values stay theirs: the checked snapshot is
        # the one committed.
        draft: Tree = copy.deepcopy(dict(entry))
        if draft.get("kind") == BASH_EXECUTION_KIND:
            shown = bash_execution_fields(BASH_EXECUTION_KIND, draft.get("data"))
            if set(draft) != {"kind", "data"} or shown is None:
                raise ValueError
        elif shell_line_record(draft) is None:
            raise ValueError
        EntryRecord({**draft, "id": 1, "conversationId": 1})
    except Exception:  # noqa: BLE001 - no record contents in errors
        raise DurableProductError("invalid_request") from None
    return draft


def _unseeded(value: Tree) -> bool:
    """An imported store before its first admission (DE41)."""
    return "legacy_import" in value and "legacy_seed" not in value
