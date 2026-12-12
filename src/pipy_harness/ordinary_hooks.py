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

Every other event a hook is registered for (the lifecycle observers
``session_start``, ``turn_start``, ``agent_end``, ..., ``before_agent_start``,
``before_provider_request``, ``before_provider_headers``, ``user_bash``, the
``session_before_*`` decisions and ``mcp_servers_change``) refuses
``extension_hooks`` by name before any store write.

The hooks and commands get the context the durable route gives extension
tools (DE44l): the workspace, the extension flags, the project trust, no UI
(``has_ui`` false) and ``ctx.ui.notify`` on the route's notice line.
"""

from __future__ import annotations

import asyncio
import copy
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
    from pipy_harness.native.agent.messages import AgentToolResultMessage
    from pipy_harness.native.durable.hooks import ToolHookCall
    from pipy_harness.native.durable.registry import Extension
    from pipy_harness.native.extensions.contracts import _ExtensionRuntime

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
    durable routes do not run, in a stable order."""
    from pipy_harness.native.extensions.activation import (
        EVENT_BEFORE_AGENT_START,
        EVENT_BEFORE_PROVIDER_HEADERS,
        EVENT_BEFORE_PROVIDER_REQUEST,
        EVENT_SESSION_BEFORE_COMPACT,
        EVENT_SESSION_BEFORE_FORK,
        EVENT_SESSION_BEFORE_SWITCH,
        EVENT_SESSION_BEFORE_TREE,
        EVENT_USER_BASH,
    )

    found = {
        EVENT_BEFORE_AGENT_START: runtime.before_agent_start_hooks,
        EVENT_USER_BASH: runtime.user_bash_hooks,
        EVENT_BEFORE_PROVIDER_HEADERS: runtime.before_provider_headers_hooks,
        EVENT_BEFORE_PROVIDER_REQUEST: runtime.before_provider_request_hooks,
        EVENT_SESSION_BEFORE_SWITCH: runtime.session_before_switch_hooks,
        EVENT_SESSION_BEFORE_FORK: runtime.session_before_fork_hooks,
        EVENT_SESSION_BEFORE_COMPACT: runtime.session_before_compact_hooks,
        EVENT_SESSION_BEFORE_TREE: runtime.session_before_tree_hooks,
        **runtime.lifecycle_hooks,
    }
    return sorted(name for name, hooks in found.items() if hooks)


@dataclass
class OrdinaryHooks:
    """The bound hooks and commands of one durable ordinary route."""

    runtime: _ExtensionRuntime
    context: HookContext
    # Guards counting and removing the outboxes' messages (``_drop_queued``).
    _drop: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # -- tool hooks (registry extension) ------------------------------------

    def tool_extension(self) -> Extension[Any] | None:
        """The ``pipy.hooks`` registry extension with the ``tool_call`` and
        ``tool_result`` hooks, ``None`` without either."""
        from pipy_harness.native.durable.registry import Extension, Hook

        handlers: dict[str, Callable[..., Any]] = {}
        if self.runtime.tool_call_hooks:
            handlers["beforeTool"] = self._before_tool
        if self.runtime.tool_result_hooks:
            handlers["afterTool"] = self._after_tool
        if not handlers:
            return None
        return Extension(HOOKS_EXTENSION, hooks=(Hook("pi.tool", handlers),))

    async def _before_tool(
        self, call: ToolHookCall, _api: object, _context: object
    ) -> dict[str, Any] | None:
        from pipy_harness.native.extension_hooks import dispatch_tool_call_hooks

        if type(call.arguments) is not dict:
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
        Only what was counted is removed (a message appended meanwhile stays
        for the next drop); the lock covers the count and the removal and
        never runs extension code (the removed messages are released after
        it)."""
        user, custom = self.runtime.outbox, self.runtime.custom_outbox
        with self._drop:
            dropped = user[: len(user)], custom[: len(custom)]
            del user[: len(dropped[0])]
            del custom[: len(dropped[1])]
        count = len(dropped[0]) + len(dropped[1])
        # Released after the lock: a message's finalizer is extension code.
        del dropped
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
