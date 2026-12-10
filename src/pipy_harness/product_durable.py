"""Ordinary SDK sessions under the durable session policy (DE44c).

``create_product_session`` and ``open_product_session`` decide once, through
the DE44a selector, which executor their lifetime runs on. Under the durable
policy a new session without a tree is an ephemeral product session on
Memory; an existing durable store opens durably under either policy. This
module adapts the blocking durable facade (``DurableSyncSession``) to the
ordinary ``ProductSession`` contract: ``submit`` admits one input and drives
the product until it settles, returning a ``CodingSessionResultSnapshot``;
``snapshot`` reads the committed view; the observer receives each committed
fact's ``AgentEvent`` values once (``CommittedEventProjection``); ``close``
releases the store.

What the durable product cannot bind yet is refused by name before any
effect (:class:`DurableOrdinaryUnsupported`), never approximated: a live
``ProviderPort`` (durable recovery reconstructs the provider from a
``DurableProviderProfile``), plain ``ToolPort`` tools, settings, resources,
codemode, tool search, MCP, commands in a prompt and the session transitions
(fork, clone, new session, switch). Limits are listed in the DE44 work order.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Never

from pipy_harness.adapters.native import CodingSessionAdapter
from pipy_harness.durable_sync_api import (
    DurableSyncSession,
    create_memory_sync_session,
    open_durable_sync_session,
)
from pipy_harness.native.agent import AgentEventSink
from pipy_harness.native.agent.events import AgentEvent
from pipy_harness.native.agent.messages import (
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.durable import event_projection
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.event_projection import CommittedEventProjection
from pipy_harness.native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
)
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_selection import Selection
from pipy_harness.native.workspace_context import (
    default_workspace_instruction_loader,
    empty_workspace_instruction_loader,
)
from pipy_harness.product_api import ProductSession

_CREATE = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
_OPEN = "a durable store always opens durably"


class DurableOrdinaryUnsupported(ValueError):
    """A capability a durable ordinary session cannot bind yet.

    ``capability`` names it; the message names the supported next action.
    Raised before any provider call, tool effect or store write.
    """

    def __init__(self, capability: str, next_action: str) -> None:
        super().__init__(
            f"{capability} is not supported by a durable ordinary session yet; "
            f"{next_action}"
        )
        self.capability = capability
        self.next_action = next_action


def _refuse(capability: str, action: str, suffix: str) -> Never:
    raise DurableOrdinaryUnsupported(capability, f"{action}, {suffix}")


def durable_arguments(
    *,
    provider: object,
    tools: object,
    settings: object,
    resources: object,
    codemode: object,
    tool_search: object,
    mcp: object,
    opening: bool,
) -> tuple[DurableProviderProfile, Mapping[str, ToolRegistration] | None]:
    """The profile and tool registrations, or a refusal by capability name."""
    suffix = _OPEN if opening else _CREATE
    if type(provider) is not DurableProviderProfile:
        _refuse(
            "provider",
            "pass a DurableProviderProfile as provider (durable recovery "
            "reconstructs the provider; a live ProviderPort cannot be)",
            suffix,
        )
    if tools is not None and (
        not isinstance(tools, Mapping)
        or any(type(value) is not ToolRegistration for value in tools.values())
    ):
        _refuse(
            "tools",
            "register each tool as ToolRegistration(port, implementation, "
            "revision) so recovery can check it",
            suffix,
        )
    if settings is not None:
        _refuse("settings", "omit settings (the product keeps its defaults)", suffix)
    if resources is not None:
        _refuse(
            "resources",
            "omit resources (extensions, skills and prompt templates wait for "
            "DE36-DE38)",
            suffix,
        )
    if codemode is not None:
        _refuse("codemode", "omit codemode (durable codemode waits for DE36)", suffix)
    if tool_search is not False:
        _refuse("tool_search", "omit tool_search", suffix)
    if mcp is not None:
        _refuse("mcp", "omit mcp (MCP tools wait for DE38)", suffix)
    return provider, tools


class _PromptOnly:
    """Names the profile's model for the ordinary prompt composition; never
    called."""

    supports_tool_calls = True

    def __init__(self, profile: DurableProviderProfile) -> None:
        self.name, self.model_id, _api = profile._selection

    def complete(self, *_args: object, **_kwargs: object) -> Never:
        raise RuntimeError("prompt composition only")


def ordinary_system_prompt(
    workspace: Path,
    profile: DurableProviderProfile,
    tools: Mapping[str, ToolRegistration] | None,
    load_context_files: bool,
) -> str:
    """The system prompt the ordinary session composes for these tools, so a
    durable request carries the same one (preamble, workspace instructions,
    tool sections); settings are absent, so project sources fail closed as
    in the ordinary session without settings."""
    adapter = CodingSessionAdapter(
        provider=_PromptOnly(profile),
        tool_registry=(
            None
            if tools is None
            else {name: registration.port for name, registration in tools.items()}
        ),
        instruction_loader=(
            default_workspace_instruction_loader
            if load_context_files
            else empty_workspace_instruction_loader
        ),
    )
    return adapter.prepare_session_context(workspace).system_prompt


class _Discard:
    def emit(self, event: AgentEvent) -> None:
        return None


def _result(
    completed: CompletedSnapshot, selection: tuple[str, str]
) -> CodingSessionResultSnapshot:
    """The ordinary result over the committed view: settled messages, the
    usage the loop accumulates, user turns and tool results."""
    settled = tuple(m for m in completed.messages if not m.intermediate)
    messages: tuple[Any, ...] = tuple(m.decode() for m in settled)
    return CodingSessionResultSnapshot(
        provider_name=selection[0],
        model_id=selection[1],
        messages=messages,
        usage=event_projection._usage(messages, settled),
        user_turn_count=sum(type(m) is AgentUserMessage for m in messages),
        tool_invocation_count=sum(type(m) is AgentToolResultMessage for m in messages),
    )


class DurableBackedProductSession(ProductSession):
    """The ordinary ``ProductSession`` contract over one durable product.

    Operations other than ``cancel`` run on the construction thread and
    refuse reentry, as the ordinary facade does.
    """

    def __init__(
        self,
        sync: DurableSyncSession,
        profile: DurableProviderProfile,
        observer: AgentEventSink | None,
    ) -> None:
        # The lifetime is the durable product's; no native lifetime is built.
        self._thread = threading.current_thread()
        self._entry_in_progress = False
        self._sync = sync
        self._closed = False
        self._selection = profile._selection[0], profile._selection[1]
        try:
            completed = sync.completed()
            self._last = _result(completed, self._selection)
            self._projection: CommittedEventProjection | None = None
            if observer is not None:
                # Facts committed before this lifetime are not replayed, as
                # an ordinary reopen emits nothing for restored history.
                baseline = CommittedEventProjection(
                    completed.conversation_id, _Discard()
                )
                try:
                    baseline.apply(completed)
                except ValueError:
                    raise DurableOrdinaryUnsupported(
                        "observer",
                        "this store's history (a fork) has no event "
                        "projection; open it without an observer",
                    ) from None
                self._projection = CommittedEventProjection(
                    completed.conversation_id, observer, delivered=baseline.delivered
                )
        except BaseException:
            sync.close()
            raise

    def submit(self, content: str) -> CodingSessionResultSnapshot:
        """Admit ``content`` and drive the product until it settles.

        A text that starts with ``/`` refuses (commands in a prompt are not
        bound); everything else reaches the model as text. An error closes
        the lifetime, as in the ordinary facade.
        """
        with self._entry():
            if self._closed:
                raise RuntimeError("product session is closed")
            if not isinstance(content, str):
                raise TypeError("content must be a str")
            if not content.strip():
                raise ValueError("content must be nonempty")
            if content.startswith("/"):
                raise DurableOrdinaryUnsupported(
                    "commands",
                    "send the text without a leading '/' (extension commands, "
                    "skills and prompt templates wait for DE36-DE38), " + _CREATE,
                )
            try:
                completed = self._drive(content)
                if self._projection is not None:
                    self._projection.apply(completed)
                self._last = _result(completed, self._selection)
                return self._last
            except BaseException:
                self._shutdown()
                raise

    def _drive(self, content: str) -> CompletedSnapshot:
        admission = self._sync.submit(content)
        previous: tuple[int, str] | None = None
        while True:
            result = self._sync.resume()
            if result.status != "terminal":
                raise RuntimeError(
                    "durable run is held; resolve it with the durable SDK "
                    "(open_durable_sync_session)"
                )
            status = self._sync.submission_status(admission.submission_id)
            state = str(status.to_tree()["status"])
            if state in ("done", "unanswered"):
                return result.completed
            # A recovered earlier run settled first; the input runs next.
            if previous == (result.task_id, state):
                raise RuntimeError("durable submission did not settle")
            previous = (result.task_id, state)

    def cancel(self) -> None:
        """Ask the product to abort the running submission, from any thread,
        without waiting; idle it only withdraws queued inputs."""
        self._sync.request_abort()

    def fork(self, entry_id: str | None = None) -> Never:
        self._transition("fork")

    def clone(self) -> Never:
        self._transition("clone")

    def new_session(self) -> Never:
        self._transition("new_session")

    def switch_session(self, session_path: Path) -> Never:
        self._transition("switch_session")

    def _transition(self, name: str) -> Never:
        with self._entry():
            raise DurableOrdinaryUnsupported(
                name,
                "it waits for the DE44a2 child builder; use the durable SDK's "
                "in-store fork, or set PIPY_DURABLE_DEFAULT=0",
            )

    def snapshot(self) -> CodingSessionResultSnapshot:
        """The committed view while open; the last one after close."""
        with self._entry():
            if not self._closed:
                self._last = _result(self._sync.completed(), self._selection)
            return self._last

    def close(self) -> None:
        with self._entry():
            self._shutdown()

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._last = _result(self._sync.completed(), self._selection)
        except DurableProductError:
            pass
        finally:
            self._sync.close()

    def __enter__(self) -> DurableBackedProductSession:
        with self._entry():
            if self._closed:
                raise RuntimeError("product session is closed")
            return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        with self._entry():
            self._shutdown()


def create_ephemeral(
    *,
    workspace: Path,
    provider: object,
    tools: object,
    settings: object,
    resources: object,
    observer: AgentEventSink | None,
    load_context_files: bool,
    codemode: object,
    tool_search: object,
    mcp: object,
) -> ProductSession:
    """A new ephemeral durable session on Memory (selection ``memory``)."""
    profile, registrations = durable_arguments(
        provider=provider,
        tools=tools,
        settings=settings,
        resources=resources,
        codemode=codemode,
        tool_search=tool_search,
        mcp=mcp,
        opening=False,
    )
    prompt = ordinary_system_prompt(
        workspace, profile, registrations, load_context_files
    )
    sync = create_memory_sync_session(
        workspace=workspace, profile=profile, tools=registrations, system_prompt=prompt
    )
    return DurableBackedProductSession(sync, profile, observer)


def open_store(
    selection: Selection,
    *,
    workspace: Path,
    provider: object,
    tools: object,
    settings: object,
    resources: object,
    observer: AgentEventSink | None,
    codemode: object,
    tool_search: object,
    mcp: object,
) -> ProductSession:
    """Open the selected SQLite store, validating its binding under the
    lease (``expected_binding``)."""
    if selection.workspace.resolve() != workspace:
        raise ValueError("native session workspace does not match")
    profile, registrations = durable_arguments(
        provider=provider,
        tools=tools,
        settings=settings,
        resources=resources,
        codemode=codemode,
        tool_search=tool_search,
        mcp=mcp,
        opening=True,
    )
    assert selection.path is not None
    sync = open_durable_sync_session(
        selection.path,
        workspace=workspace,
        profile=profile,
        tools=registrations,
        expected_binding=selection.binding,
    )
    return DurableBackedProductSession(sync, profile, observer)


__all__ = [
    "DurableBackedProductSession",
    "DurableOrdinaryUnsupported",
    "create_ephemeral",
    "open_store",
    "ordinary_system_prompt",
]
