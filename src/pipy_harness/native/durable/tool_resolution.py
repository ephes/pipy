"""Execute-time tool resolution and executable registry tools (DE24e1).

Adapted from Pi durable 1.5.0 ``harness/tool.ts`` (pin ``f9a26365``:
``resolveTool``, ``readCall``). On a scheduler with an agent source a tool
task resolves the called tool against the agent its phase resolved for its
hooks: a model-issued call among the tools the model is offered
(``agent.tools``), a nested call among the tools other tools may call
(``agent.callable``). A tool that is not listed there does not resolve and
settles ``tool_unavailable``.

A listed registry tool runs its own registration when it has one
(:func:`executable_tool`, the adapter for any native ``ToolPort``, which
extension and MCP tools are), else the tool task's construction-time
registration of its name, when that registration's model declaration equals
the registry tool's. Without an agent source the construction-time
registrations resolve as before.

A product session binds its run to the catalog it captured (DE24e2b):
:func:`catalog_registrations` adds the agent registry's executable tools to
it when the session is created or opened, and a tool task with that
recovery catalog runs a registry tool only as the catalog's registration of
its name, when the two describe the same tool (declaration, implementation,
revision, schema, replay and output limits).

Registry registrations are captured per phase, so a reinstall applies from
the next phase; the intent's descriptor (implementation, revision, schema,
replay) is what recovery compares.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.tools.base import ToolInfo, tool_info

from .registry import Caller

if TYPE_CHECKING:
    from .agent import Agent
    from .generation_agent import AgentSource, DurableTool
    from .tool_execution import ToolRegistration, _Registration, _Tool

Tree = dict[str, Any]


class Unavailable:
    __slots__ = ()

    def __repr__(self) -> str:
        return "UNAVAILABLE"


# The called tool is not among the tools the agent lets this caller call.
UNAVAILABLE: Final = Unavailable()


def executable_tool(
    registration: ToolRegistration,
    *,
    callers: tuple[Caller, ...] | None = None,
    deferred: bool = False,
) -> DurableTool:
    """A registry tool that runs ``registration`` itself (Pi's executable
    ``ToolRegistration``): its declaration is the port's definition."""
    from .generation_agent import DurableTool
    from .tool_execution import ToolRegistration

    if type(registration) is not ToolRegistration:
        raise TypeError("executable_tool takes a ToolRegistration")
    return DurableTool(
        registration.port.definition,
        callers,
        deferred,
        registration=registration,
    )


def check_executable(tool: DurableTool) -> None:
    """A registry tool's own registration must declare the tool."""
    from .tool_execution import ToolRegistration

    registration = tool.registration
    if registration is None:
        return
    if type(registration) is not ToolRegistration:
        raise TypeError("A DurableTool registration is a ToolRegistration")
    definition = registration.port.definition
    if definition.name != tool.definition.name or tool_declaration(
        definition
    ) != tool_declaration(tool.definition):
        raise ValueError(
            f"The registration of tool {tool.definition.name} declares another tool"
        )


def catalog_registrations(
    construction: Mapping[str, ToolRegistration], agent: AgentSource | None
) -> Mapping[str, ToolRegistration]:
    """The registrations a product catalog binds (DE24e2b): the
    construction-time ones, then the registration of each executable
    registry tool of ``agent``'s registry whose name is not taken yet, in
    registry order. A registration the tool task cannot capture is left out
    (the registry tool then has nothing executable)."""
    from .tool_execution import _capture

    if agent is None:
        return construction
    merged = dict(construction)
    for _extension, tool in agent.registry.snapshot().tools():
        registration = tool.registration
        if registration is None or tool.name in merged:
            continue
        try:
            _capture(tool.name, registration)
        except (TypeError, ValueError):
            continue
        merged[tool.name] = registration
    return MappingProxyType(merged)


def _listed(agent: Agent[Any], name: str, nested: bool) -> DurableTool | None:
    tools = agent.callable if nested else agent.tools
    return next((tool for tool in tools if tool.name == name), None)


def unavailable_text(name: str, agent: Agent[Any] | None) -> str:
    """What a call to a tool that did not resolve is told. For a direct call
    ``agent`` is the phase's agent: when it offers code mode and lets only
    scripts call the tool, the text says how to reach it, since the
    ``codemode`` section names such tools and models call them directly (Pi
    ``scriptOnlyHint``)."""
    from pipy_harness.native.codemode.declarations import to_codemode_identifier

    from .codemode_tool import CODEMODE_TOOL_NAME

    text = f"Tool {name} is not available"
    if (
        agent is None
        or _listed(agent, CODEMODE_TOOL_NAME, nested=False) is None
        or _listed(agent, name, nested=False) is not None
        or _listed(agent, name, nested=True) is None
    ):
        return text
    return (
        f"{text} as a direct tool call: call it from a {CODEMODE_TOOL_NAME} "
        f"script, as `tools.{to_codemode_identifier(name)}(args)`"
    )


def _executable(task: _Tool, tool: DurableTool) -> _Registration | None:
    """What runs for a listed registry tool, if anything."""
    from .tool_execution import _capture

    name = tool.definition.name
    found = task.registrations.get(name)
    if tool.registration is not None:
        try:
            own = _capture(name, tool.registration)
        except (TypeError, ValueError):
            return None
        if task.catalog is None:
            return own
        # A product catalog runs what it captured, never a registration that
        # differs from it (another revision installed since the open).
        if (
            found is None
            or found.descriptor != own.descriptor
            or found.limits != own.limits
            or tool_declaration(found.port.definition)
            != tool_declaration(own.port.definition)
        ):
            return None
        return found
    if found is None or tool_declaration(found.port.definition) != tool_declaration(
        tool.definition
    ):
        return None
    return found


def resolve(
    task: _Tool, agent: Agent[Any] | None, name: str, *, nested: bool
) -> _Registration | Unavailable | None:
    """The registration a call to ``name`` runs with (Pi ``resolveTool``).

    ``UNAVAILABLE`` when the agent does not list the tool for this caller;
    ``None`` when nothing executable is found (a model-issued call is then
    held, a nested one settles ``tool_unavailable``).
    """
    if agent is None:
        return task.registrations.get(name)
    listed = _listed(agent, name, nested)
    if listed is None:
        return UNAVAILABLE
    return _executable(task, listed)


def current_support(
    task: _Tool, agent: Agent[Any] | None, name: str, *, nested: bool
) -> tuple[Tree, _Registration | None]:
    """The support descriptor recovery compares the stored intent with, and
    the registration a replay runs: the construction-time catalog without an
    agent source, else only the registration ``name`` resolves to now."""
    from .tool_execution import support_tree

    if agent is None:
        return task.support().to_tree(), task.registrations.get(name)
    found = resolve(task, agent, name, nested=nested)
    registration = None if isinstance(found, Unavailable) else found
    resolved = {} if registration is None else {name: registration}
    return support_tree(task.workspace, resolved), registration


def callable_infos(task: _Tool, agent: Agent[Any] | None) -> tuple[ToolInfo, ...]:
    """What ``nested_tools.tools()`` lists: the supported construction-time
    tools without an agent source, else the agent's callable tools that
    resolve to something supported, in agent order. A registry tool with
    its own registration is listed with the own declaration of the port
    that runs (the exposure, namespace, annotations, output schema and
    reach the ordinary ``ctx.tools`` shows, as captured; DE44y), not the
    pinned model projection."""
    if agent is None:
        return tuple(
            tool_info(value.port.definition)
            for value in task.registrations.values()
            if value.supported
        )
    found = []
    for tool in agent.callable:
        registration = _executable(task, tool)
        if registration is not None and registration.supported:
            shown = None if tool.registration is None else registration.shown
            found.append(tool_info(shown or registration.port.definition))
    return tuple(found)
