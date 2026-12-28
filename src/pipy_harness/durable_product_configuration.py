"""What a durable product session's next run is bound to, and how that
changes.

A session runs with a model profile, a tool catalog, an agent source and
settings. The store's header and settings document hold what is committed;
:class:`ProductConfiguration` holds the live counterparts, makes every change
of them a commit (``configure``, DE43c5; an ordinary start's prompt and
budget, DE44m; a catalog the route bound again, DE44p and DE44zh) and lets
the open scheduler's built-in definitions follow.

The session owns the order: a change that rebinds the header runs under the
session's control with the scheduler paused, so no run captures a catalog
between such a commit and the scheduler's rebinding.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.durable.generation_agent import AgentSource

from .durable_product_store import (
    ProductStore,
    bound_template,
    product_error,
    rebind_idle,
    system_rows,
    tool_definition,
    tool_tree,
    unseeded,
)
from .native.durable.agent import AGENT_DOC
from .native.durable.agent_settings import SettingsSource, current_settings
from .native.durable.canonical_codec import decode_canonical, encode_canonical
from .native.durable.catalog_rebinding import catalog_differs
from .native.durable.compaction import compaction_policy
from .native.durable.definition_publication import rebind_builtins, replace_agent
from .native.durable.generation_transport import owned_call
from .native.durable.inbox import DEFAULT_QUEUE_MODES, queue_modes
from .native.durable.inspection_read import peek_document, tasks
from .native.durable.product_compaction import product_settings
from .native.durable.product_settings import SETTINGS, overlay
from .native.durable.product_settings import change as settings_change
from .native.durable.product_settings import follow as follow_settings
from .native.durable.product_settings import stored as stored_settings
from .native.durable.product_values import (
    DurableConfiguration,
    DurableProductError,
    DurableProviderProfile,
)
from .native.durable.recovery_catalog import HEADER, RecoveryCatalog
from .native.durable.session_core import AsyncTx
from .native.durable.start_configuration import (
    check_start,
    prompt_changes,
    start_writes,
    store_budget,
    store_start,
    with_prompt,
)
from .native.durable.storage import Storage
from .native.durable.submissions import (
    DEFAULT_AFTER_FAILED_RUN,
    AfterFailedRun,
    after_failed_run,
)
from .native.durable.tasks import Task
from .native.durable.tool_execution import (
    _tool_definition as _captured_tool_definition,
)

if TYPE_CHECKING:
    from .durable_product_api import DurableProductSession

Tree = dict[str, Any]
# An ordinary start's system prompt and tool budget (DE44m); ``None`` keeps.
Start = tuple[str | None, int | None]


class ProductConfiguration:
    """The configuration of one ``DurableProductSession``."""

    def __init__(
        self,
        product: DurableProductSession,
        store: ProductStore,
        profile: DurableProviderProfile | None,
        settings: SettingsSource,
    ) -> None:
        self._product = product
        self._store = store
        self._session, self._workspace = store.session, store.workspace
        # DE43c5: the committed product settings document, read at open and
        # replaced by each settings commit before it releases the line.
        self.stored: Tree = dict(store.configured)
        follow_settings(self._session, self._adopt_settings)
        self.profile = profile
        # A model change's profile, taken when its header commit publishes.
        self._rebinding: DurableProviderProfile | None = None
        follow_settings(self._session, self._adopt_binding, HEADER.kind)
        # DE29h: the compaction policy source (without one, Pi's values
        # with ``enabled: false``), never persisted; the stored
        # auto-compaction and auto-retry switches read over it (DE43c5).
        self.host_settings = product_settings(settings)
        self._settings = overlay(self.host_settings, lambda: self.stored)
        # The admission and inspection definition; each scheduler builds its
        # own with the queue modes it captures.
        self.compaction = (
            None if profile is None else profile._compaction_definition(self._settings)
        )
        # The host's agent source, never persisted (DE25c), and the agent
        # and history agent the session was opened with (DE44p).
        self.agent, self.agents = store.agent, store.agents
        self._tool_driver = store.tool
        self.tool = _captured_tool_definition(store.tool)
        # The ordinary binding (DE44p): a store bound with another catalog
        # takes this session's at the next run boundary.
        self.rebinds = store.rebinds
        # The ordinary route's catalog rebound within its lifetime (DE44zh).
        self._catalog_source: Callable[[], Any] | None = None
        # The recovery catalog the open scheduler's definitions hold, and
        # whether a commit changed the header under them since.
        self.scheduled: RecoveryCatalog | None = None
        self._stale = False
        # An ordinary start configured before an import's seeding admission,
        # which stores it (DE44m).
        self.seeding_start: Start | None = None
        # Host queue settings for the inbox boundaries (Pi steeringMode and
        # followUpMode). Changing them requires durable configuration.
        self.queue_modes: tuple[str, str] = DEFAULT_QUEUE_MODES
        # Pi HarnessSettings.afterFailedRun, private with the queue modes.
        # Captured with them when a resume first opens the scheduler.
        self.after_failed_run: str = DEFAULT_AFTER_FAILED_RUN
        self._policy_in_use: str | None = None

    # -- what a run is bound to ----------------------------------------------

    def tools(self) -> Tree:
        """The tool catalog as a header stores it."""
        return tool_tree(self.tool)

    def catalog(self, value: Tree) -> RecoveryCatalog:
        """This session's tools against the ones the header ``value`` binds."""
        return RecoveryCatalog.capture(value, self.tools(), self.rebinds)

    def failure_policy(self) -> AfterFailedRun:
        """The policy the open scheduler's generations captured, else the
        one it would capture."""
        return after_failed_run(self._policy_in_use or self.after_failed_run)

    def definitions(self) -> tuple[Task[Any, Any, Any], ...]:
        """What inspection knows the session's tasks by."""
        definitions: tuple[Task[Any, Any, Any], ...] = (
            (self.tool,)
            if self.profile is None
            else (self.profile._agent_definition(self.agent is not None), self.tool)
        )
        if self.compaction is not None:
            definitions += (self.compaction,)
        if self.agent is not None:
            # DE25c: run-end tasks are the agent registry's extension tasks.
            snapshot = self.agent.registry.snapshot()
            found = (snapshot.task(name) for name in snapshot.task_names())
            definitions += tuple(task for task in found if task is not None)
        return definitions

    def builtins(
        self, profile: DurableProviderProfile, catalog: RecoveryCatalog
    ) -> tuple[Task[Any, Any, Any], ...]:
        """The scheduler's built-in definitions for ``profile``: the
        generation reads the stored thinking level and auto-retry (DE43c5)."""
        return (
            profile._bound_definition(
                catalog,
                queue_modes(self.queue_modes),
                self.failure_policy(),
                agent=self.agent is not None,
                thinking_source=lambda: self.stored.get("thinkingLevel"),
                retry_source=lambda: self.stored.get("autoRetry"),
            ),
            _captured_tool_definition(replace(self._tool_driver, catalog=catalog)),
            profile._compaction_definition(
                self._settings, queue_modes(self.queue_modes)
            ),
        )

    def opened_scheduler(self, catalog: RecoveryCatalog) -> None:
        """The scheduler was built with :meth:`builtins` over ``catalog``."""
        self.scheduled = catalog
        self._policy_in_use = self.failure_policy()

    def follow_route(self, catalog: Callable[[], Any]) -> None:
        """The ordinary route's rebound catalog (DE44zh), asked at each idle
        run boundary. Only the ordinary routes give one: the ordinary
        binding, which rebinds at run boundaries (DE44p), also on Memory."""
        self._catalog_source, self.rebinds = catalog, True

    # -- committed changes ---------------------------------------------------

    async def change(
        self,
        profile: DurableProviderProfile | None,
        settings: Mapping[str, object],
        start: Start,
    ) -> None:
        """Commit a model ``profile``, ``settings`` (``configure``'s
        options) and an ordinary ``start``, each ``None`` keeping what is
        stored (``DurableProductSession.configure``)."""
        check_start(*start)
        fields = settings_change(settings)
        refusal = self._store.imported_refusal
        if profile is not None and self.profile is None:
            raise DurableProductError("profile_required")
        if refusal is not None:
            if profile is not None or fields:
                # An unseeded store's first write must be its seed (DE41): a
                # model or setting committed before it would leave the store
                # irreversible, and no run would take it (DE44zk).
                raise DurableProductError("imported_history", reason=refusal)
            # An imported history that cannot be seeded refuses input and
            # execution, so no run would take the start; it stores none and
            # the store stays reversible.
            start = (None, None)
        selection = None if profile is None else profile._selection

        # One commit decides against one committed revision: the settings
        # when no model or the bound one is named, ``busy`` for another model
        # while anything is live, else the rebind. A holder of the control
        # whose work is all terminal (a finishing resume) is waited for; the
        # rebind's own commit decides again.
        # The start (DE44m) commits with the settings or with the rebind, so
        # a refusal leaves the whole configuration untouched. A prompt
        # change, like a model change, commits under the control: a run
        # starting meanwhile captures its catalog before or after it,
        # never between the commit and the scheduler's rebinding.
        async def apply() -> None:
            outcome = await self._store_settings(fields, selection, start)
            if outcome == "busy":
                raise DurableProductError("busy")
            if outcome == "rebind":
                assert profile is not None
                await self._product._owned(
                    lambda: self._rebind_model(profile, fields, start)
                )
            elif outcome == "restart":
                await self._product._owned(
                    lambda: self._restart(profile, fields, start)
                )

        # One shielded operation: a cancelled caller withdraws neither the
        # decision nor the rebind it hands to.
        await asyncio.shield(self._product._spawn(apply))

    def _adopt_settings(self, value: Tree) -> None:
        # The commit listener, on the line: the stored document as committed.
        self.stored = value

    def _adopt_binding(self, value: Tree) -> None:
        # The commit listener, on the line: a committed model change makes
        # its profile the product's before any later read.
        pending = self._rebinding
        if pending is not None and value.get("selection") == list(pending._selection):
            self.profile, self._rebinding = pending, None

    async def _store_settings(
        self,
        fields: Tree,
        selection: tuple[str, ...] | None,
        start: Start = (None, None),
    ) -> str:
        """One commit: ``"stored"`` (``fields`` and the ``start``'s budget
        written) when ``selection`` is none or the header's and the prompt
        is unchanged; for another model nothing is written and it is
        ``"busy"`` while any task is live, else ``"rebind"``. A prompt
        change (DE44m) writes nothing here: ``"busy"`` while the open
        scheduler runs work (its catalog identity holds the header), else
        ``"restart"`` for :meth:`_restart` under the control."""

        async def write(tx: AsyncTx) -> str:
            nonlocal start
            value = self._store.header()
            if selection is not None and value["selection"] != list(selection):
                return "busy" if self._store.live_tasks() else "rebind"
            storage = self._session._owner.storage
            if unseeded(value):
                start = self._pend(storage, value, start)
            if prompt_changes(value, start[0]):
                return "busy" if self._product._scheduler_runs() else "restart"
            if fields:
                await _write_settings(tx, fields)
            changed = await store_start(tx, self._session._owner.storage, value, *start)
            assert not changed
            return "stored"

        try:
            outcome: str = await self._session.acommit(write)
        except Exception as error:  # noqa: BLE001 - payload-free refusals
            raise product_error(error) from None
        return outcome

    def _pend(self, storage: Storage, value: Tree, start: Start) -> tuple[None, None]:
        """On an imported store not yet seeded (on the line): an imported
        store's first write is its seed (reverse migration exports the
        writes after it), so the start waits for the seeding admission's
        commit. Each field given replaces the pending one; a start equal
        to the committed one leaves nothing pending. Nothing to write now."""
        merged = _over(self.seeding_start, start)
        self.seeding_start = merged if start_writes(storage, value, *merged) else None
        return (None, None)

    async def store_seeding_start(
        self,
        tx: AsyncTx,
        storage: Storage,
        value: Tree,
        template: AgentProviderRequestSnapshot,
    ) -> AgentProviderRequestSnapshot:
        """In the seeding admission's commit: the ordinary start configured
        before it (DE44m); the template the admitted run is seeded from."""
        # The seed changes the header, so a scheduler opened before (a
        # refused retry opens one) takes it at its next run.
        self._stale = True
        start = self.seeding_start
        if start is None:
            return template
        await store_start(tx, storage, value, *start)
        seeded: AgentProviderRequestSnapshot = with_prompt(template, start[0])
        return seeded

    async def _restart(
        self,
        profile: DurableProviderProfile | None,
        fields: Tree,
        start: Start,
    ) -> None:
        """Under the control (DE44m): one commit stores ``fields`` and the
        ``start`` whose prompt changes the header, ``busy`` with nothing
        written while the open scheduler runs work; then the open
        scheduler follows the new recovery catalog. No run captures a
        catalog meanwhile: each starts under the control. A ``profile``
        decided against a header a model change has since replaced is that
        model change again, decided here (:meth:`_rebind_model`)."""
        if profile is not None:
            selection = await self._product._read(
                lambda: self._store.header()["selection"]
            )
            if selection != list(profile._selection):
                await self._rebind_model(profile, fields, start)
                return

        async def write(tx: AsyncTx) -> bool:
            if self._product._scheduler_runs():
                raise DurableProductError("busy")
            if fields:
                await _write_settings(tx, fields)
            storage = self._session._owner.storage
            return await store_start(tx, storage, self._store.header(), *start)

        try:
            changed: bool = await self._session.acommit(write)
        except Exception as error:  # noqa: BLE001 - payload-free refusals
            raise product_error(error) from None
        if changed:
            await self._follow_catalog()

    async def _rebind_model(
        self,
        profile: DurableProviderProfile,
        fields: Tree,
        start: Start = (None, None),
    ) -> None:
        """Under the control: one commit rebinds the header's selection (the
        previous one kept in ``bindings`` for the runs it seeded) and stores
        ``fields`` and the ``start`` (DE44m); then the built-in definitions
        follow the new profile. A selection already bound (an earlier queued
        change) only stores ``fields`` and the start, like the same profile
        again."""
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
                return bound_template(
                    profile,
                    self._workspace,
                    self.tool,
                    replace(current, request=request),
                )
            except DurableProductError:
                raise DurableProductError("incompatible") from None

        async def rebind(tx: AsyncTx) -> str:
            value = self._store.header()
            if value["selection"] == list(profile._selection):
                return await self._store_bound(tx, value, fields, start)
            if self._store.live_tasks():
                raise DurableProductError("busy")
            return await self._taking_pending(
                value, start, lambda taken: rebound(tx, value, taken)
            )

        async def rebound(tx: AsyncTx, value: Tree, start: Start) -> str:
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
                await _write_settings(tx, fields)
            await store_budget(tx, storage, start[1])
            self._rebinding = profile
            return "rebound"

        try:
            outcome = await self._product._paused_commit(rebind)
        finally:
            self._rebinding = None
        await self._after_rebind(outcome, profile)

    async def _taking_pending(
        self,
        value: Tree,
        start: Start,
        write: Callable[[Start], Awaitable[str]],
    ) -> str:
        """In a model change's commit, on the line: on an import not yet
        seeded the change writes at once (limit 4), with the pending start
        under ``start``. The pending start is taken in this commit, so no
        later start sees it; a refusal leaves it pending."""
        if not unseeded(value):
            return await write(start)
        held = self.seeding_start
        self.seeding_start = None
        try:
            return await write(_over(held, start))
        except BaseException:
            self.seeding_start = held
            raise

    async def _store_bound(
        self,
        tx: AsyncTx,
        value: Tree,
        fields: Tree,
        start: Start,
    ) -> str:
        """A model change finding its selection already bound: ``fields``
        and the start, as for the same profile (``"restarted"`` when the
        prompt changed the header)."""
        storage = self._session._owner.storage
        if unseeded(value):
            start = self._pend(storage, value, start)
        if prompt_changes(value, start[0]) and self._product._scheduler_runs():
            raise DurableProductError("busy")
        if fields:
            await _write_settings(tx, fields)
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
        value = await self._product._read(self._store.header)
        # The header listener took the profile when the binding published.
        assert self.profile is profile
        self.compaction = profile._compaction_definition(self._settings)
        await self._follow_catalog(value)

    async def _follow_catalog(self, value: Tree | None = None) -> None:
        """After a committed header change (a model or an ordinary start's
        prompt, DE44m): the open scheduler's built-in definitions take the
        recovery catalog of the committed header."""
        scheduler = self._product._scheduler
        profile = self.profile
        if scheduler is None or profile is None:
            return
        if value is None:
            value = await self._product._read(self._store.header)
        catalog = self.catalog(value)
        builtins = self.builtins(profile, catalog)
        await owned_call(lambda: rebind_builtins(scheduler, builtins))
        self.scheduled = catalog

    async def refresh(self) -> None:
        """Under the control, the scheduler paused: a header the seeding
        admission changed under an open scheduler becomes its catalog
        before it runs anything (DE44m)."""
        if self._stale:
            await self._follow_catalog()
            self._stale = False

    def catalog_pending(self) -> bool:
        """Whether the route holds a catalog this session has not taken."""
        pending = getattr(self._catalog_source, "pending", None)
        return bool(pending is not None and pending())

    async def take_catalog(self) -> None:
        """At an idle run boundary, under the control with the scheduler
        paused (DE44zh): the catalog the ordinary route bound again within
        its lifetime becomes this session's, as an open with it would make
        it: the tools and agent (the history agent for a history with
        ``pi.system`` entries), the start's prompt stored now, the header's
        catalog rebound by the admission's boundary (DE44p). Not while a
        task is live: a run keeps the catalog it was bound with."""
        source = self._catalog_source
        if source is None or self._product._scheduler_runs():
            return
        if await self._product._read(self._store.live_tasks):
            return
        change = await asyncio.to_thread(source)
        if change is None:
            return
        tool = tool_definition(change.tools, self._workspace, change.agent)
        storage = self._session._owner.storage

        def chosen() -> AgentSource | None:
            if change.agent is None and change.history_agent is not None:
                if system_rows(storage, self._store.header()):
                    return cast("AgentSource", change.history_agent)
            return cast("AgentSource | None", change.agent)

        agent = await self._product._read(chosen)
        scheduler = self._product._scheduler
        if scheduler is not None and agent is not self.agent:
            await owned_call(lambda: replace_agent(scheduler, agent))
        self._tool_driver, self.tool = tool, _captured_tool_definition(tool)
        self.agent, self.agents = agent, (change.agent, change.history_agent)

        async def prompt(tx: AsyncTx) -> bool:
            value, start = self._store.header(), (change.system_prompt, None)
            if unseeded(value):
                # Stored with the import's seeding admission (DE44m).
                self._pend(storage, value, start)
                return False
            return await store_start(tx, storage, value, *start)

        # Annotated: an unannotated ``acommit`` of a coroutine infers Never.
        stored: bool = await self._session.acommit(prompt)
        del stored
        # The open scheduler's built-ins follow at the run's refresh.
        self._stale = True

    async def boundary_catalog(self, tx: AsyncTx, value: Tree) -> Tree:
        """At a run boundary on the ordinary binding (DE44p): a store bound
        with another catalog takes this session's when no task is live; the
        header value the boundary seeds from."""
        if not self.rebinds:
            return value
        current = self.tools()
        if not catalog_differs(value, current):
            return value
        header_doc = await tx.doc(HEADER)
        storage = self._session._owner.storage
        if not rebind_idle(header_doc, storage, value, current, seeding=True):
            return value
        self._stale = True
        return cast(Tree, header_doc.snapshot().thaw())

    async def rebind_before_compaction(self) -> None:
        """A compaction offers no tools, but its summary may start the run
        of kept items from the header: take this catalog first when no run
        is live (DE44p)."""
        if not self.rebinds:
            return

        async def rebind(tx: AsyncTx) -> bool:
            value = self._store.header()
            return await self.boundary_catalog(tx, value) is not value

        rebound: bool = await self._session.acommit(rebind)
        del rebound
        await self.refresh()

    async def effective(self) -> DurableConfiguration:
        """The effective configuration: the header's selection, the stored
        settings over the host's (DE43c5)."""
        # One committed revision: the header's selection and the stored
        # settings read together; the defaults are that selection's profile.
        storage = self._session._owner.storage
        cid = self._product._conversation_id
        value, stored, profile, agent = await self._product._read(
            lambda: (
                self._store.header(),
                stored_settings(storage),
                self.profile,
                peek_document(storage, AGENT_DOC, cid),
            )
        )
        provider, model = value["selection"][0], value["selection"][1]
        driver = None if profile is None else profile._driver
        thinking = stored.get(
            "thinkingLevel", None if driver is None else driver.thinking
        )
        compaction = compaction_policy(
            current_settings(overlay(self.host_settings, lambda: stored))(),
            provider,
            model,
            None if agent is None else agent["value"].get("compaction"),
        )
        return DurableConfiguration(
            provider=provider,
            model=model,
            thinking=thinking or "off",
            steering_mode=stored.get("steeringMode", self.queue_modes[0]),
            follow_up_mode=stored.get("followUpMode", self.queue_modes[1]),
            auto_compaction=bool(compaction.enabled),
            auto_retry=stored.get(
                "autoRetry", True if driver is None else driver.retry_policy.enabled
            ),
        )


async def _write_settings(tx: AsyncTx, fields: Tree) -> None:
    (await tx.doc(SETTINGS)).update(fields)


def _over(held: Start | None, start: Start) -> Start:
    """``start`` over a start ``held`` for an import's seeding admission,
    field by field."""
    held = held or (None, None)
    return (
        held[0] if start[0] is None else start[0],
        held[1] if start[1] is None else start[1],
    )


__all__ = ["ProductConfiguration"]
