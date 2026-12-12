"""Extension hooks and commands on the ordinary durable routes (DE44v).

The ordinary routes under the durable policy (print, JSON, RPC, the SDK and
the terminal) bind the extension parts the ordinary loop runs around a
prompt and a tool call, with the ordinary meaning:

* ``tool_call`` hooks run as the durable ``beforeTool`` hook of a
  ``pipy.hooks`` registry extension (DE22b, Pi durable 1.5.0 ``tool.ts``):
  after the arguments are validated and before the call's intent commits,
  with the ordinary ``ToolCallEvent`` (its ``input`` changed in place
  replaces the arguments, a ``ToolBlock`` blocks the call, a raising hook
  blocks it as the ordinary loop does). The intent stores the arguments the
  hooks left, the blocked result its receipt.
* ``tool_result`` hooks run as its ``afterTool`` hook on a result the tool
  returned (or an abort wrote), never on one the Harness wrote instead of
  running the tool (blocked, invalid arguments, unavailable, interrupted
  after a crash), as the ordinary loop runs them only for a call that
  reached its ``tool_call`` hooks and settled; the transformed result is
  what the receipt stores.
* ``input`` hooks run at the prompt boundary, before admission: the text
  they leave is the input admitted and stored, and a handled prompt admits
  nothing.
* An extension command a prompt names (``/name args``) runs as the
  ordinary prompt mode runs it, before the ``input`` hooks; it starts no
  run and writes nothing.

Replay (decision, Pi durable as the reference): a hook's result is never
stored on its own. It is kept by the commit that consumes it (the intent,
the receipt, the admission), and a crash before that commit runs the hooks
of that boundary again when the run is recovered, as Pi durable's
``HookRunner`` does; after it the stored value is replayed and the hooks do
not run again for it. ``input`` hooks run before the admission commit, so a
crash before it leaves no input to recover: the client sends the prompt
again and the hooks see it again, as in the ordinary loop.

DE44z binds the other events (``ordinary_events``):

* The lifecycle observers ``agent_start``, ``turn_start``, ``turn_end``,
  ``agent_end`` and ``agent_settled`` run on each event the route's
  committed projection delivers (``observe``), ``session_start`` and
  ``session_shutdown`` when the route's lifetime opens and closes and
  around a session transition (``start``, ``shutdown``).
* ``before_provider_request`` and ``before_provider_headers`` run as the
  ``beforeProviderRequest`` generation hook (DE22c) before every provider
  request, a recovered or retried one included: the transform and the
  header callback change that attempt only and are never stored, as Pi
  durable's ``beforeProviderRequest``.
* ``session_before_switch`` and ``session_before_fork`` gate a transition
  (``allows``); ``session_before_compact`` runs as the ``beforeCompact``
  compaction hook, a refusal declines the compaction.
* ``user_bash`` and ``session_before_tree`` bind with nothing to run: no
  durable route runs a shell line or navigates the tree (the terminal
  refuses both before any hook would run).

``before_agent_start`` and ``mcp_servers_change`` still refuse
``extension_hooks`` by name before any store write (DE44z limits).

The hooks and commands get the context the durable route gives extension
tools (DE44l): the workspace, the extension flags, the project trust, no UI
(``has_ui`` false) and ``ctx.ui.notify`` on the route's notice line.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
    from pipy_harness.native.agent.messages import AgentToolResultMessage
    from pipy_harness.native.durable.hooks import ToolHookCall
    from pipy_harness.native.durable.registry import Extension
    from pipy_harness.native.extensions.contracts import _ExtensionRuntime
    from pipy_harness.ordinary_events import OrdinaryEvents

HOOKS_EXTENSION = "pipy.hooks"


@dataclass(frozen=True, slots=True)
class HookContext:
    """What a hook or command of a durable ordinary route is given."""

    cwd: str
    notify: Callable[[str], None]
    flags: Mapping[str, object] = field(default_factory=dict)
    project_trusted: bool = False

    def sink(self, _level: str, text: str) -> None:
        self.notify(text)


def unbound_events(runtime: _ExtensionRuntime) -> list[str]:
    """The events an activated extension registered hooks for that the
    durable routes do not run, in a stable order (DE44z: only
    ``before_agent_start`` and ``mcp_servers_change``)."""
    from pipy_harness.native.extensions.activation import (
        EVENT_BEFORE_AGENT_START,
        EVENT_MCP_SERVERS_CHANGE,
    )

    found = {
        EVENT_BEFORE_AGENT_START: runtime.before_agent_start_hooks,
        EVENT_MCP_SERVERS_CHANGE: runtime.lifecycle_hooks.get(
            EVENT_MCP_SERVERS_CHANGE, ()
        ),
    }
    return sorted(name for name, hooks in found.items() if hooks)


@dataclass
class OrdinaryHooks:
    """The bound hooks and commands of one durable ordinary route."""

    runtime: _ExtensionRuntime
    context: HookContext
    # The other events (DE44z): lifecycle, provider and session gates.
    events: OrdinaryEvents = field(init=False)

    def __post_init__(self) -> None:
        from pipy_harness.ordinary_events import OrdinaryEvents

        self.events = OrdinaryEvents(self.runtime, self.context)

    # -- tool hooks (registry extension) ------------------------------------

    def tool_extension(self) -> Extension[Any] | None:
        """The ``pipy.hooks`` registry extension with the ``tool_call`` and
        ``tool_result`` hooks and the generation and compaction hooks
        (``ordinary_events``), ``None`` without any."""
        from pipy_harness.native.durable.registry import Extension, Hook

        handlers: dict[str, Callable[..., Any]] = {}
        # ``before_provider_request`` may withhold a tool: its calls are
        # blocked here (DE44z).
        if self.runtime.tool_call_hooks or self.runtime.before_provider_request_hooks:
            handlers["beforeTool"] = self._before_tool
        if self.runtime.tool_result_hooks:
            handlers["afterTool"] = self._after_tool
        hooks = [Hook("pi.tool", handlers)] if handlers else []
        hooks.extend(self.events.registry_hooks())
        if not hooks:
            return None
        return Extension(HOOKS_EXTENSION, hooks=tuple(hooks))

    def needs_agent(self) -> bool:
        """Whether a hook runs on every request or compaction, so the
        session needs an agent although no tool can be called."""
        return bool(self.events.registry_hooks())

    async def _before_tool(
        self, call: ToolHookCall, _api: object, _context: object
    ) -> dict[str, Any] | None:
        from pipy_harness.native.extension_hooks import dispatch_tool_call_hooks

        # The ordinary loop refuses a call its request did not authorize
        # before any ``tool_call`` hook (``AgentToolPolicyAction.UNAUTHORIZED``).
        if call.parent is None and call.name in self.events.withheld:
            return {"block": f"Tool {call.name} is not available"}
        if type(call.arguments) is not dict or not self.runtime.tool_call_hooks:
            return None
        arguments: dict[str, object] = copy.deepcopy(call.arguments)
        context = self.context
        block = await asyncio.to_thread(
            dispatch_tool_call_hooks,
            self.runtime.tool_call_hooks,
            tool_name=call.name,
            tool_input=arguments,
            tool_call_id=call.id,
            parent_tool_call_id=None if call.parent is None else call.parent.call_id,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        if block is not None:
            return {"block": str(block.reason)}
        # Always the hooks' arguments: an edit Python equality cannot see
        # (``1`` to ``True``) still reaches the validator and the intent.
        return {"arguments": arguments}

    async def _after_tool(
        self,
        call: ToolHookCall,
        result: AgentToolResultMessage,
        _api: object,
        _context: object,
    ) -> AgentToolResultTransform | None:
        from pipy_harness.native.agent.content import ProductContent
        from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
        from pipy_harness.native.extension_hooks import dispatch_tool_result_hooks

        # The ordinary loop runs ``tool_result`` hooks on a result the tool
        # returned and on the abort of a call its ``tool_call`` hooks let
        # run (its intent committed), never on one the Harness wrote instead.
        if call.code is not None and not (call.code == "aborted" and call.started):
            return None
        context = self.context
        arguments = call.arguments if type(call.arguments) is dict else {}
        transformed = await asyncio.to_thread(
            dispatch_tool_result_hooks,
            self.runtime.tool_result_hooks,
            tool_name=call.name,
            content=result.content.value,
            is_error=result.is_error,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
            structured_content=result.structured_content,
            tool_call_id=call.id,
            parent_tool_call_id=None if call.parent is None else call.parent.call_id,
            tool_input=arguments,
            details=result.details,
            nested_call_evidence=result.nested_call_evidence,
            blocks=result.blocks,
            usage=result.usage,
        )
        if transformed is None:
            return None
        assert transformed.content is not None and transformed.blocks is not None
        return AgentToolResultTransform(
            ProductContent(transformed.content),
            transformed.structured_content,
            blocks=transformed.blocks,
            is_error=transformed.is_error,
            details=transformed.details,
            usage=transformed.usage,
        )

    # -- prompt mode: commands and ``input`` hooks ---------------------------

    def command(self, text: str) -> str | None:
        """The extension command ``text`` names, or ``None``."""
        if not text.startswith("/"):
            return None
        name = text[1:].partition(" ")[0]
        return name if name in self.runtime.commands else None

    def run_command(self, text: str) -> CommandOutcome:
        """Run the extension command ``text`` names (``command`` found it),
        as the ordinary prompt mode runs it: no run, nothing stored."""
        from pipy_harness.native.extensions.dispatch import dispatch_extension_command

        context = self.context
        dispatched = dispatch_extension_command(
            text,
            self.runtime.commands,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        assert dispatched is not None
        self._drop_queued(f"extension command /{dispatched.name}")
        if dispatched.ran:
            return CommandOutcome(dispatched.name, None, None)
        error = (
            dispatched.message
            if dispatched.message is not None
            else dispatched.error or ""
        )
        return CommandOutcome(dispatched.name, error, dispatched.error or error)

    def _drop_queued(self, after: str) -> None:
        """Drop the messages waiting in the extensions' outboxes
        (``send_user_message``, ``send_message``) with a notice: the durable
        route has no queue for them, so they never wait unseen. Everything
        waiting is dropped, not only what this command or hook queued: RPC
        runs commands concurrently and the outboxes are shared, so a message
        cannot be attributed; nothing else reads them on a durable route.
        Each message is taken with one atomic ``pop`` and counted by the
        caller that took it, without a lock: a message's finalizer is
        extension code and may wait for another command's drop."""
        count = 0
        for queue in (self.runtime.outbox, self.runtime.custom_outbox):
            while True:
                try:
                    queue.pop(0)
                except IndexError:
                    break
                count += 1
        if count:
            self.context.notify(
                f"{after}: {count} queued message(s) dropped (a durable "
                "session does not deliver them)"
            )

    def has_input_hooks(self) -> bool:
        return bool(self.runtime.input_hooks)

    def input(self, text: str) -> str | None:
        """The text the ``input`` hooks leave, ``None`` when one handled it
        (Pi ``emitInput``)."""
        from pipy_harness.native.extension_hooks import dispatch_input_hooks

        if not self.runtime.input_hooks:
            return text
        context = self.context
        hooked = dispatch_input_hooks(
            self.runtime.input_hooks,
            text,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        self._drop_queued("input hooks")
        return hooked

    def listed(self) -> list[dict[str, Any]]:
        """The extension commands as RPC ``get_commands`` lists them."""
        listed: list[dict[str, Any]] = []
        for name, command in self.runtime.commands.items():
            entry: dict[str, Any] = {"name": name}
            if command.description:
                entry["description"] = command.description
            entry["source"] = "extension"
            if command.extension:
                entry["sourceInfo"] = {"path": command.extension}
            listed.append(entry)
        return listed


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """An extension command a prompt ran: its name and, when it failed,
    the error text the ordinary prompt mode reports (``report``) and the
    bounded one a typed command's notice shows (``safe``)."""

    name: str
    error: str | None
    safe: str | None

    def report(self) -> str | None:
        """Pi's prompt-mode extension error line."""
        if self.error is None:
            return None
        return f"Extension error (command:{self.name}): {self.error}"

    def notice(self) -> str | None:
        """The ordinary terminal's notice for a typed command that failed."""
        if self.safe is None:
            return None
        return f"pipy: extension command /{self.name} failed ({self.safe})"


__all__ = [
    "HOOKS_EXTENSION",
    "CommandOutcome",
    "HookContext",
    "OrdinaryHooks",
    "unbound_events",
]
