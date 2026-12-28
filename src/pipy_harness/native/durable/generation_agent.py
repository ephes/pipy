"""Generation reads the conversation's agent (DE21c, Pi ``generation.ts`` prepare).

With an :class:`AgentSource`, a generation's prepare phase takes one registry
snapshot and the host settings at its start and resolves the conversation's
``pi.agent`` against them. It renders the agent's sections, plans the
``pi.system`` entries that make the transcript's replay equal those sections
and the offered tools (DE20b), and appends them in a commit that re-reads the
context, so a concurrent commit cannot leave the plan stale. The request then
offers exactly those tools: the agent's model-offered tools that the task's
seed authorizes with the same model declaration, in the agent's order. A tool
the agent offers but the seed does not authorize is left out, so a
configuration change can narrow a request but never widen it beyond the
construction-time authority.

A source with ``present`` (the ordinary routes beside ``tool_search`` with
tools to load, DE44zj) presents the offered tools as the ordinary loadout
presents that round's declared tools: the descriptions it gives and
without the declarations it hides.

Once prepared, the request is fixed: its checkpoint holds the request
snapshot with its tools and cutoff, so a later ``configure`` changes only the
next prepare. A call to a tool the request did not offer settles
``tool_unavailable`` (DE08 round admission).

Per-conversation model selection needs a host model getter that native
construction does not have yet: a configured model must equal the
generation's own, else the task faults before any provider call. The agent's
thinking level, ``cwd`` and ``maxTurns`` are stored but not yet applied.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.agent.messages import AgentTranscriptMessage
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
    snapshot_provider_request,
)
from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.models import ProviderRequest, ProviderSystemMessage
from pipy_harness.native.tools.base import ToolDefinition

from .agent import AGENT_DOC, Agent, resolve_agent, section_extension
from .agent_settings import (
    HarnessSettings,
    Settings,
    SettingsSource,
    current_settings,
    resolve_settings,
)
from .generation_tasks import GENERATION_NAME, TOOL_NAME
from .hooks import SelectedHooks, select_hooks
from .prompt import PromptInput, PromptSection, render_sections, replay_sections
from .registry import Caller, Registry, RegistrySnapshot

if TYPE_CHECKING:
    from .scheduler import TaskRuntime, TaskScheduler, TaskTx

# A round's presentation (DE44zj): descriptions by name, hidden names.
Presentation = tuple[Mapping[str, str], frozenset[str]]


@dataclass(frozen=True, slots=True)
class DurableTool:
    """A registry tool: its model declaration, who may call it and, when it
    runs itself, its ``registration`` (a ``ToolRegistration``; see
    ``tool_resolution.executable_tool``, DE24e1). Without one the tool
    task's construction-time registration of its name runs it."""

    definition: ToolDefinition
    callers: tuple[Caller, ...] | None = None
    deferred: bool = False
    registration: Any = None

    def __post_init__(self) -> None:
        from .tool_resolution import check_executable

        check_executable(self)

    @property
    def name(self) -> str:
        return self.definition.name


@dataclass(frozen=True, slots=True, eq=False)
class AgentSource:
    """Where a generation reads its agent: the host registry and the host
    settings (a value or a getter, read at each prepare). Wrapper, section
    and hook failures go to the Session's report sink (DE39b)."""

    registry: Registry[DurableTool]
    settings: SettingsSource = None
    # DE44zj: a round's presentation of its offered tools by name (each
    # declared tool's description, the declarations requests leave out).
    present: Callable[[tuple[str, ...]], Presentation] | None = None

    def __post_init__(self) -> None:
        if type(self.registry) is not Registry:
            raise TypeError("AgentSource takes a Registry")


@dataclass(frozen=True, slots=True)
class PreparedAgent:
    """What prepare writes and sends: rendered sections and the request
    narrowed to the offered tools in the agent's order."""

    sections: dict[str, str]
    tools: tuple[ToolDefinition, ...]
    request: ProviderRequest
    # Section keys in agent order, and the ones whose render failed: those
    # keep the text the writing commit's context shows (Pi renderSections).
    order: tuple[str, ...] = ()
    failed: frozenset[str] = frozenset()
    # The agent's checked ``pi.generation`` hooks: the prepare runs its
    # ``prepareRequest`` ones (DE44ze, ``generation_request``).
    hooks: tuple[SelectedHooks, ...] = ()

    def sections_on(self, messages: Sequence[AgentTranscriptMessage]) -> dict[str, str]:
        """The desired sections against ``messages``: rendered values as
        rendered, a failed section's shown text where ``messages`` show one."""
        if not self.failed:
            return self.sections
        shown = replay_sections(messages)
        desired = {}
        for key in self.order:
            if key in self.failed:
                if key in shown:
                    desired[key] = shown[key]
            elif key in self.sections:
                desired[key] = self.sections[key]
        return desired


@dataclass(frozen=True, slots=True)
class PhaseInputs:
    """The registry snapshot and resolved settings of one prepare phase."""

    registry: RegistrySnapshot[DurableTool]
    settings: Settings


def phase_snapshot(
    source: AgentSource,
    runtime: TaskRuntime | None = None,
    scheduler: TaskScheduler | None = None,
) -> PhaseInputs:
    """The registry snapshot and settings of a phase (Pi's phase snapshot).

    For the scheduler's own source the registry snapshot is the one the
    scheduler took when the phase started (DE23b), so a publication during
    the phase's first awaits applies from the next phase; settings are read
    here. A settings getter that raises is reported (``host_error``,
    ``settings``; with the task in a phase, from ``scheduler`` outside one)
    and raises on: no settings would serve in its place, since the defaults
    select every installed extension a host's settings may exclude."""
    snapshot = None
    if runtime is not None and runtime._scheduler._agent is source:
        snapshot = runtime._invocation.snapshot
    if snapshot is None:
        snapshot = source.registry.snapshot()
    given: object = source.settings
    if callable(given):
        try:
            given = given()
        except Exception as error:
            from .reports import Report, ReportFrom
            from .scheduler_reports import report

            if runtime is not None:
                runtime.report(error, ReportFrom("host", callback="settings"))
            elif scheduler is not None:
                report(scheduler, Report("host_error", error, callback="settings"))
            raise
        # The getter's value itself: a value, never called again.
        return PhaseInputs(snapshot, resolve_settings(cast(HarnessSettings, given)))
    return PhaseInputs(snapshot, current_settings(cast(SettingsSource, given))())


def _offered(
    agent: Agent[DurableTool], authority: ProviderRequest
) -> tuple[ToolDefinition, ...]:
    hidden = {*authority.hidden_tool_names, *authority.undeclared_tool_names}
    authorized = {
        tool.name: tool for tool in authority.available_tools if tool.name not in hidden
    }
    offered = []
    for tool in agent.tools:
        allowed = authorized.get(tool.name)
        # Model-visible projections only; the request keeps the seed's own
        # definition, whatever metadata the registry's copy carries.
        if allowed is not None and tool_declaration(allowed) == tool_declaration(
            tool.definition
        ):
            offered.append(allowed)
    return tuple(offered)


def _presented(
    offered: tuple[ToolDefinition, ...],
    present: Callable[[tuple[str, ...]], Presentation],
) -> tuple[ToolDefinition, ...]:
    """``offered`` as this round's loadout presents it (DE44zj): with the
    descriptions it gives (an oversized one as the ordinary foreign copy,
    ``tool_capabilities._redescribed``) and without the declarations it
    hides."""
    from .tool_values import described

    descriptions, hidden = present(tuple(tool.name for tool in offered))
    shown = []
    for tool in offered:
        if tool.name in hidden:
            continue
        description = descriptions.get(tool.name)
        if description:
            oversized = len(description) > ToolDefinition.DESCRIPTION_MAX_LENGTH
            if description != tool.description:
                tool = described(tool, description, "foreign" if oversized else None)
        shown.append(tool)
    return tuple(shown)


def narrowed(
    request: ProviderRequest,
    authority: ProviderRequest,
    offered: Sequence[ToolDefinition],
) -> ProviderRequest:
    """``request`` offering exactly ``offered`` in order; every other tool of
    the authority is hidden, as the seed's own hidden names stay."""

    names = [tool.name for tool in offered]
    rest = tuple(t for t in authority.available_tools if t.name not in names)
    base = replace(
        request,
        available_tools=(*offered, *rest),
        hidden_tool_names=authority.hidden_tool_names,
        undeclared_tool_names=authority.undeclared_tool_names,
    )
    return snapshot_provider_request(base, available_tool_names=names).request


def project_history(
    request: ProviderRequest, anchors: Sequence[ProviderSystemMessage]
) -> tuple[tuple[ProviderSystemMessage, ...], ProviderRequest]:
    """The provider projection of earlier declarations for this request.

    A tool that earlier system messages declared but this request does not
    offer is hidden, as every provider projection filters hidden names. An
    earlier declaration of an offered tool that differs from its current one
    is dropped from the anchors. The planned removal and re-addition take
    both out of the transcript's replay.
    """

    current = {tool.name: tool_declaration(tool) for tool in request.available_tools}
    projected = []
    for anchor in anchors:
        # Substituted in place, so the replay keeps its order.
        kept = tuple(
            current.get(tool.name, tool) for tool in anchor.message.tools_added
        )
        message = anchor.message
        if kept != message.tools_added:
            message = replace(message, tools_added=kept)
        projected.append(replace(anchor, message=message))
    declared = (
        name
        for anchor in anchors
        for name in (
            *(tool.name for tool in anchor.message.tools_added),
            *anchor.message.tools_removed,
        )
    )
    extra = [name for name in declared if name not in current]
    if extra:
        hidden = tuple(dict.fromkeys((*request.hidden_tool_names, *extra)))
        request = replace(request, hidden_tool_names=hidden)
    return tuple(projected), request


async def prepare_agent(
    source: AgentSource,
    inputs: PhaseInputs,
    state: Any,
    messages: Sequence[AgentTranscriptMessage],
    seed: AgentProviderRequestSnapshot,
    initial: AgentProviderRequestSnapshot,
    spec: NativeModelSpec,
    cancelled: Callable[[], bool],
    fail: Callable[[], Any],
    runtime: TaskRuntime,
) -> PreparedAgent:
    """Resolve the agent at the phase snapshot and render its sections with
    the prompt input of this preparation (its environment built first)."""
    from .call_env import prompt_env
    from .scheduler_reports import phase_sink, wrapper_sink

    wrappers = wrapper_sink(runtime._scheduler, runtime.conversation_id)
    agent = resolve_agent(state, inputs.registry, inputs.settings, wrappers)
    # DE22: a selected hook of the generation or of the tool tasks it
    # creates that native does not run refuses the run before any request.
    hooks = select_hooks(agent, GENERATION_NAME)
    select_hooks(agent, TOOL_NAME)
    model = agent.model
    if model is not None and (model.provider, model.model_id) != (
        spec.provider_name,
        spec.model_id,
    ):
        fail()
    offered = _offered(agent, initial.request)
    if source.present is not None:
        offered = _presented(offered, source.present)

    failures: set[str] = set()

    sections = phase_sink(runtime)

    def failed(error: BaseException, section: PromptSection) -> None:
        failures.add(section.key)
        sections(error, section_extension(agent, section.key))

    shown = replay_sections(messages)
    prompt = PromptInput(
        runtime.conversation_id,
        agent,
        await prompt_env(runtime),
        MappingProxyType(dict(shown)),
        runtime._scheduler._session,
        # The run's template (the generation's input), not this round's
        # seed: a later round's seed holds the previous rendered prompt.
        initial,
    )
    desired = await render_sections(agent.sections, prompt, shown, failed, cancelled)
    return PreparedAgent(
        desired,
        offered,
        narrowed(seed.request, initial.request, offered),
        tuple(section.key for section in agent.sections),
        frozenset(failures),
        hooks,
    )


async def agent_state(tx: TaskTx, source: AgentSource | None) -> Any:
    """The conversation's stored ``pi.agent`` (a live read in the prepare's
    first commit), or ``None`` without an agent source."""
    if source is None:
        return None
    return (await tx.doc(AGENT_DOC)).snapshot().thaw()


def declarations(tools: Sequence[ToolDefinition]) -> list[Any]:
    return [tool_declaration(tool) for tool in tools]


def system_drafts(view: Any, prepared: PreparedAgent) -> list[dict[str, object]]:
    """The ``pi.system`` entry draft planned on ``view`` (Pi
    ``planSystemEntry``), if one is needed."""
    from .prompt import plan_system_entry

    sections = prepared.sections_on(view.messages)
    draft = plan_system_entry(view, sections, declarations(prepared.tools))
    return [] if draft is None else [draft]


async def append_system_entries(
    tx: TaskTx, view: Any, prepared: PreparedAgent
) -> list[Any]:
    """Append the ``pi.system`` entries planned on ``view``; their records."""
    return [await tx.append_entry(draft) for draft in system_drafts(view, prepared)]
