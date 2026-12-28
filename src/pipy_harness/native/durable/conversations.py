"""Harness conversation creation and conversation handles (DE30b).

Adapted from Pi durable ``harness/harness.ts`` (``HarnessImpl.root``,
``createConversation``, ``#create``, the built-in ``conversationCreated``,
``ConversationImpl``) and ``harness/agent.ts`` (``createAgent``) at release
1.5.0 (f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt.

Native has no Harness subclass of the Session. :class:`Conversations`
makes a Session one: from then on every transaction of that Session that
creates or forks a conversation (``create_conversation``,
``fork_conversation``, the root) runs the built-in creation hook in the
creating commit, right after the conversation is staged: ``pi.inbox`` and
``pi.usage`` empty, ``pi.provider`` with a fresh session ID, ``pi.agent``
per Pi ``createAgent`` (empty when ownerless, a copy of the owner
conversation's agent when task-owned, a fork's ``asOf`` copy kept), then
the host's ``conversation_created`` hook. Native defines no ``pi.live``.
A plain Session (the durable product session) creates bare conversations,
as Pi's plain ``Session`` does.

The hook runs through the commit's own transaction view: a ``SyncTx`` in
``commit()``, where the host hook must not return an awaitable, and an
``AsyncTx`` in ``acommit()``, where an awaitable is awaited. Its raise
rejects the creating operation.

DE31h adds Pi's scheduling handle methods (``agent``, ``submit``,
``compact``, ``abort``, ``wait_for_idle``, ``watch``) and the selection
APIs (``scan``, ``env``) through ``conversation_host``; the scheduler comes
from ``Conversations.attach``. DE32b2 installs its ``env`` builder on the
Session as well: every tool call and prompt input of that Session builds
its environment with it (``call_env``).
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import uuid4

from ..telemetry import TelemetryContext
from . import conversation_host as host
from .agent import (
    AGENT_DOC,
    Agent,
    AgentChange,
    aconfigure,
    configure,
    validated_change,
)
from .context import ContextView, aread_session_context, read_session_context
from .conversation_host import EnvBuilder, EnvTarget, HostSubmission
from .conversation_reset import areset, reset, reset_entry
from .conversation_tree import (
    ChildCursor,
    Children,
    ConversationTree,
    Order,
    achildren,
    atree,
    children,
    tree,
)
from .conversation_views import ConversationWindow
from .conversation_watches import ConversationWatch
from .generation import PROVIDER_DOC, USAGE_DOC
from .inbox import INBOX
from .records import ConversationId, ConversationRecord, EntryRecord, SubmissionRecord
from .session import CancelView
from .session_core import AsyncTx, CommitPersistence, Session, SyncTx, _op, _value
from .storage import Cursor, EntryQuery, Page
from .tx import ROOT_CONVERSATION_ID

if TYPE_CHECKING:
    from .inbox import AbortResult
    from .scheduler import TaskScheduler

__all__ = [
    "ROOT_CONVERSATION_ID",
    "Conversation",
    "ConversationCreated",
    "ConversationInit",
    "Conversations",
    "EnvBuilder",
    "EnvTarget",
    "HostSubmission",
]

T = TypeVar("T")
Tree = dict[str, Any]
# Pi ``HarnessOptions.conversationCreated``: ``(tx, record)``, the commit's view.
ConversationCreated = Callable[[Any, ConversationRecord], object]
# Pi ``ConversationInit``: ``(tx, conversation_id)`` in the creating commit.
ConversationInit = Callable[[Any, int], object]
# The entry query keys Pi ``conversationEntries`` keeps; the conversation is the handle's.
_ENTRY_KEYS = ("minEntryId", "maxEntryId", "order")


def _sync_only(outcome: object, what: str) -> None:
    if inspect.isawaitable(outcome):
        if inspect.iscoroutine(outcome):
            outcome.close()
        raise TypeError(f"{what} in a sync commit must not return an awaitable")


def _fresh_provider(draft: Any) -> None:
    # Pi ``ProviderDoc.initial`` mints the session ID; native mints it here,
    # in generation's format, and a fork's ``initial`` policy gives a new one.
    if draft["sessionId"] is None:
        draft["sessionId"] = uuid4().hex


def _owner_conversation(record: ConversationRecord) -> int | None:
    tree = cast(Tree, record.to_tree())
    owner = tree.get("owner")
    return None if owner is None else cast(int, owner["conversationId"])


def _builtins(tx: SyncTx, record: ConversationRecord) -> None:
    cid = record.id
    tx.doc(INBOX, conversation_id=cid)
    tx.doc(USAGE_DOC, conversation_id=cid)
    _fresh_provider(tx.doc(PROVIDER_DOC, conversation_id=cid))
    # Pi ``createAgent``: a fork keeps its ``asOf`` copy.
    if "parent" in cast(Tree, record.to_tree()):
        return
    agent = tx.doc(AGENT_DOC, conversation_id=cid)
    owner = _owner_conversation(record)
    if owner is not None:
        agent.update(tx.doc(AGENT_DOC, conversation_id=owner).snapshot().thaw())


async def _abuiltins(tx: AsyncTx, record: ConversationRecord) -> None:
    cid = record.id
    await tx.doc(INBOX, conversation_id=cid)
    await tx.doc(USAGE_DOC, conversation_id=cid)
    _fresh_provider(await tx.doc(PROVIDER_DOC, conversation_id=cid))
    if "parent" in cast(Tree, record.to_tree()):
        return
    agent = await tx.doc(AGENT_DOC, conversation_id=cid)
    owner = _owner_conversation(record)
    if owner is not None:
        source = await tx.doc(AGENT_DOC, conversation_id=owner)
        agent.update(source.snapshot().thaw())


def _creation_hook(
    host: ConversationCreated | None,
) -> Callable[[Any, ConversationRecord], object]:
    """Pi ``HarnessImpl.conversationCreated``: the built-ins, then ``host``."""

    async def created_async(tx: AsyncTx, record: ConversationRecord) -> None:
        await _abuiltins(tx, record)
        if host is not None and inspect.isawaitable(outcome := host(tx, record)):
            await outcome

    def created(tx: Any, record: ConversationRecord) -> object:
        if type(tx) is AsyncTx:
            return created_async(tx, record)
        _builtins(tx, record)
        if host is not None:
            _sync_only(host(tx, record), "conversation_created")
        return None

    return created


def _check_options(agent: object, init: object) -> None:
    if agent is not None:
        if type(agent) is not AgentChange:
            raise TypeError("agent must be an AgentChange")
        validated_change(agent)
    if init is not None and not callable(init):
        raise TypeError("init must be callable")


def _entry_query(
    conversation_id: int, query: Mapping[str, object] | None
) -> EntryQuery:
    if query is None:
        query = {}
    if not isinstance(query, Mapping):
        raise TypeError("Expected an entry query mapping")
    kept = {key: query[key] for key in _ENTRY_KEYS if key in query}
    return EntryQuery({"conversationId": conversation_id, **kept})


# Pi ``CreateTarget``: the root, an independent conversation, or a fork.
_Target = tuple[str, Any]


class Conversations:
    """Pi ``Harness`` conversation creation over one Session.

    Constructing it installs the built-in creation hook (and the host's
    ``conversation_created``) on ``session`` for every later creating
    transaction; a Session takes one installation.
    """

    __slots__ = ("_env", "_scheduler", "_session")

    def __init__(
        self,
        session: Session,
        *,
        conversation_created: ConversationCreated | None = None,
        env: EnvBuilder | None = None,
    ) -> None:
        if not isinstance(session, Session):
            raise TypeError("Expected a Session")
        if conversation_created is not None and not callable(conversation_created):
            raise TypeError("conversation_created must be callable")
        self._env = host.checked_env(env)
        self._scheduler: TaskScheduler | None = None
        cache = session._cache
        if cache.conversation_created is not None:
            raise RuntimeError("The Session already creates conversations")
        cache.conversation_created = _creation_hook(conversation_created)
        # Tool calls and prompt inputs build with the same builder (DE32b2).
        cache.env = self._env
        self._session = session

    @property
    def session(self) -> Session:
        return self._session

    # -- scheduler and selection (DE31h) ------------------------------------

    def attach(self, scheduler: TaskScheduler) -> None:
        """Bind the Session's ``TaskScheduler`` (Pi's Harness owns one): the
        handle methods that schedule work use it. Once per Conversations."""
        checked = host.checked_scheduler(self._session, scheduler)
        if self._scheduler is not None:
            raise RuntimeError("A scheduler is already attached")
        self._scheduler = checked

    @property
    def scheduler(self) -> TaskScheduler | None:
        return self._scheduler

    def scan(
        self,
        query: Mapping[str, object] | None,
        limit: int,
        cursor: Cursor | None = None,
    ) -> Page[ConversationRecord]:
        """Pi ``scanConversations``: one committed page of conversation
        records in ID order, filtered by ``ownerTaskId`` or
        ``ownerConversationId``; ``order`` as Storage's."""
        return host.scan(self._session, query, limit, cursor)

    async def ascan(
        self,
        query: Mapping[str, object] | None,
        limit: int,
        cursor: Cursor | None = None,
    ) -> Page[ConversationRecord]:
        """:meth:`scan` from a task."""
        return await host.ascan(self._session, query, limit, cursor)

    # -- creation (Pi ``root``, ``createConversation``, ``#create``) ---------

    def root(
        self, *, agent: AgentChange | None = None, init: ConversationInit | None = None
    ) -> Conversation:
        """Pi ``Harness.root``: the root conversation (ID 1), created with
        ``agent`` and ``init`` in one commit on first use; later calls return
        it without a commit and ignore both."""
        return self._create(("root", None), agent, init)

    async def aroot(
        self, *, agent: AgentChange | None = None, init: ConversationInit | None = None
    ) -> Conversation:
        """:meth:`root` from a task; an awaitable ``init`` is awaited."""
        return await self._acreate(("root", None), agent, init)

    def create_conversation(
        self,
        ownership: object,
        *,
        agent: AgentChange | None = None,
        init: ConversationInit | None = None,
    ) -> Conversation:
        """Pi ``Harness.createConversation``: a new conversation with its
        built-in documents, ``agent`` applied, then ``init``, in one commit.
        A raise stores nothing."""
        return self._create(("independent", ownership), agent, init)

    async def acreate_conversation(
        self,
        ownership: object,
        *,
        agent: AgentChange | None = None,
        init: ConversationInit | None = None,
    ) -> Conversation:
        """:meth:`create_conversation` from a task."""
        return await self._acreate(("independent", ownership), agent, init)

    def conversation(self, conversation_id: int) -> Conversation | None:
        """Pi ``Harness.conversation``: a handle when the conversation exists."""
        key = _conversation_key(conversation_id)
        storage = self._session._owner.storage
        found = self._session.read_on_line(lambda: storage.conversation(key))
        return None if found is None else Conversation(self, found.id)

    async def aconversation(self, conversation_id: int) -> Conversation | None:
        """:meth:`conversation` from a task."""
        key = _conversation_key(conversation_id)
        storage = self._session._owner.storage
        found = await self._session.aread_on_line(lambda: storage.conversation(key))
        return None if found is None else Conversation(self, found.id)

    def _create(
        self, target: _Target, agent: AgentChange | None, init: ConversationInit | None
    ) -> Conversation:
        _check_options(agent, init)

        def change(tx: SyncTx) -> int:
            kind, value = target
            if kind == "root":
                if tx.conversation(ROOT_CONVERSATION_ID) is not None:
                    return ROOT_CONVERSATION_ID
                record = _value(tx._core.create_root_conversation(tx))
            elif kind == "fork":
                record = tx.fork_conversation(*value)
            else:
                record = tx.create_conversation(value)
            if agent is not None:
                configure(tx, record.id, agent)
            if init is not None:
                _sync_only(init(tx, record.id), "init")
            return record.id

        return Conversation(self, self._session.commit(change))

    async def _acreate(
        self, target: _Target, agent: AgentChange | None, init: ConversationInit | None
    ) -> Conversation:
        _check_options(agent, init)

        async def change(tx: AsyncTx) -> int:
            kind, value = target
            if kind == "root":
                if await tx.conversation(ROOT_CONVERSATION_ID) is not None:
                    return ROOT_CONVERSATION_ID
                record = await _op(tx._core.create_root_conversation(tx))
            elif kind == "fork":
                record = await tx.fork_conversation(*value)
            else:
                record = await tx.create_conversation(value)
            if agent is not None:
                await aconfigure(tx, record.id, agent)
            if init is not None and inspect.isawaitable(outcome := init(tx, record.id)):
                await outcome
            return record.id

        return Conversation(self, await self._session.acommit(change))


def _conversation_key(conversation_id: object) -> ConversationId:
    if type(conversation_id) is not int or conversation_id < 1:
        raise TypeError("Expected a conversation ID")
    return ConversationId(conversation_id)


class Conversation:
    """Pi ``Conversation``: a stateless handle of one conversation."""

    __slots__ = ("_host", "id")

    def __init__(self, host: Conversations, conversation_id: int) -> None:
        self._host = host
        self.id = conversation_id

    def __repr__(self) -> str:
        return f"Conversation({self.id})"

    @property
    def _session(self) -> Session:
        return self._host._session

    # -- commits bound to the conversation ------------------------------------

    def commit(
        self,
        change: Callable[[SyncTx], T],
        *,
        cancel: CancelView | None = None,
        telemetry: TelemetryContext | None = None,
        persistence: CommitPersistence | None = None,
    ) -> T:
        """Pi ``Conversation.commit``: a Session commit whose task creation
        defaults to this conversation."""
        return self._session._commit(
            change,
            cancel=cancel,
            conversation_id=self.id,
            persistence=persistence,
            telemetry=telemetry,
        )

    async def acommit(
        self,
        change: Callable[[AsyncTx], T | Awaitable[T]],
        *,
        cancel: CancelView | None = None,
        telemetry: TelemetryContext | None = None,
        persistence: CommitPersistence | None = None,
    ) -> T:
        """:meth:`commit` from a task."""
        return await self._session._acommit(
            change,
            cancel=cancel,
            conversation_id=self.id,
            persistence=persistence,
            telemetry=telemetry,
        )

    def configure(self, change: AgentChange) -> None:
        """Pi ``Conversation.configure``: one agent change in its own commit."""
        validated_change(change)
        self._session.commit(lambda tx: configure(tx, self.id, change))

    async def aconfigure(self, change: AgentChange) -> None:
        """:meth:`configure` from a task."""
        validated_change(change)

        async def apply(tx: AsyncTx) -> None:
            await aconfigure(tx, self.id, change)

        ignored: object = await self._session.acommit(apply)
        del ignored

    # -- reads ------------------------------------------------------------

    def context(self, *, at: int | None = None) -> ContextView:
        """Pi ``Conversation.context``: the context at ``at`` or the newest entry."""
        return read_session_context(self._session, self.id, at)

    async def acontext(self, *, at: int | None = None) -> ContextView:
        """:meth:`context` from a task."""
        return await aread_session_context(self._session, self.id, at)

    def entries(
        self,
        query: Mapping[str, object] | None,
        limit: int,
        cursor: Cursor | None = None,
    ) -> Page[EntryRecord]:
        """Pi ``Conversation.entries``: one page of the fork-aware entries.

        ``query`` may bound ``minEntryId``/``maxEntryId`` and set ``order``;
        other keys, also ``conversationId``, are ignored.
        """
        scan = _entry_query(self.id, query)
        storage = self._session._owner.storage
        return self._session.read_on_line(
            lambda: storage.scan_entries(scan, limit, cursor)
        )

    async def aentries(
        self,
        query: Mapping[str, object] | None,
        limit: int,
        cursor: Cursor | None = None,
    ) -> Page[EntryRecord]:
        """:meth:`entries` from a task."""
        scan = _entry_query(self.id, query)
        storage = self._session._owner.storage
        return await self._session.aread_on_line(
            lambda: storage.scan_entries(scan, limit, cursor)
        )

    # -- fork and reset ---------------------------------------------------

    def fork(
        self,
        at: int,
        ownership: object,
        *,
        agent: AgentChange | None = None,
        init: ConversationInit | None = None,
    ) -> Conversation:
        """Pi ``Conversation.fork``: a child at the visible entry ``at`` with
        the creation hook's documents, ``agent`` and ``init`` in one commit."""
        return self._host._create(("fork", (self.id, at, ownership)), agent, init)

    async def afork(
        self,
        at: int,
        ownership: object,
        *,
        agent: AgentChange | None = None,
        init: ConversationInit | None = None,
    ) -> Conversation:
        """:meth:`fork` from a task."""
        target = ("fork", (self.id, at, ownership))
        return await self._host._acreate(target, agent, init)

    def reset(
        self,
        handoff: str | None = None,
        *,
        request_id: str | None = None,
        telemetry: TelemetryContext | None = None,
    ) -> SubmissionRecord:
        """Pi ``Conversation.reset`` (DE30a ``conversation_reset.reset``)."""
        return reset(
            self._session, self.id, handoff, request_id=request_id, telemetry=telemetry
        )

    async def areset(
        self,
        handoff: str | None = None,
        *,
        request_id: str | None = None,
        telemetry: TelemetryContext | None = None,
    ) -> SubmissionRecord:
        """:meth:`reset` from a task (``conversation_reset.areset``)."""
        reset_entry(handoff)
        return await areset(
            self._session, self.id, handoff, request_id=request_id, telemetry=telemetry
        )

    # -- tree (DE30e read, DE30f handle) ------------------------------------

    def tree(
        self, limit: int, *, order: Order = "ascending"
    ) -> ConversationTree | None:
        """The conversation's tree (``conversation_tree.tree``): its path
        to the root and the first ``limit`` fork children in ``order``."""
        return tree(self._session, self.id, limit, order=order)

    async def atree(
        self, limit: int, *, order: Order = "ascending"
    ) -> ConversationTree | None:
        """:meth:`tree` from a task."""
        return await atree(self._session, self.id, limit, order=order)

    def children(
        self,
        limit: int,
        cursor: ChildCursor | None = None,
        *,
        order: Order | None = None,
    ) -> Children | None:
        """One page of the fork children (``conversation_tree.children``)."""
        return children(self._session, self.id, limit, cursor, order=order)

    async def achildren(
        self,
        limit: int,
        cursor: ChildCursor | None = None,
        *,
        order: Order | None = None,
    ) -> Children | None:
        """:meth:`children` from a task."""
        return await achildren(self._session, self.id, limit, cursor, order=order)

    # -- scheduling handle methods (DE31h, Pi ``Conversation``) -------------

    @property
    def _scheduler(self) -> TaskScheduler | None:
        return self._host._scheduler

    def agent(self) -> Agent[Any]:
        """Pi ``Conversation.agent``: the committed ``pi.agent`` resolved with
        the attached scheduler's agent source (its current registry snapshot
        and settings)."""
        return host.agent(self._session, self._scheduler, self.id)

    async def aagent(self) -> Agent[Any]:
        """:meth:`agent` from a task."""
        return await host.aagent(self._session, self._scheduler, self.id)

    def env(self) -> object:
        """Pi ``buildEnv``: the host's environment for this conversation
        (``Conversations(env=...)`` called with an ``EnvTarget``), or
        ``None`` without a builder."""
        return host.env(self._session, self._host._env, self.id)

    async def aenv(self) -> object:
        """:meth:`env` from a task; an awaitable builder result is awaited."""
        return await host.aenv(self._session, self._host._env, self.id)

    async def asubmit(
        self, draft: object, *, telemetry: TelemetryContext | None = None
    ) -> HostSubmission:
        """Pi ``Conversation.submit(draft)``: admit a write, input or continue
        draft in its own commit (DE31a/b rules) and resume the scheduler."""
        return await host.asubmit(self._scheduler, self.id, draft, telemetry=telemetry)

    async def asubmit_in(
        self, tx: object, draft: object, *, telemetry: TelemetryContext | None = None
    ) -> int:
        """Pi ``Conversation.submit(tx, draft)``: admit in the caller's
        ``acommit()`` transaction before its first table write; the
        submission ID."""
        return await host.asubmit_in(
            self._scheduler, self.id, tx, draft, telemetry=telemetry
        )

    def compact(self, instructions: str | None = None) -> int:
        """Pi ``Conversation.compact``: admit a manual compaction (DE29b) with
        the scheduler's ``pi.compaction`` definition; its task ID."""
        return host.compact(self._scheduler, self.id, instructions)

    async def acompact(self, instructions: str | None = None) -> int:
        """:meth:`compact` from a task."""
        return await host.acompact(self._scheduler, self.id, instructions)

    async def aabort(self, *, background: bool = False) -> AbortResult:
        """Pi ``Conversation.abort``: withdraw queued inputs, mark the
        ordinary scope's live work (background work too when
        ``background``) and wait until it drained. Returns the inputs it
        withdrew; one submitted with ``onAbort: "keep"`` stays queued."""
        return await host.aabort(self._scheduler, self.id, background)

    async def await_idle(self) -> None:
        """Pi ``Conversation.waitForIdle``: no live foreground task in the
        conversation's ordinary scope."""
        await host.await_idle(self._scheduler, self.id)

    def watch(
        self,
        *,
        window: ConversationWindow | None = None,
        cancel: CancelView | None = None,
    ) -> ConversationWatch:
        """Pi ``Conversation.watch`` (DE28d ``watch_conversation``)."""
        return self._session.watch_conversation(self.id, window=window, cancel=cancel)

    async def awatch(
        self,
        *,
        window: ConversationWindow | None = None,
        cancel: CancelView | None = None,
    ) -> ConversationWatch:
        """:meth:`watch` from a task."""
        return await self._session.awatch_conversation(
            self.id, window=window, cancel=cancel
        )
