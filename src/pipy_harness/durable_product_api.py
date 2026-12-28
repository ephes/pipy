"""Opt-in async native durable product session; legacy SDK remains separate.

This facade owns one SQLite/Session and at most its existing scheduler host.
Submit admits one literal input. Only explicit resume enables execution.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Protocol, TypeVar, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentTranscriptMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
)
from pipy_harness.native.durable.conversation_inputs import (
    InputDraft,
    admit_product_queue,
    register_product,
)
from pipy_harness.native.durable.generation_agent import AgentSource

from .durable_product_configuration import ProductConfiguration
from .durable_product_host import (
    _HOST_COMMIT,
    DurableHostTransaction,
    _HostScope,
)
from .durable_product_preflight import check_ownership, preflight
from .durable_product_store import (
    ModelSwitch,
    ProductStore,
    agent_option,
    create_store,
    memory_store,
    open_store,
    product_error,
    unseeded,
)
from .native.durable import product_forks
from .native.durable.agent_settings import SettingsSource
from .native.durable.canonical_codec import decode_canonical, encode_canonical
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
from .native.durable.generation import (
    check_seed_anchors,
    message_entry,
)
from .native.durable.generation_partial import PARTIAL_DOC, partial_blocks
from .native.durable.generation_tasks import GENERATION_NAME
from .native.durable.generation_transport import host_thread, owned_call
from .native.durable.inbox import (
    INBOX,
    AbortResult,
    input_entry,
    queue_modes,
)
from .native.durable.input_references import store_reference
from .native.durable.inspection import ainspect_live, ainspect_task
from .native.durable.inspection_read import (
    peek_document,
    tasks,
)
from .native.durable.inspection_values import (
    InspectionError,
    InspectionPage,
    InspectionSupport,
    TaskInspection,
)
from .native.durable.ordinary_abort import mark_scope
from .native.durable.product_activity import (
    Binding,
)
from .native.durable.product_binding import (
    bound_seed,
    earlier_binding,
    generation_run,
    link_retry,
    owns_round,
    retry_edges,
    run_membership,
    run_seed,
    seed,
    select_run,
)
from .native.durable.product_compaction import (
    DurableCompaction,
    compacting,
    drained_by,
    follow_failures,
    latest_active,
    live_compactions,
    other_live_work,
    product_settings,
    terminal_compaction,
)
from .native.durable.product_operation import RunOperation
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
    refuse_options,
)
from .native.durable.product_wake import ProductWake
from .native.durable.records import (
    ConversationId,
    EntryRecord,
    SubmissionRecord,
    TaskId,
    safe_integer,
)
from .native.durable.recovery_catalog import HEADER, RecoveryCatalog
from .native.durable.reports import OnReport
from .native.durable.resolution import _winner
from .native.durable.resolution_values import ResolutionError, ResolutionResult
from .native.durable.restart_policy import RestartPolicy
from .native.durable.scheduler import TaskScheduler, UnsupportedTaskExecution
from .native.durable.session import SessionClosedError
from .native.durable.session_core import AsyncTx, SyncTx
from .native.durable.storage import Cursor, Storage
from .native.durable.submissions import (
    LIVE,
    admit_in,
    create_generation,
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
from .native.durable.tool_execution import (
    ToolRegistration,
)
from .native.durable.tx import AdmissionPending

T = TypeVar("T")
Tree = dict[str, Any]


def _observe_error(done: asyncio.Task[Any]) -> None:
    if not done.cancelled():
        done.exception()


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


def _input_policy(when_idle: object, when_busy: object, on_abort: object) -> None:
    if (
        when_idle not in (None, "reject")
        or when_busy not in (None, "steer", "followUp", "reject")
        or on_abort not in (None, "withdraw", "keep")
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
        store: ProductStore,
        profile: DurableProviderProfile | None,
        selection: DurableRunSelection | None,
        restart_limit: object = 5,
        *,
        settings: SettingsSource = None,
    ) -> None:
        self._store = store
        self._session, self._path = store.session, store.path
        self._workspace = store.workspace
        self._conversation_id = store.conversation_id
        self._selection = selection
        self._restart_policy = RestartPolicy(restart_limit)
        # What the next run is bound to, and the commits that change it.
        self._config = ProductConfiguration(self, store, profile, settings)
        follow_failures(self._session, lambda: self._conversation_id)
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
        # The ordinary route's ``before_agent_start`` hooks (DE44zc).
        self._before_run: Callable[[str, bool], str | None] | None = None
        # The ordinary route's next-turn custom messages (DE44zf).
        self._next_turn: NextTurnSource | None = None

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

    def _mutation_gate(self) -> None:
        if self._closing:
            raise DurableProductError("closed")
        if self._store.imported_refusal is not None:
            raise DurableProductError(
                "imported_history", reason=self._store.imported_refusal
            )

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
        return self._store.header()

    def _support(self) -> InspectionSupport:
        return InspectionSupport(self._config.definitions())

    async def submit(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        when_idle: str | None = None,
        when_busy: str | None = None,
        on_abort: str | None = None,
        provider_text: str | None = None,
        held_mark: int | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Admit one input in its own commit (Pi ``Conversation.submit``).

        ``when_idle="reject"`` refuses an idle conversation with ``idle``
        before any write. Busy input queues as a follow-up by default.
        ``when_busy`` accepts ``followUp``, ``steer``, or ``reject``.
        ``on_abort="keep"`` leaves the input queued when an abort withdraws
        the others, as a failed run leaves its queue: the next input places
        it. ``withdraw()`` takes it back either way.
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
        refuse_options(unsupported)
        self._check("durable_submit")
        self._mutation_gate()
        _input_policy(when_idle, when_busy, on_abort)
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
                on_abort=on_abort,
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
        refuse_options(unsupported)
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
        refuse_options(unsupported)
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
            if unseeded(value):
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
        if self._store.legacy_seed is None:
            raise DurableProductError("imported_history")
        seeded = await tx.append_entry(value["conversation"], self._store.legacy_seed)
        (await tx.doc(HEADER))["legacy_seed"] = seeded.id
        template = decode_canonical(value["template"])
        assert type(template) is AgentProviderRequestSnapshot
        await self._config.store_seeding_start(tx, storage, value, template)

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
            raise product_error(error) from None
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
            await self._config.take_catalog()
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
                on_abort=draft.on_abort,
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
            raise product_error(error) from None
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
        if self._config.seeding_start is not None and unseeded(value):
            # A migrated store's start is stored by its seeding admission.
            template = with_prompt(template, self._config.seeding_start[0])
        profile = self._config.profile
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
        on_abort: str | None = None,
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
            _input_policy(when_idle, when_busy, on_abort)
            key = request_key(request_id)
            if kind == "continue":
                if (
                    content is not None
                    or when_idle is not None
                    or when_busy is not None
                    or on_abort is not None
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
                on_abort=on_abort,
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
        on_abort: str | None = None,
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
                    InputDraft(
                        kind,
                        key,
                        message,
                        entry,
                        when_busy=when_busy,
                        on_abort=on_abort,
                    ),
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
        value = await self._config.boundary_catalog(tx, value)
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
                InputDraft(kind, key, message, entry, on_abort=on_abort, system=system),
                idle_modes=queue_modes(self._config.queue_modes),
            )
            _started(started, queued)
            await _place_custom(tx, cid, context, queued)
            return await _referenced(tx, queued, message, provider_text)
        await tx.conversation(cid)
        template = decode_canonical(value["template"])
        assert type(template) is AgentProviderRequestSnapshot
        if unseeded(value):
            # The first write after DE41 activation: the imported history
            # becomes the context in the commit of the first admission.
            if self._store.legacy_seed is None:
                raise DurableProductError("imported_history")
            seeded = await tx.append_entry(cid, self._store.legacy_seed)
            (await tx.doc(HEADER))["legacy_seed"] = seeded.id
            template = await self._config.store_seeding_start(
                tx, storage, value, template
            )
        saved = peek_document(storage, LIVE, cid)
        failure = None if saved is None else saved["value"].get("runFailure")
        if kind == "continue":
            placed = await start_continue(
                tx, cid, key, queue_modes(self._config.queue_modes), template, failure
            )
            return _input_receipt(placed)
        assert message is not None
        placed_entry = await tx.append_entry(
            cid,
            message_entry(message) if entry is None else input_entry(message, entry),
        )
        task_id = await create_generation(
            tx, cid, encode_canonical(seed(template, message, system)), ()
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
            raise product_error(error) from None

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
        if self._config.profile is None:
            raise DurableProductError("profile_required")
        if list(self._config.profile._selection) != value["selection"]:
            raise DurableProductError("incompatible")
        profile = self._config.profile
        if self._scheduler is None:
            scheduler = await owned_call(
                lambda: TaskScheduler(
                    self._session,
                    self._config.builtins(profile, catalog),
                    restart_limit=self._restart_policy,
                    agent=self._config.agent,
                )
            )
            self._config.opened_scheduler(catalog)
            self._scheduler = scheduler
            # DE31b: a task's handle admits here through ``_admission``.
            register_product(scheduler, self)
            await scheduler.aopen()
        elif self._config.scheduled != catalog:
            raise DurableProductError("incompatible")
        return self._scheduler

    def _preflight(self, root: Tree, value: Tree) -> RecoveryCatalog:
        return preflight(self._store, self._config, self._restart_policy, root, value)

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
        return product_error(error).code == "closed"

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
        return product_error(error)

    async def resume(
        self, selection: DurableRunSelection | None = None, **unsupported: object
    ) -> DurableRunResult:
        refuse_options(unsupported)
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
        await self._config.refresh()
        if boundary and selection is None and await self._read(self._deferred_boundary):
            await self._commit_deferred_boundary()
        value, root = await self._read(lambda: self._selected(selection))
        # DE29h: a live conversation compaction (also one a reopen finds)
        # runs on this scheduler; the run returns once it is terminal.
        storage = self._session._owner.storage
        own = compactions
        if self._config.profile is not None and live:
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
                if self._config.profile is None:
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
        modes = queue_modes(self._config.queue_modes)
        # The open scheduler's generations settle failures under the policy
        # they captured; the deferred boundary follows the same one.
        policy = self._config.failure_policy()

        async def boundary(tx: AsyncTx) -> bool:
            # Recheck on the line in this commit, before any table write: no
            # other commit can change the transcript in between.
            try:
                ready = self._deferred_boundary()
            except Exception:  # noqa: BLE001 - an unreadable store writes nothing
                return False
            if not ready:
                return False
            value = await self._config.boundary_catalog(tx, self._header())
            if not RecoveryCatalog.capture(value, self._config.tools()).unchanged:
                # A live task keeps the catalog it was bound with.
                return False
            return await idle_boundary(tx, cid, modes, policy)

        started: bool = await self._session.acommit(boundary)
        del started
        # A rebound catalog becomes the open scheduler's before it runs.
        await self._config.refresh()

    def _deferred_boundary(self) -> bool:
        """Whether the latest run ended with items queued behind it."""
        if self._config.profile is None:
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
            self._config.rebinds
            or RecoveryCatalog.capture(value, self._config.tools()).unchanged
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

        refuse_options(unsupported)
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

        refuse_options(unsupported)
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
                self._config.profile is not None
                and list(self._config.profile._selection) != value["selection"]
            ):
                raise DurableProductError("incompatible")
            storage = self._session._owner.storage
            found = adjudication.winner(storage, value, task_id, nonce, family, witness)
            if found is not None:
                return found
            if self._config.profile is None:
                raise DurableProductError("profile_required")
            adjudication.refuse_second_decision(storage, value, task_id)
            current = self._config.tools()
            catalog = RecoveryCatalog.capture(value, current, self._config.rebinds)
            if self._scheduler is not None and self._config.scheduled != catalog:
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
                        self._config.tools(),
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
        refuse_options(unsupported)
        self._check("durable_authorize_retry")
        self._mutation_gate()
        task_id = product_task_id(task_id)
        DurableRunSelection(task_id, nonce)

        async def authorize() -> ResolutionResult:
            value = await self._read(self._header)
            catalog = self._config.catalog(value)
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
        check_ownership(self._store, self._config, root)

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
        refuse_options(unsupported)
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
                queue_modes=queue_modes(self._config.queue_modes),
            )
            return _input_receipt(record)

        return await self._owned(lambda: self._paused_commit(admit))

    async def handoff(
        self, text: str, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """``reset(text)``: a new context opened by ``text`` (Pi's handoff)."""
        refuse_options(unsupported)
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
        refuse_options(unsupported)
        self._check("durable_fork")
        self._mutation_gate()
        at = product_forks.entry_id(entry_id)
        return await self._rebind(lambda storage, cid: at)

    async def clone(self, **unsupported: object) -> int:
        """``fork`` at the newest entry visible from the bound conversation;
        ``invalid_request`` when it has none."""
        refuse_options(unsupported)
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

    @property
    def imported_refusal(self) -> str | None:
        """Why a migrated store's imported history cannot be seeded (DE41),
        else ``None``: such a store takes no input, and a configuration
        written before its seed would leave it irreversible (DE44zk)."""
        return self._store.imported_refusal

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
                storage, value, value["conversation"], lambda: self._store.legacy_seed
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
        refuse_options(unsupported)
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
        refuse_options(unsupported)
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
        refuse_options(unsupported)
        self._check("durable_compact")
        self._mutation_gate()
        if instructions is not None and type(instructions) is not str:
            raise DurableProductError("invalid_request")
        if self._config.profile is None:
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
            raise product_error(error) from None

    async def _admit_compaction(self, instructions: str | None, *, busy: bool) -> int:
        """The manual compaction and its ``pipy.live`` status in one commit,
        after the product's checks on the line (Pi ``createCompaction``)."""
        from .native.durable.compaction_task import create_compaction

        self._mutation_gate()
        profile, definition = self._config.profile, self._config.compaction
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
        if self._config.catalog_pending() and await self.queued():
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
        await self._config.rebind_before_compaction()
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
            if unseeded(await self._read(self._header)):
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
            raise product_error(error) from None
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
                raise product_error(error) from None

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

    async def abort(self, **unsupported: object) -> AbortResult:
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
        ``incompatible`` for options. Returns the inputs it withdrew
        (``AbortResult.withdrawn``), so a host can hand them back; an input
        submitted with ``on_abort="keep"`` stays queued and is not among
        them.
        """
        refuse_options(unsupported)
        _reached, result = await self._abort_reached()
        return result

    async def _abort_reached(self) -> tuple[tuple[int, ...], AbortResult]:
        """``abort()`` returning the marked task IDs too (private for the RPC
        ``abort``)."""
        self._check("durable_abort")
        self._mutation_gate()
        return await asyncio.shield(self._spawn(self._abort))

    async def _abort(self) -> tuple[tuple[int, ...], AbortResult]:
        cid = self._conversation_id
        definitions = {identity(d.name): d for d in self._config.definitions()}

        async def mark(tx: AsyncTx) -> tuple[tuple[int, ...], AbortResult]:
            return await mark_scope(
                tx, cid, False, definitions, check=self._abort_check
            )

        try:
            marked: tuple[tuple[int, ...], AbortResult] = await self._session.acommit(
                mark
            )
        except UnsupportedTaskExecution:
            # A task whose definition version differs (as a resume refuses).
            raise DurableProductError("incompatible") from None
        except Exception as error:  # noqa: BLE001 - payload-free refusals
            raise product_error(error) from None
        reached, result = marked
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
        return reached, result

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
        if self._config.profile is None:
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
        catalog = self._config.catalog(value)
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
        refuse_options(unsupported)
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
        await self._config.change(
            profile,
            {
                "thinking": thinking,
                "steering_mode": steering_mode,
                "follow_up_mode": follow_up_mode,
                "auto_compaction": auto_compaction,
                "auto_retry": auto_retry,
            },
            (system_prompt, tool_budget),
        )

    async def configuration(self) -> DurableConfiguration:
        """The effective configuration: the header's selection, the stored
        settings over the host's (DE43c5)."""
        self._check("durable_configuration")
        return await self._config.effective()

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
            self._config.follow_route(catalog)
            watch = getattr(catalog, "watch", None)
            if watch is not None:
                # A changing ``/mcp`` form refuses while this session is
                # busy (DE44zh review round 2).
                watch(self._catalog_busy)
        return before_run is not None or next_turn is not None or catalog is not None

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
        return not await self._read(self._store.live_tasks) and not await self.queued()

    def _scheduler_runs(self) -> bool:
        """Whether the open scheduler runs or drains anything (on the line)."""
        from .native.durable.run_slots import busy, lanes

        scheduler = self._scheduler
        if scheduler is None:
            return False
        with scheduler._guard:
            return busy(scheduler) or bool(lanes(scheduler))


def _input_text(content: object) -> str:
    """A queued item's ``UserInput`` as text: the string, or its text
    blocks (an image prompt's images are not text)."""
    if type(content) is str:
        return content
    assert type(content) is list
    return "".join(b["text"] for b in content if b.get("type") == "text")


def _holds(reason: str | None) -> bool:
    """Whether an inspection reason holds the run. A task marked for abort
    is settling: its abort is under way (coordinator decision 2026-12-03),
    so a resume that checks between the mark and the abort keeps waiting."""
    return reason is not None and reason != "abort_requested"


def _report_option(on_report: object) -> None:
    """DE39f: the host's report sink must be callable."""
    if not callable(on_report):
        raise UnsupportedDurableCapability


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
    refuse_options(unsupported)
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
    agent_option(agent)
    product_settings(settings)
    store = await create_store(
        path,
        workspace=workspace,
        profile=profile,
        request_template=request_template,
        tools=tools,
        agent=agent,
        on_report=on_report,
    )
    return DurableProductSession(store, profile, None, restart_limit, settings=settings)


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
    settings: SettingsSource = None,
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
    MCP tools (DE44l), as ``create_durable_product_session``'s does, and
    ``settings`` is its compaction policy source.
    """
    if type(system_prompt) is not str or type(tool_stops) is not bool:
        raise DurableProductError("invalid_request")
    agent_option(agent)
    product_settings(settings)
    if on_report is not None:
        _report_option(on_report)
    store = await memory_store(
        workspace=workspace,
        profile=profile,
        tools=tools,
        system_prompt=system_prompt,
        tool_stops=tool_stops,
        agent=agent,
        on_report=on_report,
    )
    return DurableProductSession(store, profile, None, restart_limit, settings=settings)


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
    refuse_options(unsupported)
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
    on_report: OnReport | None, path: Path, **options: Any
) -> DurableProductSession:
    """``open_durable_product_session`` whose Session reports to
    ``on_report`` (host-only, as ``create_reporting_product_session``;
    ``None``: a host with nobody to show a report to)."""
    if on_report is not None:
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
    agent_option(agent)
    agent_option(history_agent)
    product_settings(settings)
    store = await open_store(
        path,
        workspace=workspace,
        profile=profile,
        tools=tools,
        selection=selection,
        agents=(agent, history_agent),
        expected_binding=expected_binding,
        require_bound_tools=require_bound_tools,
        require_projection=require_projection,
        switch_model=switch_model,
        on_report=on_report,
    )
    product = DurableProductSession(
        store, profile, selection, restart_limit, settings=settings
    )
    if store.switching:
        assert profile is not None
        await _switch_model(product, profile, store.configured.get("thinkingLevel"))
    return product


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
