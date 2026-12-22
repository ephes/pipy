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
* ``session_before_switch`` and ``session_before_fork`` gate a transition
  (``allows``); ``session_before_compact`` runs as the ``beforeCompact``
  compaction hook, a refusal declines the compaction.
* ``user_bash`` runs on the terminal's ``!`` and ``!!`` lines (DE44zl,
  :meth:`OrdinaryHooks.user_bash`) before the command, as the ordinary
  loop runs it; ``session_before_tree`` binds with nothing to run: no
  durable route navigates the tree.

DE44zc binds ``before_agent_start`` (:meth:`OrdinaryHooks.before_run`):
the hooks run once for each prompt that starts a run, before its
admission, over the template's prompt and its sections; the prompt they
leave is the run's system record, which the admission stores with the run
(a boundary's or a continue's run keeps it), so recovery and a reopen send
it again and never run the hooks for it again. ``mcp_servers_change`` runs
where the ordinary session fires it: after ``session_start`` and before
each such prompt, once per change of the extensions' MCP registrations
(``ordinary_events``).

DE44ze binds ``before_provider_request`` and ``before_provider_headers``
(``generation_request``): the request hooks run once per provider request
in the generation's prepare (the ordinary dispatch
``prepare_provider_request``, :meth:`OrdinaryHooks._prepare_request`), and
the request they leave is the snapshot the prepare saves, so a committed
request never runs them again; the header hooks run per HTTP request
through the request's header callback, the compaction's summary request
included, and are never stored. Both need the agent the built-in extension
binds (tools or prompt sections); without one they refuse
``extension_hooks`` by name before any store write.

The hooks and commands get the context the durable route gives extension
tools (DE44l): the workspace, the extension flags, the project trust, no UI
(``has_ui`` false) and ``ctx.ui.notify`` on the route's notice line.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pipy_harness.exit_signals import TerminationExit

if TYPE_CHECKING:
    from pipy_harness.native.agent.loop_policy import (
        AgentProviderRequestPolicyInput,
        AgentToolResultTransform,
    )
    from pipy_harness.native.agent.messages import (
        AgentToolResultMessage,
        AgentUserMessage,
    )
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
    from pipy_harness.native.durable.hooks import ToolHookCall
    from pipy_harness.native.durable.registry import Extension, Hook
    from pipy_harness.native.extension_types import UserBashDispatch
    from pipy_harness.native.extensions.contracts import _ExtensionRuntime
    from pipy_harness.native.session_tree import NativeSessionTree
    from pipy_harness.ordinary_events import OrdinaryEvents
    from pipy_harness.ordinary_messages import NextTurnMessages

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


def provider_events(runtime: _ExtensionRuntime) -> list[str]:
    """The provider-request events an activated extension registered hooks
    for, in a stable order: they run only with an agent (DE44ze)."""
    from pipy_harness.native.extensions.activation import (
        EVENT_BEFORE_PROVIDER_HEADERS,
        EVENT_BEFORE_PROVIDER_REQUEST,
    )

    found = {
        EVENT_BEFORE_PROVIDER_HEADERS: runtime.before_provider_headers_hooks,
        EVENT_BEFORE_PROVIDER_REQUEST: runtime.before_provider_request_hooks,
    }
    return sorted(name for name, hooks in found.items() if hooks)


@dataclass
class OrdinaryHooks:
    """The bound hooks and commands of one durable ordinary route."""

    runtime: _ExtensionRuntime
    context: HookContext
    # The other events (DE44z): lifecycle, provider and session gates.
    events: OrdinaryEvents = field(init=False)
    # The next-turn custom messages waiting for a run (DE44zf).
    messages: NextTurnMessages = field(init=False)
    # The route's committed session as a detached native tree, for a
    # command's ``ctx.session_manager`` and ``ctx.conversation``; ``None``
    # until the route has a session (the views are then empty).
    read_session: Callable[[], NativeSessionTree] | None = field(
        default=None, init=False
    )

    def __post_init__(self) -> None:
        from pipy_harness.ordinary_events import OrdinaryEvents
        from pipy_harness.ordinary_messages import NextTurnMessages

        self.messages = NextTurnMessages(self.runtime, self.context.notify)
        self.messages.prepare = self._prepare_prompt
        self.events = OrdinaryEvents(self.runtime, self.context, self.messages)

    def _prepare_prompt(self, text: str) -> tuple[AgentUserMessage, str | None] | None:
        """A queued extension input's text as the ordinary loop takes one
        (DE44zg, DE44zi: prompts and custom messages alike,
        ``CodingAcceptedInputPreparer``): its ``input`` hooks, then the
        ``@path`` and ``@image:`` references of their text (their lines on
        the notice line). The message and the provider text of its
        excerpts; ``None`` when a hook handled it or left no text."""
        from pathlib import Path

        from pipy_harness.native.agent.content import ProductContent
        from pipy_harness.native.agent.messages import AgentUserMessage
        from pipy_harness.product_durable import resolve_references

        hooked = self.input(text)
        if hooked is None:
            return None
        admitted = resolve_references(
            hooked, Path(self.context.cwd), self.context.notify
        )
        try:
            message = AgentUserMessage(ProductContent(admitted.text), admitted.images)
        except (TypeError, ValueError):
            return None
        return message, admitted.provider_text

    # -- tool hooks (registry extension) ------------------------------------

    def tool_extension(self) -> Extension[Any] | None:
        """The ``pipy.hooks`` registry extension with the ``tool_call`` and
        ``tool_result`` hooks and the compaction hook (``ordinary_events``),
        ``None`` without any."""
        from pipy_harness.native.durable.registry import Extension, Hook

        handlers: dict[str, Callable[..., Any]] = {}
        if self.runtime.tool_call_hooks:
            handlers["beforeTool"] = self._before_tool
        if self.runtime.tool_result_hooks:
            handlers["afterTool"] = self._after_tool
        hooks = [Hook("pi.tool", handlers)] if handlers else []
        hooks.extend(self.events.registry_hooks())
        hooks.extend(self._provider_hooks())
        if not hooks:
            return None
        return Extension(HOOKS_EXTENSION, hooks=tuple(hooks))

    def needs_agent(self) -> bool:
        """Whether a hook runs on every compaction or provider request, so
        the session needs an agent although no tool can be called."""
        return bool(self.events.registry_hooks() or self._provider_hooks())

    # -- provider requests: ``prepareRequest``, ``providerHeaders`` (DE44ze) --

    def _provider_hooks(self) -> list[Hook]:
        from pipy_harness.native.durable.registry import Hook

        generation: dict[str, Callable[..., Any]] = {}
        if self.runtime.before_provider_request_hooks:
            generation["prepareRequest"] = self._prepare_request
        if self.runtime.before_provider_headers_hooks:
            generation["providerHeaders"] = self._provider_headers
        if not generation:
            return []
        hooks = [Hook("pi.generation", generation)]
        if "providerHeaders" in generation:
            # The summary request is a provider request of its own.
            headers = {"providerHeaders": self._provider_headers}
            hooks.append(Hook("pi.compaction", headers))
        return hooks

    async def _prepare_request(
        self, policy: AgentProviderRequestPolicyInput, _api: object, _context: object
    ) -> AgentProviderRequestSnapshot:
        """The ordinary dispatch over the request the prepare built."""
        from pipy_harness.native.agent_request import (
            NativeProviderRequestHookContext,
            prepare_provider_request,
        )
        from pipy_harness.native.durable.generation_transport import (
            contained_hooks,
            host_thread,
        )

        context = self.context
        prepared = await host_thread(
            prepare_provider_request,
            policy,
            contained_hooks(self.runtime.before_provider_request_hooks),
            NativeProviderRequestHookContext(
                cwd=context.cwd,
                has_ui=False,
                notify_sink=context.sink,
                ui_driver=None,
                model_runtime=None,
                flags=context.flags,
                project_trusted=context.project_trusted,
            ),
        )
        self._drop_queued("before_provider_request hooks")
        return prepared

    def _provider_headers(
        self, _api: object, _context: object
    ) -> Callable[[MutableMapping[str, str | None]], None]:
        """The callback one HTTP request runs (the ordinary
        ``ProviderHeaderRequestSnapshot`` without a session tree)."""
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import (
            dispatch_before_provider_headers_hooks,
        )

        hooks = contained_hooks(self.runtime.before_provider_headers_hooks)
        context = self.context

        def headers(mapping: MutableMapping[str, str | None]) -> None:
            dispatch_before_provider_headers_hooks(
                hooks,
                mapping,
                cwd=context.cwd,
                has_ui=False,
                notify_sink=context.sink,
                flags=context.flags,
                project_trusted=context.project_trusted,
            )

        return headers

    async def _before_tool(
        self, call: ToolHookCall, _api: object, _context: object
    ) -> dict[str, Any] | None:
        from pipy_harness.native.durable.generation_transport import (
            contained_hooks,
            host_thread,
        )
        from pipy_harness.native.extension_hooks import dispatch_tool_call_hooks

        if type(call.arguments) is not dict:
            return None
        arguments: dict[str, object] = copy.deepcopy(call.arguments)
        context = self.context
        block = await host_thread(
            dispatch_tool_call_hooks,
            contained_hooks(self.runtime.tool_call_hooks),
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
        from pipy_harness.native.durable.generation_transport import (
            contained_hooks,
            host_thread,
        )
        from pipy_harness.native.extension_hooks import dispatch_tool_result_hooks

        # The ordinary loop runs ``tool_result`` hooks on a result the tool
        # returned and on the abort of a call its ``tool_call`` hooks let
        # run (its intent committed), never on one the Harness wrote instead.
        if call.code is not None and not (call.code == "aborted" and call.started):
            return None
        context = self.context
        arguments = call.arguments if type(call.arguments) is dict else {}
        transformed = await host_thread(
            dispatch_tool_result_hooks,
            contained_hooks(self.runtime.tool_result_hooks),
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
        as the ordinary prompt mode runs it: no run, nothing stored. Its
        ``sys.exit()`` is a failure: RPC runs it on a thread and must answer."""
        try:
            return self._run_command(text)
        except TerminationExit:
            raise
        except SystemExit as error:
            from pipy_harness.native.durable.generation_transport import exit_text

            name = self.command(text) or ""
            return CommandOutcome(name, exit_text(error), "SystemExit")

    def _run_command(self, text: str) -> CommandOutcome:
        from pipy_harness.native.extension_types import ExtensionCodingSessionControl
        from pipy_harness.native.extensions.dispatch import dispatch_extension_command

        context = self.context
        dispatched = dispatch_extension_command(
            text,
            self.runtime.commands,
            cwd=context.cwd,
            has_ui=False,
            # DE44zg: ``ctx.send_message`` queues as ``api.send_message``
            # does; the drain after the command routes it.
            coding_session=ExtensionCodingSessionControl(
                send_message_fn=self._queue_message,
                # DE44zi: held until the route commits it.
                append_entry_fn=self._append_entry,
                read_session_fn=self.read_session,
            ),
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

    def _queue_message(
        self,
        custom_type: str,
        content: str,
        display: bool,
        options: Mapping[str, object],
        details: object | None = None,
    ) -> None:
        """A command's ``ctx.send_message`` (coerced as ``api.send_message``
        coerces it): queued in the custom outbox, where the drain after the
        command takes it in the order sent. Returns no entry ID: the record
        commits with its admission."""
        from pipy_harness.native.extension_types import QueuedCustomMessage

        self.runtime.custom_outbox.append(
            QueuedCustomMessage(custom_type, content, display, details, options)
        )

    def _append_entry(self, custom_type: str, data: object | None = None) -> None:
        """A command's ``ctx.append_entry`` (DE44zi; the type checked by the
        context): its data made JSON-safe and bounded as the ordinary
        session makes it, held until the route commits it as a display-only
        record once the conversation is idle. Returns no entry ID: the record
        commits after the command. Data a store cannot keep exactly refuses
        by name before any write."""
        from pipy_harness.native.durable.custom_messages import CustomEntryRecord
        from pipy_harness.native.extensions.command_context import (
            ExtensionCapabilityError,
        )
        from pipy_harness.native.extensions.custom_payloads import (
            safe_custom_entry_data,
        )
        from pipy_harness.ordinary_messages import storable_entry

        entry = CustomEntryRecord(custom_type, safe_custom_entry_data(data))
        if not storable_entry(entry):
            raise ExtensionCapabilityError(
                "custom entry data a durable store cannot keep exactly"
            )
        self.messages.hold_entry(entry)

    def _drop_queued(self, after: str) -> None:
        from pipy_harness.ordinary_messages import route_queued

        route_queued(self.runtime, self.context.notify, after, self.messages)

    def has_input_hooks(self) -> bool:
        return bool(self.runtime.input_hooks)

    def intake(self, mark: int | None = None) -> int:
        """Where the route takes a typed prompt (DE44zi,
        ``NextTurnMessages.intake``); the prompt carries it to its
        admission."""
        return self.messages.intake(mark)

    def input(self, text: str) -> str | None:
        """The text the ``input`` hooks leave, ``None`` when one handled it
        (Pi ``emitInput``)."""
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import dispatch_input_hooks

        if not self.runtime.input_hooks:
            return text
        context = self.context
        hooked = dispatch_input_hooks(
            contained_hooks(self.runtime.input_hooks),
            text,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        self._drop_queued("input hooks")
        return hooked

    def user_bash(self, command: str, exclude: bool) -> UserBashDispatch:
        """The ``user_bash`` hooks' decision on a terminal shell line
        (DE44zl, the ordinary ``dispatch_user_bash_hooks``)."""
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import dispatch_user_bash_hooks

        context = self.context
        decision = dispatch_user_bash_hooks(
            contained_hooks(self.runtime.user_bash_hooks),
            command=command,
            exclude_from_context=exclude,
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            flags=context.flags,
            project_trusted=context.project_trusted,
        )
        self._drop_queued("user_bash hooks")
        return decision

    # -- the run's system prompt: ``before_agent_start`` (DE44zc) -------------

    def runs_before_run(self) -> bool:
        """Whether a prompt that starts a run runs extension code first
        (``before_agent_start`` hooks, ``mcp_servers_change`` handlers)."""
        return bool(self.runtime.before_agent_start_hooks) or (
            self.events.handles_servers_change()
        )

    def refuse_mid_convo(self) -> None:
        """``before_agent_start`` with a model that takes mid-conversation
        system messages refuses ``extension_hooks`` (DE44zc): a hook's
        forced prompt makes the ordinary request send no transcript system
        message, the durable agent's ``pi.system`` rows still would."""
        from pipy_harness.product_durable import DurableOrdinaryUnsupported

        if self.runtime.before_agent_start_hooks:
            raise DurableOrdinaryUnsupported(
                "extension_hooks",
                "choose a model without mid-conversation system messages or "
                "disable the extensions that register before_agent_start "
                "hooks (a durable session runs them only for such a model)",
            )

    def before_run(self, prompt: str, mid_convo: bool = False) -> str | None:
        """The system prompt of the run a prompt starts, ``None`` when it
        is ``prompt`` (the template's), as the ordinary loop composes it
        (``loop_step._RunSystemPrompt``): first ``mcp_servers_change`` for
        the registrations changed since the last look (the ordinary turn
        start), then the ``before_agent_start`` hooks, shown ``prompt`` and
        changing the run's own sections (none: the route lists no
        ``mcp_servers`` section beside them, ``ordinary_catalog``); the
        sections they set replace or follow the prompt's
        (``with_custom_sections``), an invalid one is reported and left out,
        and their appended text follows on a line of its own; the changes
        they made fire before the run's request. The caller (the product
        admission) stores the result with the run. ``mid_convo``: the model
        takes mid-conversation system messages (:meth:`refuse_mid_convo`,
        before any hook runs)."""
        from pipy_harness.native.durable.generation_transport import contained_hooks
        from pipy_harness.native.extension_hooks import (
            dispatch_before_agent_start_hooks,
        )
        from pipy_harness.native.system_prompt_sections import (
            render_system_prompt,
            split_custom_sections,
            with_custom_sections,
        )
        from pipy_harness.ordinary_catalog import ordinary_sections

        if mid_convo:
            self.refuse_mid_convo()
        self.events.servers_changed()
        hooks = self.runtime.before_agent_start_hooks
        if not hooks:
            return None
        base = ordinary_sections(prompt)
        custom: dict[str, str] = {}

        def current() -> str:
            return render_system_prompt(
                with_custom_sections(base, split_custom_sections(custom)[0])
            )

        context = self.context
        result = dispatch_before_agent_start_hooks(
            contained_hooks(hooks),
            cwd=context.cwd,
            has_ui=False,
            notify_sink=context.sink,
            system_prompt=prompt,
            flags=context.flags,
            project_trusted=context.project_trusted,
            sections=custom,
            render_system_prompt=current,
        )
        self._drop_queued("before_agent_start hooks")
        # The ordinary turn start takes what the hooks registered.
        self.events.servers_changed()
        valid, invalid = split_custom_sections(custom)
        for name in invalid:
            context.notify(
                f"pipy: ignored invalid system prompt section {name!r} set by a "
                "before_agent_start hook"
            )
        system = render_system_prompt(with_custom_sections(base, valid))
        if result.append_system_prompt:
            system += "\n" + result.append_system_prompt
        return None if system == prompt else system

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
    "provider_events",
]
