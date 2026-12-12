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
* **Provider requests.** ``before_provider_request`` and
  ``before_provider_headers`` run as the ``beforeProviderRequest``
  generation hook of the ``pipy.hooks`` registry extension (DE22c), before
  every new provider request, a recovered or retried one included. The
  ordinary transform (system prompt, user prompt, monotonic tool narrowing)
  and the header callback change that attempt only: neither is stored, the
  saved request snapshot stays the run's, so recovery runs them again as Pi
  durable runs ``beforeProviderRequest`` again. A tool the transform
  withheld stays unauthorized for the calls that attempt's answer issues,
  as in the ordinary loop: the ``beforeTool`` hook blocks a model-issued
  call to it (:attr:`OrdinaryEvents.withheld`, kept in memory only: a
  crash between the answer's commit and the call's intent authorizes the
  recovered call by the saved request, Pi durable's rule).
* **Session gates.** ``session_before_switch`` (a new or switched session)
  and ``session_before_fork`` (a fork or clone) are asked before the
  replacement is published (:meth:`OrdinaryEvents.allows`); a refusal is the
  ordinary ``extension_refusal`` and writes nothing. ``session_before_compact``
  runs as the ``beforeCompact`` compaction hook: a refusal declines the
  compaction (manual and automatic, ``trigger`` ``manual`` or ``auto``); the
  decline is kept by the compaction task's commit and a crash before it
  asks again (Pi ``HookRunner``).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipy_harness.native.agent.events import AgentEvent
    from pipy_harness.native.durable.registry import Hook
    from pipy_harness.native.extensions.contracts import _ExtensionRuntime
    from pipy_harness.native.models import ProviderRequest
    from pipy_harness.ordinary_hooks import HookContext

# The ordinary transition reasons (``session_transition._REASONS``).
REASONS: Mapping[str, str] = {
    "new": "new",
    "switch": "resume",
    "fork": "fork",
    "clone": "fork",
}


@dataclass
class OrdinaryEvents:
    """The lifecycle, provider and session-gate hooks of one durable route."""

    runtime: _ExtensionRuntime
    context: HookContext
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _started: bool = False
    _closed: bool = False
    # The tools the latest transformed attempt withheld (its answer's calls
    # to them are blocked).
    withheld: frozenset[str] = frozenset()

    # -- lifecycle observers ---------------------------------------------------

    def _fire(
        self,
        name: str,
        *,
        reason: str | None = None,
        previous: Path | None = None,
        target: Path | None = None,
    ) -> None:
        from pipy_harness.native.extension_hooks import dispatch_lifecycle_hooks
        from pipy_harness.native.extension_types import LifecycleEvent

        hooks = self.runtime.lifecycle_hooks.get(name)
        if not hooks:
            return
        context = self.context
        dispatch_lifecycle_hooks(
            hooks,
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
        self._fire("session_start", reason=reason, previous=previous)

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
            hooks,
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
        """The ``pipy.generation`` and ``pi.compaction`` hooks of the
        ``pipy.hooks`` extension (empty when no such hook is registered)."""
        from pipy_harness.native.durable.registry import Hook

        runtime = self.runtime
        hooks: list[Hook] = []
        if (
            runtime.before_provider_request_hooks
            or runtime.before_provider_headers_hooks
        ):
            hooks.append(
                Hook("pi.generation", {"beforeProviderRequest": self._before_request})
            )
        if runtime.session_before_compact_hooks:
            hooks.append(Hook("pi.compaction", {"beforeCompact": self._before_compact}))
        return hooks

    async def _before_request(
        self, value: Mapping[str, Any], _api: object, _context: object
    ) -> dict[str, Any] | None:
        request = value["payload"]
        return await asyncio.to_thread(self._transform, request)

    def _transform(self, request: ProviderRequest) -> dict[str, Any] | None:
        """The ordinary ``before_provider_request`` transform and the
        ``before_provider_headers`` callback of one attempt."""
        runtime = self.runtime
        changed = request
        if runtime.before_provider_request_hooks:
            changed = self._request(request)
            offered = {tool.name for tool in changed.available_tools}
            self.withheld = frozenset(
                tool.name
                for tool in request.available_tools
                if tool.name not in offered
            )
        if runtime.before_provider_headers_hooks:
            changed = replace(changed, provider_header_callback=self._headers)
        if changed is request:
            return None
        return {"payload": changed}

    def _request(self, request: ProviderRequest) -> ProviderRequest:
        from pipy_harness.native.agent.content import ProductContent
        from pipy_harness.native.agent.messages import AgentUserMessage
        from pipy_harness.native.agent.request import snapshot_provider_request
        from pipy_harness.native.agent_request import _MonotonicToolHookPolicy
        from pipy_harness.native.extension_hooks import (
            dispatch_before_provider_request_hooks,
        )

        # The ordinary event's user prompt is the run's accepted input: the
        # request's own prompt, else its last user message (a durable request
        # carries its input in the history), which a rewrite replaces.
        index = next(
            (
                position
                for position in range(len(request.messages) - 1, -1, -1)
                if type(request.messages[position]) is AgentUserMessage
            ),
            None,
        )
        prompt = request.user_prompt
        if not prompt and index is not None:
            prompt = request.messages[index].content.value
        shown = replace(request, user_prompt=prompt)
        policy = _MonotonicToolHookPolicy(request.available_tools)
        context = self.context
        transform = dispatch_before_provider_request_hooks(
            tuple(
                policy.guard(hook)
                for hook in self.runtime.before_provider_request_hooks
            ),
            shown,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        system = transform.system_prompt
        user = transform.user_prompt
        tools = transform.available_tools
        if (
            system == request.system_prompt
            and (user is None or user == prompt)
            and tools is None
        ):
            return request
        messages = None
        user_prompt = None
        # A rewrite with no user message to carry it changes nothing sent.
        if user is not None and user != prompt and index is not None:
            listed = list(request.messages)
            listed[index] = replace(listed[index], content=ProductContent(user))
            messages = tuple(listed)
            if request.user_prompt:
                user_prompt = user
        return snapshot_provider_request(
            request,
            system_prompt=system,
            user_prompt=user_prompt,
            messages=messages,
            available_tool_names=tools,
        ).request

    def _headers(self, headers: Any) -> None:
        from pipy_harness.native.extension_hooks import (
            dispatch_before_provider_headers_hooks,
        )

        context = self.context
        dispatch_before_provider_headers_hooks(
            self.runtime.before_provider_headers_hooks,
            headers,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )

    async def _before_compact(
        self, compaction: Mapping[str, Any], _api: object, _context: object
    ) -> dict[str, Any] | None:
        from pipy_harness.native.extension_hooks import dispatch_session_before_hooks

        trigger = "manual" if compaction.get("reason") == "manual" else "auto"
        context = self.context

        def ask() -> Any:
            return dispatch_session_before_hooks(
                self.runtime.session_before_compact_hooks,
                operation="compact",
                cwd=context.cwd,
                has_ui=False,
                trigger=trigger,
                notify_sink=context.sink,
                flags=context.flags,
                project_trusted=context.project_trusted,
            )

        decision = await asyncio.to_thread(ask)
        if decision.allow:
            return None
        context.notify(
            "pipy: compact blocked by extension: "
            f"{decision.reason or 'blocked by extension'}"
        )
        return {"decline": True}


Observe = Callable[["AgentEvent"], None]

__all__ = ["REASONS", "Observe", "OrdinaryEvents"]
