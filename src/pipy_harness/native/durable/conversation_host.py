"""Host conversation handle methods and conversation selection (DE31h).

Adapted from Pi durable ``harness/harness.ts`` (``ConversationImpl.agent``,
``submit``, ``compact``, ``abort``, ``waitForIdle``, ``watch``;
``HarnessImpl.resolveAgent`` and ``buildEnv``) and ``harness/types.ts``
(``EnvTarget``, ``HarnessOptions.env``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

Pi's ``Harness`` owns its scheduler; native's :class:`Conversations` gets
it through ``attach(scheduler)``. The methods that schedule work (``agent``
reads the scheduler's agent source; ``submit``, ``compact``, ``abort`` and
``wait_for_idle`` resume it, as Pi's do) refuse without an attached, opened
scheduler before anything is written.

* ``asubmit`` admits any Pi ``SubmissionDraft`` in its own host commit
  through the one admission DE31a/b use (``conversation_handles._admission``
  inside ``admit_in``) and returns a :class:`HostSubmission`;
  ``asubmit_in`` admits in the caller's ``acommit()`` transaction.
* ``compact`` is DE29b's ``create_compaction`` (manual) with the
  scheduler's registered ``pi.compaction`` definition.
* ``aabort`` and ``await_idle`` are the scheduler's ``aabort_conversation``
  and ``await_idle``.
* ``agent`` resolves the committed ``pi.agent`` against the scheduler's
  agent source (current registry snapshot and settings); ``env`` calls the
  host's environment builder with an :class:`EnvTarget` (the selection
  seam; DE32b builds environments).
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from .records import ConversationRecord, SubmissionId
from .storage import ConversationQuery, Cursor, Page

if TYPE_CHECKING:
    from .agent import Agent
    from .scheduler import TaskScheduler
    from .session_core import AsyncTx, Session

Tree = dict[str, Any]

# Pi ``ConversationQuery`` minus nothing: owner filters and the order.
_SCAN_KEYS = ("ownerTaskId", "ownerConversationId", "order")


@dataclass(frozen=True, slots=True)
class EnvTarget:
    """Pi ``EnvTarget``: what ``env`` builds an environment for.

    ``cwd`` is the conversation's committed agent ``cwd`` (``None`` when
    unset); ``read`` is the Session, for committed document reads."""

    conversation_id: int
    cwd: str | None
    read: Session


# Pi ``HarnessOptions.env``: the conversation's environment, or ``None``.
EnvBuilder = Callable[[EnvTarget], object]


def checked_env(env: object) -> EnvBuilder | None:
    if env is not None and not callable(env):
        raise TypeError("env must be callable")
    return cast("EnvBuilder | None", env)


def checked_scheduler(session: Session, scheduler: object) -> TaskScheduler:
    from .scheduler import TaskScheduler

    if type(scheduler) is not TaskScheduler:
        raise TypeError("Expected a TaskScheduler")
    if scheduler._session is not session:
        raise ValueError("The scheduler runs another Session")
    return scheduler


def running(scheduler: TaskScheduler | None) -> TaskScheduler:
    """The attached scheduler, resumed (Pi ``tasks.resume()``)."""
    if scheduler is None:
        raise RuntimeError("Attach a TaskScheduler to the conversations first")
    scheduler.resume()
    return scheduler


# -- selection: scan by owner -------------------------------------------------


def scan_query(query: Mapping[str, object] | None) -> ConversationQuery:
    if query is None:
        query = {}
    if not isinstance(query, Mapping):
        raise TypeError("Expected a conversation query mapping")
    unknown = set(query) - set(_SCAN_KEYS)
    if unknown:
        raise ValueError(f"Unknown conversation query keys: {sorted(unknown)}")
    return ConversationQuery(dict(query))


def scan(
    session: Session,
    query: Mapping[str, object] | None,
    limit: int,
    cursor: Cursor | None,
) -> Page[ConversationRecord]:
    """Pi ``scanConversations`` from the host: one committed page in ID order."""
    scanned = scan_query(query)
    storage = session._owner.storage
    return session.read_on_line(
        lambda: storage.scan_conversations(scanned, limit, cursor)
    )


async def ascan(
    session: Session,
    query: Mapping[str, object] | None,
    limit: int,
    cursor: Cursor | None,
) -> Page[ConversationRecord]:
    scanned = scan_query(query)
    storage = session._owner.storage
    return await session.aread_on_line(
        lambda: storage.scan_conversations(scanned, limit, cursor)
    )


# -- selection: agent and environment ----------------------------------------


def _agent_state(found: Any) -> Tree | None:
    return None if found is None else cast(Tree, found.value.thaw())


def _resolve(scheduler: TaskScheduler | None, state: Tree | None) -> Agent[Any]:
    from .agent import resolve_agent
    from .generation_agent import phase_snapshot

    source = None if scheduler is None else scheduler._agent
    if source is None:
        raise RuntimeError("The attached scheduler has no agent source")
    inputs = phase_snapshot(source)

    def report(error: BaseException, extension: str | None) -> None:
        try:
            source.report(error, extension)
        except Exception:  # noqa: BLE001 - a failing report sink never fails the read
            return

    return resolve_agent(state, inputs.registry, inputs.settings, report)


def _require_agent_source(scheduler: TaskScheduler | None) -> None:
    if scheduler is None or scheduler._agent is None:
        raise RuntimeError("Attach a TaskScheduler with an agent source first")


def agent(session: Session, scheduler: TaskScheduler | None, cid: int) -> Agent[Any]:
    """Pi ``Conversation.agent``: the committed ``pi.agent`` resolved with the
    current registry snapshot and settings of the scheduler's agent source."""
    from .agent import AGENT_DOC

    _require_agent_source(scheduler)
    state = _agent_state(session.snapshot(AGENT_DOC, conversation_id=cid))
    return _resolve(scheduler, state)


async def aagent(
    session: Session, scheduler: TaskScheduler | None, cid: int
) -> Agent[Any]:
    from .agent import AGENT_DOC

    _require_agent_source(scheduler)
    state = _agent_state(await session.asnapshot(AGENT_DOC, conversation_id=cid))
    return _resolve(scheduler, state)


def _target(session: Session, cid: int, state: Tree | None) -> EnvTarget:
    cwd = None if state is None else state.get("cwd")
    return EnvTarget(cid, cast("str | None", cwd), session)


def env(session: Session, build: EnvBuilder | None, cid: int) -> object:
    """Pi ``buildEnv``: the host's environment for the conversation, built
    from its committed agent ``cwd`` at each call; ``None`` without a
    builder. Never called on the Session line; a builder that returns an
    awaitable needs ``aenv``."""
    from .agent import AGENT_DOC

    if build is None:
        return None
    state = _agent_state(session.snapshot(AGENT_DOC, conversation_id=cid))
    built = build(_target(session, cid, state))
    if inspect.isawaitable(built):
        if inspect.iscoroutine(built):
            built.close()
        raise TypeError("An async env builder needs aenv()")
    return built


async def aenv(session: Session, build: EnvBuilder | None, cid: int) -> object:
    from .agent import AGENT_DOC

    if build is None:
        return None
    found = await session.asnapshot(AGENT_DOC, conversation_id=cid)
    built = build(_target(session, cid, _agent_state(found)))
    return await built if inspect.isawaitable(built) else built


# -- submissions ---------------------------------------------------------------


class HostSubmission:
    """Pi ``Submission`` of a host admission: its record, its settlement and
    its withdrawal. Unlike a phase's bound submission it outlives nothing:
    the host's calls are never fenced."""

    __slots__ = ("_cid", "_id", "_scheduler")

    def __init__(self, scheduler: TaskScheduler, cid: int, sid: int) -> None:
        self._scheduler = scheduler
        self._cid = cid
        self._id = sid

    @property
    def id(self) -> int:
        return self._id

    @property
    def conversation_id(self) -> int:
        return self._cid

    def __repr__(self) -> str:
        return f"HostSubmission({self._id})"

    def _read(self) -> Tree:
        storage = self._scheduler._session._owner.storage
        record = storage.submission(SubmissionId(self._id))
        assert record is not None, "admitted submissions are never deleted"
        return cast(Tree, record.to_tree())

    def status(self) -> Tree:
        """The committed submission record, as a dict."""
        return self._scheduler._session.read_on_line(self._read)

    async def astatus(self) -> Tree:
        return await self._scheduler._session.aread_on_line(self._read)

    async def await_settled(self) -> Tree:
        """Pi ``Submission.wait``: resume the scheduler and return the record
        once it is ``done`` or ``unanswered``."""
        from .submissions import wait_submission

        scheduler = running(self._scheduler)
        record = await wait_submission(scheduler._session, self._cid, self._id)
        return cast(Tree, record.to_tree())

    async def aabort(self) -> str:
        """Pi ``Submission.abort``: withdraw a queued submission (``aborted``);
        a placed one is ``already_placed``, a settled one ``settled``."""
        from .conversation_children import withdraw

        async def change(tx: AsyncTx) -> str:
            return await withdraw(tx, self._id)

        return cast(str, await self._scheduler._session.acommit(change))


def _admit(scheduler: TaskScheduler, cid: int, draft: object) -> Any:
    from .conversation_handles import _admission

    return _admission(scheduler, cid, draft)


async def asubmit(
    scheduler: TaskScheduler | None, cid: int, draft: object
) -> HostSubmission:
    """Pi ``Conversation.submit(draft)``: admit in its own host commit."""
    from .submissions import admit_in

    attached = running(scheduler)
    admit = _admit(attached, cid, draft)
    session = attached._session

    async def change(tx: AsyncTx) -> int:
        return cast(int, await admit_in(session, tx, admit))

    sid = cast(int, await session.acommit(change))
    return HostSubmission(attached, cid, sid)


async def asubmit_in(
    scheduler: TaskScheduler | None, cid: int, tx: object, draft: object
) -> int:
    """Pi ``Conversation.submit(tx, draft)``: admit in the caller's
    ``acommit()`` transaction of the same Session, before its first table
    write. A phase's ``TaskTx`` refuses: a task admits through its
    invocation-bound handle (DE31a)."""
    from .submissions import ForeignTransaction, admit_in

    attached = running(scheduler)
    if not attached._session.owns_transaction(tx):
        raise ForeignTransaction()
    admit = _admit(attached, cid, draft)
    return cast(int, await admit_in(attached._session, tx, admit))


# -- compaction, abort, idle -----------------------------------------------------


def _compaction_definition(scheduler: TaskScheduler) -> Any:
    from .compaction_task import COMPACTION_NAME
    from .task_values import identity

    with scheduler._guard:
        generation = scheduler._definition_generation
    binding = generation.bindings.get(identity(COMPACTION_NAME))
    if binding is None:
        raise RuntimeError("The scheduler runs no pi.compaction definition")
    return binding.source


def compact(scheduler: TaskScheduler | None, cid: int, instructions: object) -> int:
    """Pi ``Conversation.compact``: DE29b's manual compaction with the
    scheduler's ``pi.compaction`` definition; its task ID."""
    from .compaction_task import create_compaction

    if instructions is not None and type(instructions) is not str:
        raise TypeError("Compaction instructions are a string")
    text: str | None = instructions
    attached = running(scheduler)
    task = _compaction_definition(attached)
    task_id: int = attached._session.commit(
        lambda tx: create_compaction(tx, task, cid, "manual", text)
    )
    return task_id


async def acompact(
    scheduler: TaskScheduler | None, cid: int, instructions: object
) -> int:
    """:func:`compact` from a task: DE29b's admission is a sync commit, so it
    runs on a worker thread."""
    return await asyncio.to_thread(compact, scheduler, cid, instructions)


async def aabort(scheduler: TaskScheduler | None, cid: int, background: object) -> None:
    """Pi ``Conversation.abort`` (the scheduler's ``aabort_conversation``)."""
    attached = running(scheduler)
    if type(background) is not bool:
        raise TypeError("background must be a bool")
    await attached.aabort_conversation(cid, background=background)


async def await_idle(scheduler: TaskScheduler | None, cid: int) -> None:
    """Pi ``Conversation.waitForIdle`` (the scheduler's ``await_idle``)."""
    await running(scheduler).await_idle(cid)
