"""The other extension hook events on the ordinary durable routes (DE44z).

DE44v binds ``tool_call``, ``tool_result`` and ``input`` hooks and the
extension commands (``ordinary_hooks``). This module binds the events the
ordinary loop fires around them, with the ordinary meaning, where a durable
route has the same moment:

* **Lifecycle observers.** ``agent_start``, ``turn_start``, ``turn_end``,
  ``agent_end`` and ``agent_settled`` run on the ``AgentRunStarted``,
  ``TurnStarted``, ``TurnCompleted``, ``AgentRunCompleted`` and
  ``AgentRunSettled`` events the route's committed projection delivers
  (:meth:`OrdinaryEvents.observe`), after the route has written the event,
  as the ordinary emitter runs them after its sink. ``session_start``
  (``startup``) runs once when the route's lifetime opens, before its first
  prompt's commands and hooks (:meth:`OrdinaryEvents.start`);
  ``session_shutdown`` (``quit``) when the bound catalog closes, after the
  store (:meth:`OrdinaryEvents.shutdown`). A transition (new, switch, fork,
  clone) runs ``session_shutdown`` naming the session that follows, then
  ``session_start`` naming the one before, with the ordinary reasons
  (:meth:`OrdinaryEvents.transition`). Observers change nothing that is
  sent or stored; their return values are ignored, a raising one is
  skipped (``dispatch_lifecycle_hooks``).
* **Session gates.** ``session_before_switch`` (a new or switched session)
  and ``session_before_fork`` (a fork or clone) are asked before the
  replacement is published (:meth:`OrdinaryEvents.allows`); a refusal is the
  ordinary ``extension_refusal`` and writes nothing. ``session_before_compact``
  runs as the ``beforeCompact`` compaction hook: a refusal declines the
  compaction (manual and automatic, ``trigger`` ``manual`` or ``auto``); the
  decline is kept by the compaction task's commit and a crash before it
  asks again (Pi ``HookRunner``).

* **MCP registrations.** ``mcp_servers_change`` (DE44zc) runs once per
  change of the extensions' MCP registrations, with the registrations after
  it, where the ordinary session takes the changes: after ``session_start``
  (the changes its handlers made) and before each prompt that starts a run
  (the ordinary turn start, :meth:`OrdinaryEvents.servers_changed`), after
  that prompt's ``before_agent_start`` hooks and after a transition's
  ``session_start``; a change a tool makes during a run fires before the
  next such prompt (the ordinary session takes it before its next provider
  turn). Messages the handlers queue drop with the DE44v notice. It is
  bound only beside no built-in MCP (``ordinary_catalog``): then, as in the
  ordinary session, only the handler connects what extensions register.

``before_provider_request`` and ``before_provider_headers`` bind since
DE44ze (``ordinary_hooks``): the request hooks run in the generation's
prepare and their result is the saved request, the tools they withhold are
stored with it for the answer's calls and nested calls, and the header
hooks run per HTTP request, the compaction's summary request included
(``native.durable.generation_request``).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipy_harness.native.agent.events import AgentEvent
    from pipy_harness.native.durable.registry import Hook
    from pipy_harness.native.extensions.contracts import _ExtensionRuntime
    from pipy_harness.ordinary_hooks import HookContext
    from pipy_harness.ordinary_messages import NextTurnMessages

# The ordinary transition reasons (``session_transition._REASONS``).
REASONS: Mapping[str, str] = {
    "new": "new",
    "switch": "resume",
    "fork": "fork",
    "clone": "fork",
}


@dataclass
class OrdinaryEvents:
    """The lifecycle and session-gate hooks of one durable route."""

    runtime: _ExtensionRuntime
    context: HookContext
    # The route's next-turn custom messages (DE44zf), ``None`` for none.
    messages: NextTurnMessages | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _started: bool = False
    _closed: bool = False
    # Serializes taking and firing MCP registration changes (DE44zc).
    _changes: threading.Lock = field(default_factory=threading.Lock)

    # -- lifecycle observers ---------------------------------------------------

    def _fire(
        self,
        name: str,
        *,
        reason: str | None = None,
        previous: Path | None = None,
        target: Path | None = None,
    ) -> None:
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import dispatch_lifecycle_hooks
        from pipy_harness.native.extension_types import LifecycleEvent

        hooks = self.runtime.lifecycle_hooks.get(name)
        if not hooks:
            return
        context = self.context
        dispatch_lifecycle_hooks(
            contained_hooks(hooks),
            LifecycleEvent(
                name=name,
                reason=reason,
                previous_session_file=None if previous is None else str(previous),
                target_session_file=None if target is None else str(target),
            ),
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )

    def start(self) -> None:
        """``session_start`` (``startup``), once per route lifetime."""
        with self._lock:
            if self._started:
                return
            self._started = True
        self._fire("session_start", reason="startup")
        self.servers_changed()

    # -- MCP registrations (DE44zc) ----------------------------------------------

    def handles_servers_change(self) -> bool:
        return bool(self.runtime.lifecycle_hooks.get("mcp_servers_change"))

    def servers_changed(self) -> None:
        """One ``mcp_servers_change`` per change of the registrations since
        the last look, oldest first (``mcp_session._apply_registrations``);
        a handler that registers a server causes another event, fired the
        next time."""
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import dispatch_lifecycle_hooks
        from pipy_harness.native.extension_types import McpServersChangeEvent
        from pipy_harness.ordinary_messages import route_queued

        hooks = self.runtime.lifecycle_hooks.get("mcp_servers_change")
        if not hooks:
            return
        context = self.context
        with self._changes:
            changes = self.runtime.mcp_servers.take_changes()
            for change in changes:
                dispatch_lifecycle_hooks(
                    contained_hooks(hooks),
                    McpServersChangeEvent(servers=tuple(change)),
                    cwd=context.cwd,
                    has_ui=False,
                    notify_sink=context.sink,
                    flags=context.flags,
                    project_trusted=context.project_trusted,
                )
        if changes:
            route_queued(
                self.runtime,
                context.notify,
                "mcp_servers_change hooks",
                self.messages,
            )

    def shutdown(self) -> None:
        """``session_shutdown`` (``quit``), once, after a ``start``."""
        with self._lock:
            if not self._started or self._closed:
                return
            self._closed = True
        self._fire("session_shutdown", reason="quit")

    def transition(
        self, operation: str, previous: Path | None, target: Path | None
    ) -> None:
        """A transition that completed: ``session_shutdown`` naming the
        session that follows, then ``session_start`` naming the one before."""
        reason = REASONS[operation]
        self._fire("session_shutdown", reason=reason, target=target)
        if self.messages is not None:
            # What the outgoing session's extensions sent stays with it: the
            # ordinary transition delivers it there, then clears the queued
            # next-turn context (DE44zf).
            from pipy_harness.ordinary_messages import route_queued

            route_queued(
                self.runtime,
                self.context.notify,
                "session_shutdown hooks",
                self.messages,
            )
            self.messages.clear()
        if self.handles_servers_change():
            # As the ordinary replacement's runtime loads the extensions
            # again (``reset_live_registrations``): the outgoing session's
            # registrations and their changes not yet fired are gone. Only
            # with a handler: the route then has no built-in MCP manager
            # (``ordinary_catalog``) whose servers follow the registry.
            with self._changes:
                self.runtime.mcp_servers.reset()
        self._fire("session_start", reason=reason, previous=previous)
        self.servers_changed()

    def observe(self, event: AgentEvent) -> None:
        """The observers of one delivered agent event."""
        from pipy_harness.native.agent.events import (
            AgentRunCompleted,
            AgentRunSettled,
            AgentRunStarted,
            TurnCompleted,
            TurnStarted,
        )

        name = {
            AgentRunStarted: "agent_start",
            TurnStarted: "turn_start",
            TurnCompleted: "turn_end",
            AgentRunCompleted: "agent_end",
            AgentRunSettled: "agent_settled",
        }.get(type(event))
        if name is not None:
            self._fire(name)

    def observes(self) -> bool:
        """Whether a lifecycle observer of a delivered event is registered."""
        return any(
            self.runtime.lifecycle_hooks.get(name)
            for name in (
                "agent_start",
                "turn_start",
                "turn_end",
                "agent_end",
                "agent_settled",
            )
        )

    # -- session gates ---------------------------------------------------------

    def allows(self, operation: str, target: str | None) -> bool:
        """Whether the ``session_before_switch`` (``new``, ``switch``) or
        ``session_before_fork`` (``fork``, ``clone``) hooks allow a
        transition; a refusal is reported as the ordinary terminal does."""
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import dispatch_session_before_hooks

        fork = operation in ("fork", "clone")
        hooks = (
            self.runtime.session_before_fork_hooks
            if fork
            else self.runtime.session_before_switch_hooks
        )
        if not hooks:
            return True
        family = "fork" if fork else "switch"
        context = self.context
        decision = dispatch_session_before_hooks(
            contained_hooks(hooks),
            operation=family,
            cwd=context.cwd,
            has_ui=False,
            target=target,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        if decision.allow:
            return True
        context.notify(
            f"pipy: {family} blocked by extension: "
            f"{decision.reason or 'blocked by extension'}"
        )
        return False

    # -- registry hooks ----------------------------------------------------------

    def registry_hooks(self) -> list[Hook]:
        """The ``pi.compaction`` hook of the ``pipy.hooks`` extension (empty
        when no ``session_before_compact`` hook is registered)."""
        from pipy_harness.native.durable.registry import Hook

        if not self.runtime.session_before_compact_hooks:
            return []
        return [Hook("pi.compaction", {"beforeCompact": self._before_compact})]

    async def _before_compact(
        self, compaction: Mapping[str, Any], _api: object, _context: object
    ) -> dict[str, Any] | None:
        from pipy_harness.native.durable.generation_transport import (
            contained_hooks,
            host_thread,
        )
        from pipy_harness.native.extension_hooks import dispatch_session_before_hooks

        trigger = "manual" if compaction.get("reason") == "manual" else "auto"
        context = self.context

        def ask() -> Any:
            return dispatch_session_before_hooks(
                contained_hooks(self.runtime.session_before_compact_hooks),
                operation="compact",
                cwd=context.cwd,
                has_ui=False,
                trigger=trigger,
                notify_sink=context.sink,
                flags=context.flags,
                project_trusted=context.project_trusted,
            )

        decision = await host_thread(ask)
        if decision.allow:
            return None
        context.notify(
            "pipy: compact blocked by extension: "
            f"{decision.reason or 'blocked by extension'}"
        )
        return {"decline": True}


Observe = Callable[["AgentEvent"], None]

__all__ = ["REASONS", "Observe", "OrdinaryEvents"]
