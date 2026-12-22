"""The mode-aware context handed to extension command/shortcut handlers.

`CommandContext` is the protocol an extension handler receives: the
workspace root, whether interactive UI is available, the `ui` capability,
read-only `conversation` and `session_manager` views
(`pipy_harness.native.extensions.session_views`), parsed flags, and the
capability-gated verbs (`complete`, `set_model`, `append_entry`, ...).
`_CommandContext` is the concrete per-invocation implementation; every
capability it lacks degrades to `ExtensionCapabilityError` instead of a
crash, so handlers behave predictably in deterministic / non-interactive
dispatches.

Contexts are built by `make_extension_context` in this module and directly by
the hook dispatchers (`pipy_harness.native.extension_hooks`); the public names
are re-exported from `pipy_harness.extensions`.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pipy_harness.native.agent.content import ToolPartialResult
from pipy_harness.native.agent.tool_details import (
    copy_tool_details,
)
from pipy_harness.native.extension_types import (
    ExtensionCodingSessionControl,
    ExtensionModelRuntimeControl,
    ExtensionUi,
    ExtensionUiDriver,
    ToolCallInfo,
    ToolCallOutcome,
    ToolResult,
    is_valid_custom_entry_type,
)
from pipy_harness.native.extension_ui import _CollectingUi
from pipy_harness.native.extensions.custom_payloads import coerce_custom_message
from pipy_harness.native.extensions.session_views import (
    ConversationView,
    SessionManagerView,
    _ConversationView,
    _ReadOnlySessionManagerView,
)
from pipy_harness.native.tools.base import NESTED_CALLS_UNAVAILABLE, NestedToolResult

if TYPE_CHECKING:
    from pipy_harness.native.tools.base import ToolInfo


def make_extension_context(
    cwd: str,
    has_ui: bool,
    notify_sink: "Callable[[str, str], None] | None" = None,
    *,
    coding_session: "ExtensionCodingSessionControl | None" = None,
    model_runtime: "ExtensionModelRuntimeControl | None" = None,
    flags: Mapping[str, object] | None = None,
    ui_driver: "ExtensionUiDriver | None" = None,
    project_trusted: bool = False,
) -> CommandContext:
    """Build a mode-aware context for a tool/command/hook invocation.

    When `notify_sink` is given, `ctx.ui.notify` routes to it (live UI
    output) in addition to recording; otherwise notifications are only
    recorded (deterministic non-interactive behavior). `coding_session`, when
    given, backs the coding-session-facing surface: its `messages` snapshot
    backs `ctx.conversation`, its `session_tree` backs `ctx.session_manager`,
    and its capability callables back `ctx.complete` / `ctx.append_entry` /
    session-name / label / custom-message.
    """

    return _CommandContext(
        cwd,
        _CollectingUi(has_ui, notify_sink, ui_driver=ui_driver),
        coding_session,
        model_runtime=model_runtime,
        flags=flags,
        project_trusted=project_trusted,
    )


class ExtensionCapabilityError(RuntimeError):
    """A capability a handler asked for is not available in this context.

    Raised by e.g. `ctx.complete(...)` when no completion backend is wired
    (a deterministic / non-interactive dispatch), so a handler degrades
    predictably instead of crashing on a missing attribute.
    """


@runtime_checkable
class CommandContext(Protocol):
    """Context passed to an extension command handler.

    Carries the workspace root, whether interactive UI is available, the `ui`
    capability, and a read-only `conversation` view (the last assistant
    message). It grows (model info, cancellation, system-prompt access) in
    later slices.
    """

    cwd: str
    has_ui: bool
    ui: ExtensionUi
    conversation: ConversationView
    session_manager: SessionManagerView
    sessionManager: SessionManagerView
    flags: Mapping[str, object]

    def is_project_trusted(self) -> bool: ...
    def isProjectTrusted(self) -> bool: ...

    def complete(self, system_prompt: str, user_text: str) -> str:
        """Run one bounded provider completion and return its text.

        Raises `ExtensionCapabilityError` when no completion backend is wired
        (a non-interactive / deterministic dispatch).
        """
        ...

    def set_active_tools(self, tool_names: Sequence[str]) -> bool:
        """Restrict the active model-visible tools for later provider turns.

        Unknown and ``hidden`` names are ignored and the others applied (Pi
        ``setActiveToolsByName``); ``False`` means the context can no longer
        change the session.
        """
        ...

    def get_all_tools(self) -> "tuple[ToolInfo, ...]":
        """Every registered tool, active or not, with its metadata.

        Pi ``getAllTools``: name, description, input schema, exposure,
        namespace, annotations and the reach function of each tool.
        """
        ...

    def set_model(self, reference: str) -> bool:
        """Switch the active model/provider selection by reference."""
        ...

    def set_thinking_level(self, level: str) -> bool:
        """Set the active thinking level for later provider turns."""
        ...

    def append_entry(self, custom_type: str, data: object | None = None) -> object:
        """Append a custom entry to the active product session tree."""
        ...

    def set_session_name(self, name: str | None) -> object: ...
    def setSessionName(self, name: str | None) -> object: ...
    def get_session_name(self) -> str | None: ...
    def getSessionName(self) -> str | None: ...
    def set_label(self, entry_id: str, label: str | None) -> object: ...
    def setLabel(self, entry_id: str, label: str | None) -> object: ...
    def send_message(
        self,
        message: Mapping[str, object],
        options: Mapping[str, object] | None = None,
    ) -> object: ...
    def sendMessage(
        self,
        message: Mapping[str, object],
        options: Mapping[str, object] | None = None,
    ) -> object: ...


@runtime_checkable
class ExtensionToolContext(CommandContext, Protocol):
    """Context passed to an extension tool's handler (Pi
    ``ExtensionToolContext``): the extension context plus what runs other
    tools.

    ``on_update(partial)`` publishes a partial result of the running tool
    (Pi's ``onUpdate`` of ``execute``): a ``ToolResult`` whose text and
    ``details`` replace the previous partial result in the call's live row,
    the JSON/RPC ``tool_execution_update`` and a calling tool's
    ``on_update``. It does nothing where no tool runs.

    ``tools`` lists the tools ``execute_tool`` can call: the active
    ``direct`` tools and every registered ``codemode`` or ``deferred`` tool,
    as they were when this tool was called. ``execute_tool(name, arguments)``
    runs one of them through the same argument validation, ``tool_call`` and
    ``tool_result`` hooks as a call the model made (outside the tool
    budget, as Pi has none), and returns its ``ToolCallOutcome``: the call, the result with its image
    blocks, ``is_error`` and the duration. ``signal`` cancels that call
    alone (default: ``signal``, the tool's own), and ``on_update`` receives
    its partial results as ``ToolResult`` values (Pi ``onUpdate``). It never
    raises for a tool failure: a tool that is
    not callable, invalid arguments, a blocked call and a failed tool come
    back as a result with ``is_error``.

    A tool another tool called can run tools too, at any depth, and calls
    from several threads run at the same time. In the context of commands
    and hooks ``tools`` is empty and ``execute_tool`` answers with an error
    result.
    """

    @property
    def tools(self) -> "tuple[ToolInfo, ...]": ...

    @property
    def signal(self) -> "threading.Event | None": ...

    def on_update(self, partial: ToolResult) -> None: ...

    def onUpdate(self, partial: ToolResult) -> None: ...  # noqa: N802 - Pi-shaped alias

    def execute_tool(
        self,
        name: str,
        arguments: Mapping[str, object] | None = None,
        *,
        signal: "threading.Event | None" = None,
        on_update: Callable[[ToolResult], None] | None = None,
    ) -> ToolCallOutcome: ...

    def executeTool(  # noqa: N802 - Pi-shaped alias
        self,
        name: str,
        arguments: Mapping[str, object] | None = None,
        options: Mapping[str, object] | None = None,
    ) -> ToolCallOutcome: ...


def _partial_results(
    on_update: Callable[[ToolResult], None],
) -> Callable[[ToolPartialResult], None]:
    """Hand each partial result to an extension as Pi's result object."""

    def update(partial: ToolPartialResult) -> None:
        details = copy_tool_details(partial.details)
        on_update(ToolResult(content=partial.content, details=details))

    return update


class _CommandContext:
    """Concrete `CommandContext` for one command invocation, and the
    `ExtensionToolContext` of one tool invocation."""

    def __init__(
        self,
        cwd: str,
        ui: _CollectingUi,
        coding_session: "ExtensionCodingSessionControl | None" = None,
        *,
        model_runtime: "ExtensionModelRuntimeControl | None" = None,
        flags: Mapping[str, object] | None = None,
        project_trusted: bool = False,
    ) -> None:
        self.cwd = cwd
        self.has_ui = ui.has_ui
        self.ui: ExtensionUi = ui
        session = coding_session or ExtensionCodingSessionControl()
        read = session.read_session_fn
        if read is not None:
            # Read once, when a handler first looks at a view.
            read = functools.cache(read)
        self.conversation: ConversationView = _ConversationView(session.messages, read)
        self.session_manager: SessionManagerView = _ReadOnlySessionManagerView(
            session.session_tree, read
        )
        self.sessionManager: SessionManagerView = self.session_manager
        self.flags: Mapping[str, object] = dict(flags or {})
        self._project_trusted = bool(project_trusted)
        self._coding_session = session
        self._model_runtime = model_runtime or ExtensionModelRuntimeControl()

    def is_project_trusted(self) -> bool:
        return self._project_trusted

    def isProjectTrusted(self) -> bool:  # noqa: N802 - Pi-shaped alias
        return self.is_project_trusted()

    def complete(self, system_prompt: str, user_text: str) -> str:
        if self._coding_session.complete_fn is None:
            raise ExtensionCapabilityError(
                "completion is not available in this context"
            )
        return self._coding_session.complete_fn(str(system_prompt), str(user_text))

    def set_active_tools(self, tool_names: Sequence[str]) -> bool:
        if self._model_runtime.set_active_tools_fn is None:
            raise ExtensionCapabilityError(
                "active-tool control is not available in this context"
            )
        return self._model_runtime.set_active_tools_fn(
            tuple(str(name) for name in tool_names)
        )

    def get_all_tools(self) -> "tuple[ToolInfo, ...]":
        if self._model_runtime.get_all_tools_fn is None:
            raise ExtensionCapabilityError(
                "the tool list is not available in this context"
            )
        return tuple(self._model_runtime.get_all_tools_fn())

    @property
    def tools(self) -> "tuple[ToolInfo, ...]":
        nested = self._model_runtime.nested_tools
        return () if nested is None else nested.tools()

    @property
    def signal(self) -> "threading.Event | None":
        """The running tool's cancellation signal (Pi ``signal``), or None."""
        return self._model_runtime.tool_signal

    def on_update(self, partial: ToolResult) -> None:
        """Publish a partial result of the running tool (Pi ``onUpdate``);
        nothing happens where no tool runs or nothing receives it."""
        update = self._model_runtime.tool_update
        if update is not None:
            update(partial)

    def onUpdate(self, partial: ToolResult) -> None:  # noqa: N802 - Pi-shaped alias
        self.on_update(partial)

    def execute_tool(
        self,
        name: str,
        arguments: Mapping[str, object] | None = None,
        *,
        signal: "threading.Event | None" = None,
        on_update: Callable[[ToolResult], None] | None = None,
    ) -> ToolCallOutcome:
        nested = self._model_runtime.nested_tools
        name = str(name)
        if nested is None:
            result = NestedToolResult(NESTED_CALLS_UNAVAILABLE, is_error=True)
        else:
            result = nested.execute(
                name,
                arguments,
                signal=self._model_runtime.tool_signal if signal is None else signal,
                on_update=None if on_update is None else _partial_results(on_update),
            )
        return ToolCallOutcome(
            tool_call=ToolCallInfo(result.tool_call_id, name, result.arguments),
            result=ToolResult(
                content=result.content,
                details=result.details,
                nested_call_evidence=result.nested_call_evidence,
                structured_content=result.structured_content,
                is_error=result.is_error,
                blocks=result.blocks,
                terminate=result.terminate,
            ),
            is_error=result.is_error,
            duration_ms=result.duration_ms,
        )

    def executeTool(  # noqa: N802 - Pi-shaped alias
        self,
        name: str,
        arguments: Mapping[str, object] | None = None,
        options: Mapping[str, object] | None = None,
    ) -> ToolCallOutcome:
        """Pi's ``executeTool(name, args, {signal, onUpdate})``."""
        options = options or {}
        signal = options.get("signal")
        on_update = options.get("onUpdate", options.get("on_update"))
        return self.execute_tool(
            name,
            arguments,
            signal=signal if isinstance(signal, threading.Event) else None,
            on_update=on_update if callable(on_update) else None,
        )

    def set_model(self, reference: str) -> bool:
        if self._model_runtime.set_model_fn is None:
            raise ExtensionCapabilityError(
                "model control is not available in this context"
            )
        return self._model_runtime.set_model_fn(str(reference))

    def set_thinking_level(self, level: str) -> bool:
        if self._model_runtime.set_thinking_level_fn is None:
            raise ExtensionCapabilityError(
                "thinking-level control is not available in this context"
            )
        return self._model_runtime.set_thinking_level_fn(str(level))

    def append_entry(self, custom_type: str, data: object | None = None) -> object:
        if self._coding_session.append_entry_fn is None:
            raise ExtensionCapabilityError(
                "custom session entries are not available in this context"
            )
        name = str(custom_type).strip()
        if not is_valid_custom_entry_type(name):
            raise ValueError("invalid custom entry type")
        return self._coding_session.append_entry_fn(name, data)

    def set_session_name(self, name: str | None) -> object:
        if self._coding_session.set_session_name_fn is None:
            raise ExtensionCapabilityError(
                "session-name mutation is not available in this context"
            )
        return self._coding_session.set_session_name_fn(
            None if name is None else str(name)
        )

    def setSessionName(self, name: str | None) -> object:
        return self.set_session_name(name)

    def get_session_name(self) -> str | None:
        if self._coding_session.get_session_name_fn is None:
            return None
        return self._coding_session.get_session_name_fn()

    def getSessionName(self) -> str | None:
        return self.get_session_name()

    def set_label(self, entry_id: str, label: str | None) -> object:
        if self._coding_session.set_label_fn is None:
            raise ExtensionCapabilityError(
                "session-label mutation is not available in this context"
            )
        return self._coding_session.set_label_fn(
            str(entry_id), None if label is None else str(label)
        )

    def setLabel(self, entry_id: str, label: str | None) -> object:
        return self.set_label(entry_id, label)

    def send_message(
        self,
        message: Mapping[str, object],
        options: Mapping[str, object] | None = None,
    ) -> object:
        if self._coding_session.send_message_fn is None:
            raise ExtensionCapabilityError(
                "custom messages are not available in this context"
            )
        queued = coerce_custom_message(message, options)
        return self._coding_session.send_message_fn(
            queued.custom_type,
            queued.content,
            queued.display,
            queued.options,
            queued.details,
        )

    def sendMessage(
        self,
        message: Mapping[str, object],
        options: Mapping[str, object] | None = None,
    ) -> object:
        return self.send_message(message, options)
