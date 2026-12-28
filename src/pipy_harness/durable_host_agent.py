"""The agent source of the durable hosts (DE24e2c).

``pipy durable start``/``resume`` (headless), ``pipy durable tui`` and
``pipy durable rpc`` build their product session with an agent source made
from the workspace's extensions and MCP servers, as an ordinary session
loads them: the extensions the settings and project trust admit are
activated, and the MCP servers of ``mcp.json`` (and those the extensions
registered) are started when the ``mcp`` built-in extension is on and no
extension replaced ``/mcp``. Each tool an extension registered becomes a
registry tool (``tool_adapters.extension_tool``) in an extension of its
name; each MCP tool one in the ``mcp`` extension (``tool_adapters.mcp_tool``,
with the configured exposure). When at least one of them is ``deferred``
(callable by the model once loaded), the host also installs the
``tool-search`` extension last (DE34d), whose model-only ``tool_search``
loads them. The product session then adds their registrations to the
catalog it binds (DE24e2b).

What is bound is what exists when the session is created or opened: the
MCP servers get the startup wait of an ordinary session, and a server that
connects later, or a tool a server or extension adds later, is not in the
catalog until the next open. Only tools are taken from the extensions: their
commands, hooks, providers and UI are not part of the explicit hosts, and a
tool's ``ctx`` has no UI. The explicit hosts bind no MCP resource tools;
the ordinary routes bind them as tools of their MCP extension (DE44y). The
ordinary routes (``select``) also bind the extensions' ``tool_call`` and
``tool_result`` hooks (a ``pipy.hooks`` registry extension), ``input`` hooks
and commands (DE44v, ``ordinary_hooks``).

The host owns the result and closes it after the product session closed
(:meth:`HostAgent.close`): the MCP servers stop and the activated
extensions are disposed.

The ordinary routes under the durable policy (DE44l, ``ordinary_catalog``)
pass the command line's resource options (``-e``, ``-ne``, ``--no-mcp``,
extension flags) and a ``select`` that narrows the tools to the ordinary
selection (``--tools``, ``--exclude-tools``, ``--no-builtin-tools``,
``defaultTools``); the explicit hosts pass neither and bind every tool.

Durable codemode (DE38c1, ``durable_codemode``): the ``codemode`` extension
(the tool, its hidden model tools unless the host's choice turns ``models``
off, its section) is installed after the MCP tools when ``select`` wants it
(the ordinary selection) or, on the explicit hosts, when an MCP tool is
reachable only from scripts while ``autoEnableCodemode`` and the
``codemode`` built-in extension are on. A workspace tool or extension with
one of its names keeps it and the unit is not installed; neither is it
without the optional runtime. Both are reported to ``notify``.
"""

from __future__ import annotations

import functools
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.durable_codemode import (
    CodemodeChoice,
    codemode_unit,
    explicit_wanted,
)
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.tool_execution import ToolRegistration

if TYPE_CHECKING:
    from pipy_harness.native.durable.registry import Caller
    from pipy_harness.native.extensions.contracts import (
        ExtensionActivationBatch,
        _ExtensionRuntime,
    )
    from pipy_harness.native.mcp.manager import McpManager
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.native.tools.base import ToolPort
    from pipy_harness.ordinary_hooks import OrdinaryHooks

MCP_EXTENSION = "mcp"
BUILTIN_EXTENSION = "pipy.builtin"


@dataclass(frozen=True, slots=True)
class McpOffer:
    """What the MCP servers offer an ordinary selection (DE44l): their
    registry tools (the resource tools among them, DE44y), the exposures
    the configuration gives the enabled servers' tools and whether
    ``autoEnableCodemode`` is on (Pi ``ensureDiscoveryActive`` decides from
    both)."""

    tools: tuple[DurableTool, ...] = ()
    exposures: frozenset[str] = frozenset()
    auto_enable_codemode: bool = True
    # The ports of the extensions' ``hidden`` tools: never bound or
    # declared, but registered in the ordinary composition, where their
    # names shadow other tools of the same name.
    hidden_ports: Mapping[str, ToolPort] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Presented:
    """What the ordinary loadout changes in the model's view (DE44zb, Pi
    ``prepareLoadout``): the ``descriptions`` the declared tools carry
    instead of their own, by name, and the declared tools ``hidden`` from
    requests (bound callable by tools only, Pi durable ``modelTools``).
    ``scripted`` are hidden too once the ``codemode`` unit is installed:
    under ``codemode.mode: "only"`` the direct tools scripts call."""

    descriptions: Mapping[str, str] = field(default_factory=dict)
    hidden: frozenset[str] = frozenset()
    scripted: frozenset[str] = frozenset()
    # DE44zj: the presentation once the ``codemode`` unit is installed (the
    # ordinary merge with the built-in ``codemode``'s, without its
    # ``Codemode:`` lines), when a declared tool presents the loadout.
    codemode: Presented | None = None
    # DE44zj: beside ``tool_search`` with tools to load, the presentation of
    # each round's offered tools (``AgentSource.present``): every tool is
    # then bound callable by the model and each request hides its own.
    rounds: Callable[[tuple[str, ...]], Any] | None = None


# What :meth:`HostAgent.rebound` binds again (DE44zh).
_BINDING = (
    "agent",
    "history_agent",
    "hidden",
    "codemode",
    "lists_servers",
    "mcp_labels",
)

# The ordinary selection (DE44l): given the extension tools by extension
# and the MCP offer, the names of those the binding keeps, whether the
# ``tool-search`` extension is installed whatever is deferred (the ordinary
# selection declares ``tool_search``) or not at all (it does not; ``None``
# keeps the explicit hosts' rule: installed when a kept tool is deferred),
# whether the ordinary session registers code mode, the tools the binding
# offers otherwise than their exposure, by name, with whether they are
# deferred (a code-mode tool the ordinary ``tool_search`` can load,
# deferred, DE38c1 and DE44zb; a deferred or code-mode tool the selection
# names, declared from the start, DE44y) and what the ordinary loadout
# presents (DE44zb).
Select = Callable[
    [list[tuple[str, tuple[DurableTool, ...]]], McpOffer],
    tuple[frozenset[str], bool | None, bool, Mapping[str, bool], Presented],
]


@dataclass
class HostAgent:
    """The agent source of one durable host and what keeps its tools alive."""

    agent: AgentSource | None = None
    _manager: McpManager | None = None
    _runtime: _ExtensionRuntime | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    # Whether the built-in MCP (and its ``/mcp`` command) is on (DE44m).
    _mcp_on: bool = False
    # The MCP configuration's home, for ``/mcp`` (DE44za).
    _mcp_home: Path | None = None
    # The title of every MCP tool the servers published, by name, before
    # the selection (DE44za: what draws their calls, as the ordinary
    # ``mcp_tool_labels``).
    mcp_labels: dict[str, str] = field(default_factory=dict)
    # Whether the ``codemode`` extension is installed (DE38c1).
    codemode: bool = False
    # Without ``agent``: the agent over the built-in extension alone, which a
    # store whose history carries ``pi.system`` entries continues with
    # (DE44p); with one, the same agent.
    history_agent: AgentSource | None = None
    # The ordinary routes' bound hooks and commands (DE44v, ``select``).
    hooks: OrdinaryHooks | None = None
    # The declared tools the ordinary loadout hides from requests (DE44zb),
    # which the ordinary system prompt does not list.
    hidden: frozenset[str] = frozenset()
    # DE44zj: the descriptions the bound tools carry (the final presentation,
    # merged with code mode's when it is installed) and whether each round
    # presents them again (the product catalog's built-ins agree).
    presented: Mapping[str, str] = field(default_factory=dict)
    per_round: bool = False
    # Whether the agent lists the ordinary ``mcp_servers`` section (DE44zc).
    lists_servers: bool = False
    # DE44zh: the MCP tools the manager publishes now (its ``publish_tools``
    # keeps this up to date) and what binds the tools again from them and
    # the activated extensions (:meth:`rebound`).
    _published: dict[str, ToolPort] = field(default_factory=dict)
    _bind: Callable[[HostAgent], None] | None = None
    # How often the manager published its tools (a change a ``/mcp`` form
    # started may end after the form returned, DE44zh).
    publications: int = 0

    def command_names(self) -> frozenset[str]:
        """The names of the activated extensions' commands and, with MCP on,
        ``mcp``: a prompt naming one is a command, not an input (DE44m). The
        ordinary routes run the extensions' commands (DE44v, ``hooks``); a
        name ``hooks`` does not own (``mcp``) refuses."""
        runtime = self._runtime
        names = set() if runtime is None else set(runtime.commands)
        if self._mcp_on:
            names.add("mcp")
        return frozenset(names)

    def rebound(self) -> HostAgent:
        """The tools bound again within the lifetime (DE44zh): the same
        selection over the activated extensions (no second activation, the
        same hooks) and the MCP tools the manager publishes now, after a
        ``/mcp`` form changed a server. The result owns nothing (never
        close it); :meth:`take` makes it this host's binding."""
        assert self._bind is not None
        fresh = HostAgent(
            _manager=self._manager,
            _runtime=self._runtime,
            _mcp_on=self._mcp_on,
            _mcp_home=self._mcp_home,
            hooks=self.hooks,
            _published=self._published,
            _bind=self._bind,
        )
        self._bind(fresh)
        return fresh

    def take(self, bound: HostAgent) -> None:
        """Make ``bound`` (:meth:`rebound`) this host's binding."""
        for name in _BINDING:
            setattr(self, name, getattr(bound, name))

    def close(self) -> None:
        """Stop the MCP servers and dispose the extensions; once. A route
        whose lifetime started tells the extensions first (DE44z,
        ``session_shutdown``)."""
        hooks = self.hooks
        try:
            if hooks is not None:
                hooks.events.shutdown()
        finally:
            self._release()

    def _release(self) -> None:
        with self._lock:
            manager, self._manager = self._manager, None
            runtime, self._runtime = self._runtime, None
        try:
            if manager is not None:
                manager.close()
        finally:
            if runtime is not None:
                from pipy_harness.native.extensions.activation import (
                    _ActivationApi,
                    _dispose_activation_hosts,
                )

                _dispose_activation_hosts(
                    cast("tuple[_ActivationApi, ...]", runtime.activation_hosts)
                )


def open_host_agent(
    workspace: Path,
    settings: SettingsManager,
    *,
    mcp_options: McpOptions | None = None,
    notify: Callable[[str], None] | None = None,
    resources: RuntimeResourceOptions | None = None,
    mcp: bool | None = None,
    select: Select | None = None,
    builtins: Callable[[frozenset[str] | None], Mapping[str, ToolRegistration]]
    | None = None,
    sections: tuple[PromptSection, ...] = (),
    reserved: tuple[str, ...] | None = None,
    mcp_extension: str = MCP_EXTENSION,
    codemode: CodemodeChoice | None = None,
    preloaded: ExtensionActivationBatch | None = None,
) -> HostAgent:
    """Activate the workspace's extensions and start its MCP servers, and
    return the agent source over their tools (``None`` when there is none).

    Diagnostics (an extension that fails to activate, a server that does not
    start) and what an extension tool notifies go to ``notify`` as one line
    each, also from tool threads; they never stop the host. The default
    writes ``pipy: <line>`` to stderr; a host that paints on stderr (the
    TUI) passes its own sink.

    ``resources`` are the ordinary command line's resource options (DE44l;
    default: the explicit hosts' discovery), ``mcp`` overrides whether MCP
    starts (default: the ``mcp`` built-in extension setting and
    ``resources``), and ``select`` narrows the tools to the ordinary
    selection (default: every tool). ``builtins`` gives the built-in
    registrations for the kept names; when the agent has any other tool
    they are installed first as registry tools of the ``pipy.builtin``
    extension, because with an agent the model is offered the registry's
    tools only (the explicit hosts pass none); ``sections`` are that
    extension's prompt sections (an agent sends no system prompt of the
    request template's, only its sections), and with them the ``mcp``
    extension carries the ordinary ``mcp_servers`` section. ``reserved``
    are the tool names extensions may not register (default: the production
    built-in tools; the ordinary SDK's caller tools are its own), and
    ``mcp_extension`` names the extension of the MCP tools (the ordinary
    routes use one no extension file can be named, so a workspace
    extension named ``mcp`` keeps its tools). ``codemode`` is the host's
    choice for the ``codemode`` extension (default: ``models`` on, the
    settings' inline budget). ``preloaded`` is the pending batch the
    startup's ``project_trust`` decision activated (DE44u): the host owns it
    and finalizes it instead of activating its extensions again.
    """
    stream = _line(_stderr if notify is None else notify)
    host = HostAgent()
    try:
        runtime = _activate(workspace, settings, stream, resources, reserved, preloaded)
        host._runtime = runtime
        # An unknown extension flag refuses before any server starts, as
        # the ordinary startup refuses it (review round 1).
        _flags(runtime, resources)
        host._mcp_on = _mcp_enabled(settings, resources, mcp)
        if host._mcp_on:
            host._manager = _mcp(
                workspace, settings, runtime, mcp_options, stream, host
            )
        host._mcp_home = settings.global_path.parent
        host._bind = functools.partial(
            _bind_tools,
            inputs=(workspace, settings, stream, resources),
            select=select,
            builtins=builtins,
            sections=sections,
            mcp_extension=mcp_extension,
            codemode=codemode,
        )
        host._bind(host)
    except BaseException:
        host.close()
        raise
    return host


def _presentation(
    presented: Presented, *, coded: bool
) -> tuple[Presented, Callable[[tuple[str, ...]], Any] | None, frozenset[str]]:
    """The presentation bound, its per-round presenter and the tools bound
    callable by tools only (DE44zj): beside durable code mode the merged
    presentation is presented once (the route refuses it beside tools to
    load); presented per round, a hidden tool stays callable by the model,
    the requests that hide it leave it out."""
    if coded and presented.codemode is not None:
        presented = presented.codemode
    rounds = None if coded else presented.rounds
    hidden = presented.hidden | (presented.scripted if coded else frozenset())
    return presented, rounds, frozenset() if rounds is not None else hidden


def _bind_tools(
    host: HostAgent,
    *,
    inputs: tuple[
        Path, SettingsManager, Callable[[str], None], RuntimeResourceOptions | None
    ],
    select: Select | None,
    builtins: Callable[[frozenset[str] | None], Mapping[str, ToolRegistration]] | None,
    sections: tuple[PromptSection, ...],
    mcp_extension: str,
    codemode: CodemodeChoice | None,
) -> None:
    """Bind ``host``'s tools (:data:`_BINDING`) from its activated
    extensions and the MCP tools its manager publishes now: at the open
    and, on the ordinary routes, again within the lifetime (DE44zh,
    :meth:`HostAgent.rebound`)."""
    workspace, settings, stream, resources = inputs
    runtime, manager = host._runtime, host._manager
    assert runtime is not None
    registry: Registry[DurableTool] = Registry()
    taken: set[str] = set()
    groups: list[tuple[str, tuple[DurableTool, ...]]] = []
    hidden: dict[str, ToolPort] = {}
    flags = _flags(runtime, resources)
    tools_of = _extension_tools(
        runtime, settings, stream, flags, hidden, reaching=select is not None
    )
    for name, tools in tools_of:
        fresh = _fresh(tools, taken)
        if fresh:
            groups.append((name, fresh))
    ports, exposures = _published_tools(manager, host._published)
    host.mcp_labels = {
        n: label for n, p in ports.items() if isinstance(label := _label(p), str)
    }
    # The ordinary routes bind the resource tools too (DE44y).
    mcp_tools = _fresh(_mcp_tools(ports, exposures, stream, select is not None), taken)
    search: bool | None = None
    kept: frozenset[str] | None = None
    presented = Presented()
    # Every activated extension, also one that registers no tool.
    activated: set[object] = {r.extension for r in runtime.tools}
    activated |= {getattr(h, "_extension_name", None) for h in runtime.activation_hosts}
    if select is None:
        wanted = explicit_wanted(settings, resources, manager, mcp_tools)
    else:
        _refuse_reserved(activated, mcp_extension)
        offer = McpOffer(
            mcp_tools,
            frozenset() if manager is None else manager.configured_exposures(),
            manager is None or manager.auto_enable_codemode,
            hidden,
        )
        kept, search, wanted, shown, presented = select(groups, offer)
        groups = [(name, _shown(tools, kept, shown)) for name, tools in groups]
        mcp_tools = _shown(mcp_tools, kept, shown)
    groups.append((mcp_extension, mcp_tools))
    listed: tuple[PromptSection, ...] = ()
    if sections and manager is not None and manager.servers_section():
        # Listed from the configuration: a server is known before it
        # connects, so a workspace without one adds no section (and,
        # without tools, no agent).
        listed = (_servers_section(manager),)
        host.lists_servers = True
    chosen = {} if builtins is None else builtins(kept)
    unit = None
    if wanted:
        unit = codemode_unit(
            settings,
            codemode or CodemodeChoice(),
            {*taken, *chosen, *hidden},
            {str(name) for name in activated},
            mcp_tools,
            stream,
            presented.scripted,
        )
        host.codemode = unit is not None
    presented, rounds, bound_hidden = _presentation(presented, coded=unit is not None)
    host.hidden = presented.hidden | (
        presented.scripted if unit is not None else frozenset()
    )
    host.presented, host.per_round = presented.descriptions, rounds is not None

    def present(tools: tuple[DurableTool, ...]) -> tuple[DurableTool, ...]:
        return _present(tools, presented, bound_hidden, rounds is not None)

    groups = [(name, present(tools)) for name, tools in groups]
    mcp_tools = present(mcp_tools)
    if chosen or sections:
        # First, as the ordinary session lists them: with an agent the
        # model is offered the registry's tools only.
        from pipy_harness.native.durable.tool_resolution import executable_tool

        registry.install(
            Extension(
                BUILTIN_EXTENSION,
                tools=present(
                    tuple(
                        executable_tool(r, callers=_callers(r)) for r in chosen.values()
                    )
                ),
                sections=sections,
            )
        )
    installed = _install(
        registry,
        groups,
        taken,
        search,
        listed,
        mcp_extension,
        unit,
        present,
    )
    # DE44v: the ordinary routes (``select``) run the extensions' hooks.
    installed = _bind_hooks(
        host,
        select is not None,
        registry,
        (workspace, settings, stream, flags),
        installed,
        chosen,
        bool(chosen or sections),
    )
    if installed or (host.hidden and (chosen or sections)):
        # A hidden built-in is callable by tools only, which only the
        # agent enforces (DE44zb).
        host.agent = AgentSource(registry, present=rounds)
    elif chosen or sections:
        # Only the built-in extension: no agent, unless the store's
        # history needs one (DE44p).
        host.history_agent = AgentSource(registry)


def _bind_hooks(
    host: HostAgent,
    ordinary: bool,
    registry: Registry[DurableTool],
    inputs: tuple[Path, SettingsManager, Callable[[str], None], Mapping[str, object]],
    installed: bool,
    chosen: Mapping[str, ToolRegistration],
    builtin: bool,
) -> bool:
    """The ordinary hooks (:func:`_bind_ordinary_hooks`), then the hook that
    fits the images of tool results. It is last, so it sees what the others
    leave (B38). It binds no agent by itself: without one only the built-in
    tools, whose ``read`` fits its images, and an SDK caller's own run."""
    from pipy_harness.native.durable.fit_images import fit_images_extension

    installed = _bind_ordinary_hooks(
        host, ordinary, registry, inputs, installed, chosen, builtin
    )
    if installed or builtin:
        registry.install(fit_images_extension(inputs[1].get_image_auto_resize))
    return installed


def _bind_ordinary_hooks(
    host: HostAgent,
    ordinary: bool,
    registry: Registry[DurableTool],
    inputs: tuple[Path, SettingsManager, Callable[[str], None], Mapping[str, object]],
    installed: bool,
    chosen: Mapping[str, ToolRegistration],
    builtin: bool,
) -> bool:
    """The ordinary routes' hooks and commands (DE44v; the explicit hosts,
    not ``ordinary``, bind none): the extensions' tool hooks become the
    ``pipy.hooks`` registry extension when any tool may be called
    (``installed`` extension tools or ``chosen`` built-ins), and with the
    ``builtin`` extension installed also for a provider-request or
    compaction hook (DE44z); whether the registry now installs any tool or
    hook."""
    from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

    if not ordinary:
        return installed
    assert host._runtime is not None
    workspace, settings, stream, flags = inputs
    if host.hooks is None:
        # Bound once per lifetime: a rebinding keeps them (DE44zh).
        host.hooks = OrdinaryHooks(
            host._runtime,
            HookContext(str(workspace), stream, dict(flags), settings.project_trusted),
        )
    extension = host.hooks.tool_extension()
    if extension is None:
        return installed
    # DE44z: a provider-request or compaction hook runs on every request,
    # so it binds an agent over the built-in extension also without tools.
    if not (installed or chosen or (builtin and host.hooks.needs_agent())):
        return installed
    registry.install(extension)
    return True


def _refuse_reserved(activated: set[object], mcp_extension: str) -> None:
    """The ordinary routes' own groups: an extension of their names is
    refused, not replaced."""
    from pipy_harness.native.durable.fit_images import FIT_IMAGES_EXTENSION
    from pipy_harness.native.durable.tool_search import TOOL_SEARCH_EXTENSION
    from pipy_harness.ordinary_hooks import HOOKS_EXTENSION

    reserved_names = (
        FIT_IMAGES_EXTENSION,
        BUILTIN_EXTENSION,
        mcp_extension,
        TOOL_SEARCH_EXTENSION,
        HOOKS_EXTENSION,
    )
    for owner in activated:
        if owner in reserved_names:
            raise ValueError(f"extension name {owner!r} is reserved")


def _mcp_enabled(
    settings: SettingsManager,
    resources: RuntimeResourceOptions | None,
    mcp: bool | None,
) -> bool:
    if mcp is not None:
        return mcp
    configured = settings.builtin_extension_enabled("mcp")
    if resources is None:
        return configured
    return resources.mcp_enabled(configured=configured)


def _install(
    registry: Registry[DurableTool],
    groups: list[tuple[str, tuple[DurableTool, ...]]],
    taken: set[str],
    search: bool | None,
    listed: tuple[PromptSection, ...] = (),
    mcp_extension: str = MCP_EXTENSION,
    unit: Extension[DurableTool] | None = None,
    present: Callable[[tuple[DurableTool, ...]], tuple[DurableTool, ...]] | None = None,
) -> bool:
    """Install each nonempty group as an extension of its name (the MCP
    one with the ``listed`` servers section, only when it has tools), the
    ``codemode`` ``unit``, then ``tool-search`` (``search``: see
    :data:`Select`); whether any tool is, so a configured server alone
    binds no agent."""
    installed = False
    for name, tools in groups:
        if tools:
            extra = listed if name == mcp_extension else ()
            registry.install(Extension(name, tools=tools, sections=extra))
            installed = True
    if unit is not None:
        registry.install(unit)
        installed = True
    if search is not False and _offer_tool_search(
        registry, taken, always=search is True, present=present
    ):
        installed = True
    return installed


def _servers_section(manager: McpManager) -> PromptSection:
    """The ``mcp_servers`` section the ordinary session adds (Pi's MCP
    extension): the servers whose tools are not declared, rendered per
    request from the servers as they are then."""
    from pipy_harness.native.mcp.servers_section import MCP_SERVERS_SECTION

    async def render(_prompt: object) -> str | None:
        return manager.servers_section()

    return PromptSection(MCP_SERVERS_SECTION, render)


def _offer_tool_search(
    registry: Registry[DurableTool],
    taken: set[str],
    *,
    always: bool = False,
    present: Callable[[tuple[DurableTool, ...]], tuple[DurableTool, ...]] | None = None,
) -> bool:
    """Install the ``tool-search`` extension last when a deferred tool is
    registered (DE34 decision 7), so the model can load it, or ``always``
    (DE44l: the ordinary selection declares ``tool_search``). A workspace
    tool named ``tool_search`` or an extension named ``tool-search`` keeps
    its place: the host installs no second one (DE34 decision 23). Whether
    it installed one."""
    from pipy_harness.native.durable.tool_search import (
        TOOL_SEARCH_EXTENSION,
        TOOL_SEARCH_TOOL_NAME,
        tool_search_extension,
    )

    snapshot = registry.snapshot()
    if (
        not (always or any(tool.deferred for _, tool in snapshot.tools()))
        or TOOL_SEARCH_TOOL_NAME in taken
        or snapshot.extension(TOOL_SEARCH_EXTENSION) is not None
    ):
        return False
    extension = tool_search_extension()
    if present is not None:
        # As the ordinary loadout presents the declared ``tool_search``
        # (DE44zb); hidden, the model-only tool is unreachable.
        tools = present(extension.tools)
        if not tools:
            return False
        extension = Extension(extension.name, tools=tools)
    registry.install(extension)
    return True


def _fresh(tools: list[DurableTool], taken: set[str]) -> tuple[DurableTool, ...]:
    """The tools whose name no earlier one has (extensions before MCP, as
    an ordinary session leaves out an MCP tool an extension tool names)."""
    fresh = []
    for tool in tools:
        if tool.name not in taken:
            taken.add(tool.name)
            fresh.append(tool)
    return tuple(fresh)


def diagnostic_line(message: str) -> str:
    """``message`` as one diagnostic of this program. A reference's line and
    an extension refusal carry the ordinary prefix already (DE44t)."""
    return message if message.startswith("pipy: ") else f"pipy: {message}"


def _stderr(message: str) -> None:
    sys.stderr.write(f"{diagnostic_line(message)}\n")
    sys.stderr.flush()


def _line(notify: Callable[[str], None]) -> Callable[[str], None]:
    """``notify`` given each message as one line without control characters
    (a server's or an extension's text may hold terminal sequences)."""
    from pipy_harness.native.session_tree_commands import sanitize_label_text

    def write(message: str) -> None:
        notify(" ".join(sanitize_label_text(str(message)).split()))

    return write


def _activate(
    workspace: Path,
    settings: SettingsManager,
    stream: Callable[[str], None],
    resources: RuntimeResourceOptions | None = None,
    reserved: tuple[str, ...] | None = None,
    preloaded: ExtensionActivationBatch | None = None,
) -> _ExtensionRuntime:
    from pipy_harness.native.durable.tool_execution import builtin_registrations
    from pipy_harness.native.extension_hooks import _activate_workspace_extensions
    from pipy_harness.native.package_runtime import (
        compose_package_runtime,
        report_disabled_packages,
    )
    from pipy_harness.native.resources import WorkspaceResources

    trusted = settings.project_trusted
    package_roots = compose_package_runtime(
        settings, workspace, install_theme_registry=False
    )
    report_disabled_packages(package_roots, stream)
    # The ordinary command line's ``-ne`` drops discovered and package
    # extensions and keeps ``-e`` paths (``cli`` resource loading).
    discovered = resources is None or not resources.no_extensions
    return _activate_workspace_extensions(
        workspace,
        WorkspaceResources.discover(
            workspace, package_roots=package_roots, include_workspace_defaults=trusted
        ),
        tuple(builtin_registrations()) if reserved is None else reserved,
        package_roots=package_roots.extensions if discovered else (),
        extension_patterns=settings.get_extensions_patterns(),
        explicit_extension_paths=() if resources is None else resources.extension_paths,
        include_default_extensions=discovered,
        include_workspace_defaults=trusted,
        preloaded=preloaded,
        diagnostic=stream,
    )


def _flags(
    runtime: _ExtensionRuntime, resources: RuntimeResourceOptions | None
) -> Mapping[str, object]:
    """The extension flags of the command line's tokens."""
    from pipy_harness.native.extensions.flag_tokens import (
        parse_extension_flag_tokens,
    )

    tokens = () if resources is None else resources.extension_flag_tokens
    flags, error = parse_extension_flag_tokens(runtime.flags, tokens)
    if error is not None:
        # The ordinary startup refuses an unknown extension flag the same way.
        raise ValueError(error)
    return flags


def _extension_tools(
    runtime: _ExtensionRuntime,
    settings: SettingsManager,
    stream: Callable[[str], None],
    flags: Mapping[str, object],
    hidden: dict[str, ToolPort] | None = None,
    *,
    reaching: bool = False,
) -> list[tuple[str, list[DurableTool]]]:
    from pipy_harness.native.durable.tool_adapters import extension_tool, storable
    from pipy_harness.native.repl.execution_projections import (
        build_projected_extension_tool_port,
    )

    notify = stream
    grouped: dict[str, list[DurableTool]] = {}
    for registered in runtime.tools:
        port = build_projected_extension_tool_port(
            registered,
            has_ui=False,
            notify_sink=lambda _level, text: notify(text),
            set_active_tools=lambda _generation, _names: False,
            get_all_tools=lambda: [],
            flags=dict(flags),
            project_trusted=settings.project_trusted,
        )
        tool = extension_tool(registered, port, reaching=reaching)
        if tool is not None and not storable(tool.definition):
            stream(f"Extension tool {tool.name} is not available: {UNSTORABLE}")
        elif tool is not None:
            grouped.setdefault(registered.extension, []).append(tool)
        elif hidden is not None:
            hidden.setdefault(port.definition.name, port)
    return list(grouped.items())


def _mcp(
    workspace: Path,
    settings: SettingsManager,
    runtime: _ExtensionRuntime,
    options: McpOptions | None,
    stream: Callable[[str], None],
    host: HostAgent,
) -> McpManager | None:
    """The started MCP manager, ``None`` when an extension replaced
    ``/mcp``; ``host`` follows the tools it publishes."""
    from pipy_harness.native.mcp.config import load_mcp_config
    from pipy_harness.native.mcp.connection import create_default_transport
    from pipy_harness.native.mcp.credentials import (
        McpOAuthCredentialStore,
        mcp_auth_path,
    )
    from pipy_harness.native.mcp.log import McpServerLog, mcp_log_path
    from pipy_harness.native.mcp.manager import McpManager, update_config_file
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.mcp.readiness import STARTUP_WAIT_SECONDS
    from pipy_harness.native.repl.mcp_loading import provider_token
    from pipy_harness.native.repl.mcp_session import mcp_command_owner
    from pipy_harness.native.version_check import pipy_version

    if mcp_command_owner(runtime.commands) is not None:
        # An extension replaced ``/mcp`` and with it the built-in MCP.
        return None
    options = options or McpOptions()
    config_home = settings.global_path.parent

    published = host._published

    def publish(tools: Mapping[str, ToolPort]) -> tuple[str, ...]:
        published.clear()
        published.update(tools)
        host.publications += 1
        return ()

    manager = McpManager(
        config=(options.load_config or load_mcp_config)(
            config_home=config_home,
            cwd=workspace,
            project_trusted=settings.project_trusted,
        ),
        cwd=workspace,
        client_version=pipy_version(),
        publish_tools=publish,
        log=McpServerLog(options.log_path or mcp_log_path(config_home)),
        create_transport=options.create_transport or create_default_transport,
        update_config=options.update_config or update_config_file,
        credentials=options.credentials
        or McpOAuthCredentialStore(mcp_auth_path(config_home)),
        provider_token=provider_token(None),
        registered=runtime.mcp_servers.list,
    )
    try:
        manager.start()
        wait = options.startup_wait_seconds
        if wait is None:
            wait = STARTUP_WAIT_SECONDS
        if not manager.wait_for_startup(timeout=wait) and (
            names := still_connecting(manager)
        ):
            stream(
                f"MCP servers still connecting after {wait:g} s: {names}. Their "
                "tools are missing until the session is opened again."
            )
        manager.deliver_notices(lambda _level, text: stream(text))
    except BaseException:
        manager.close()
        raise
    return manager


UNSTORABLE = "its schema has a number a durable session cannot store exactly."


def still_connecting(manager: McpManager) -> str:
    """The names of the servers the startup wait gave up on."""
    from pipy_harness.native.mcp.manager import describe_state

    return ", ".join(
        status.entry.name
        for status in manager.servers()
        if describe_state(status) in ("starting", "connecting…")
    )


def _published_tools(
    manager: McpManager | None, published: Mapping[str, ToolPort]
) -> tuple[Mapping[str, ToolPort], Mapping[str, Mapping[str, Any]]]:
    """The tools ``manager`` publishes now, with its servers' entries."""
    if manager is None:
        return {}, {}
    with manager.publications_held():
        ports = dict(published)
        entries = {
            status.entry.name: status.entry.config for status in manager.servers()
        }
    return ports, entries


def _shown(
    tools: tuple[DurableTool, ...], kept: frozenset[str], shown: Mapping[str, bool]
) -> tuple[DurableTool, ...]:
    """The ``kept`` tools, those in ``shown`` callable by the model and by
    tools, deferred or not as it says (the same registration)."""
    return tuple(
        replace(t, callers=None, deferred=shown[t.name]) if t.name in shown else t
        for t in tools
        if t.name in kept
    )


def _label(port: ToolPort) -> object:
    """An MCP tool port's title (``McpToolPort.label``); the resource tools
    have none."""
    return getattr(port, "label", None)


def _callers(registration: ToolRegistration) -> tuple[Caller, ...] | None:
    """Who may call a built-in or SDK caller's registration: a
    ``model-only`` port the model alone, as the ordinary loop never lets
    other tools or scripts call it (DE44zb review round 3)."""
    if registration.port.definition.exposure == "model-only":
        return ("model",)
    return None


def _present(
    tools: tuple[DurableTool, ...],
    presented: Presented,
    hidden: frozenset[str],
    rounds: bool = False,
) -> tuple[DurableTool, ...]:
    """``tools`` as the ordinary loadout presents them (DE44zb): with the
    description it gives, and a ``hidden`` one callable by tools only (one
    the model alone may call is then unreachable, as in the ordinary
    session, and not bound). Presented per round (``rounds``, DE44zj), each
    is bound with its own declaration, so a request may declare it with its
    round's description (the generation presents each round) and a run
    bound before the presenter keeps its tools."""
    from pipy_harness.native.durable.tool_adapters import presented_tool

    found = []
    for tool in tools:
        description = presented.descriptions.get(tool.name)
        if rounds and tool.registration is not None:
            source = getattr(tool.registration.port, "source_definition", None)
            own = (tool.definition if source is None else source).description
            tool = presented_tool(tool, own, presentable=True)
        elif description is not None and description != tool.definition.description:
            tool = presented_tool(tool, description)
        if tool.name in hidden:
            # A tool only the model may call is unreachable once hidden.
            if tool.callers is not None and "tools" not in tool.callers:
                continue
            tool = replace(tool, callers=("tools",), deferred=False)
        found.append(tool)
    return tuple(found)


def _mcp_tools(
    ports: Mapping[str, ToolPort],
    entries: Mapping[str, Mapping[str, Any]],
    notify: Callable[[str], None],
    resources: bool = False,
) -> list[DurableTool]:
    """The registry tools of the MCP tools and, with ``resources`` (the
    ordinary routes, DE44y), of the resource tools, in the manager's order
    (each server's tools, then the resource tools). ``notify`` names a tool
    whose declaration cannot be stored: the session does not offer it."""
    from pipy_harness.native.durable.tool_adapters import (
        mcp_resource_tool,
        mcp_tool,
        storable,
    )
    from pipy_harness.native.mcp.config import get_mcp_tool_exposure
    from pipy_harness.native.mcp.tools import McpToolPort

    tools = []
    for port in ports.values():
        if not isinstance(port, McpToolPort):
            # The resource tools; the explicit hosts bind none.
            found = mcp_resource_tool(port) if resources else None
            if found is not None:
                tools.append(found)
            continue
        config = entries.get(port.server)
        exposure = None if config is None else get_mcp_tool_exposure(config, port.tool)
        try:
            tool = mcp_tool(port, exposure)
        except ValueError:
            continue
        if tool is not None and not storable(tool.definition):
            notify(f"MCP tool {tool.name} is not available: {UNSTORABLE}")
        elif tool is not None:
            tools.append(tool)
    return tools


__all__ = ["HostAgent", "Presented", "open_host_agent"]
