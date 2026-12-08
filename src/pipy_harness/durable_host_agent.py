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
commands, hooks, providers and UI are not part of the durable hosts, and a
tool's ``ctx`` has no UI. MCP resource tools are not registry tools.

The host owns the result and closes it after the product session closed
(:meth:`HostAgent.close`): the MCP servers stop and the activated
extensions are disposed.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.registry import Extension, Registry

if TYPE_CHECKING:
    from pipy_harness.native.extensions.contracts import _ExtensionRuntime
    from pipy_harness.native.mcp.manager import McpManager
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.native.tools.base import ToolPort

MCP_EXTENSION = "mcp"


@dataclass
class HostAgent:
    """The agent source of one durable host and what keeps its tools alive."""

    agent: AgentSource | None = None
    _manager: McpManager | None = None
    _runtime: _ExtensionRuntime | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def close(self) -> None:
        """Stop the MCP servers and dispose the extensions; once."""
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
) -> HostAgent:
    """Activate the workspace's extensions and start its MCP servers, and
    return the agent source over their tools (``None`` when there is none).

    Diagnostics (an extension that fails to activate, a server that does not
    start) and what an extension tool notifies go to ``notify`` as one line
    each, also from tool threads; they never stop the host. The default
    writes ``pipy: <line>`` to stderr; a host that paints on stderr (the
    TUI) passes its own sink.
    """
    stream = _line(_stderr if notify is None else notify)
    host = HostAgent()
    try:
        runtime = _activate(workspace, settings, stream)
        host._runtime = runtime
        registry: Registry[DurableTool] = Registry()
        taken: set[str] = set()
        installed = False
        for name, tools in _extension_tools(runtime, settings, stream):
            fresh = _fresh(tools, taken)
            if fresh:
                registry.install(Extension(name, tools=fresh))
                installed = True
        manager, ports, exposures = _mcp(
            workspace, settings, runtime, mcp_options, stream
        )
        host._manager = manager
        mcp_tools = _fresh(_mcp_tools(ports, exposures), taken)
        if mcp_tools:
            registry.install(Extension(MCP_EXTENSION, tools=mcp_tools))
            installed = True
        _offer_tool_search(registry, taken)
        if installed:
            host.agent = AgentSource(registry)
    except BaseException:
        host.close()
        raise
    return host


def _offer_tool_search(registry: Registry[DurableTool], taken: set[str]) -> None:
    """Install the ``tool-search`` extension last when a deferred tool is
    registered (DE34 decision 7), so the model can load it. A workspace tool
    named ``tool_search`` or an extension named ``tool-search`` keeps its
    place: the host installs no second one (DE34 decision 23)."""
    from pipy_harness.native.durable.tool_search import (
        TOOL_SEARCH_EXTENSION,
        TOOL_SEARCH_TOOL_NAME,
        tool_search_extension,
    )

    snapshot = registry.snapshot()
    if (
        not any(tool.deferred for _, tool in snapshot.tools())
        or TOOL_SEARCH_TOOL_NAME in taken
        or snapshot.extension(TOOL_SEARCH_EXTENSION) is not None
    ):
        return
    registry.install(tool_search_extension())


def _fresh(tools: list[DurableTool], taken: set[str]) -> tuple[DurableTool, ...]:
    """The tools whose name no earlier one has (extensions before MCP, as
    an ordinary session leaves out an MCP tool an extension tool names)."""
    fresh = []
    for tool in tools:
        if tool.name not in taken:
            taken.add(tool.name)
            fresh.append(tool)
    return tuple(fresh)


def _stderr(message: str) -> None:
    sys.stderr.write(f"pipy: {message}\n")
    sys.stderr.flush()


def _line(notify: Callable[[str], None]) -> Callable[[str], None]:
    """``notify`` given each message as one line."""

    def write(message: str) -> None:
        notify(" ".join(str(message).split()))

    return write


def _activate(
    workspace: Path, settings: SettingsManager, stream: Callable[[str], None]
) -> _ExtensionRuntime:
    from pipy_harness.native.durable.tool_execution import builtin_registrations
    from pipy_harness.native.extension_hooks import _activate_workspace_extensions
    from pipy_harness.native.package_runtime import compose_package_runtime
    from pipy_harness.native.resources import WorkspaceResources

    trusted = settings.project_trusted
    package_roots = compose_package_runtime(
        settings, workspace, install_theme_registry=False
    )
    resources = WorkspaceResources.discover(
        workspace, package_roots=package_roots, include_workspace_defaults=trusted
    )
    return _activate_workspace_extensions(
        workspace,
        resources,
        tuple(builtin_registrations()),
        package_roots=package_roots.extensions,
        extension_patterns=settings.get_extensions_patterns(),
        include_workspace_defaults=trusted,
        diagnostic=stream,
    )


def _extension_tools(
    runtime: _ExtensionRuntime, settings: SettingsManager, stream: Callable[[str], None]
) -> list[tuple[str, list[DurableTool]]]:
    from pipy_harness.native.durable.tool_adapters import extension_tool
    from pipy_harness.native.extensions.flag_tokens import (
        parse_extension_flag_tokens,
    )
    from pipy_harness.native.repl.execution_projections import (
        build_projected_extension_tool_port,
    )

    flags, _ = parse_extension_flag_tokens(runtime.flags, ())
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
        tool = extension_tool(registered, port)
        if tool is not None:
            grouped.setdefault(registered.extension, []).append(tool)
    return list(grouped.items())


def _mcp(
    workspace: Path,
    settings: SettingsManager,
    runtime: _ExtensionRuntime,
    options: McpOptions | None,
    stream: Callable[[str], None],
) -> tuple[McpManager | None, Mapping[str, ToolPort], Mapping[str, Mapping[str, Any]]]:
    from pipy_harness.native.mcp.config import load_mcp_config
    from pipy_harness.native.mcp.connection import create_default_transport
    from pipy_harness.native.mcp.credentials import (
        McpOAuthCredentialStore,
        mcp_auth_path,
    )
    from pipy_harness.native.mcp.log import McpServerLog, mcp_log_path
    from pipy_harness.native.mcp.manager import McpManager, update_config_file
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.repl.mcp_loading import provider_token
    from pipy_harness.native.repl.mcp_session import mcp_command_owner
    from pipy_harness.native.version_check import pipy_version

    if not settings.builtin_extension_enabled("mcp") or (
        mcp_command_owner(runtime.commands) is not None
    ):
        return None, {}, {}
    options = options or McpOptions()
    config_home = settings.global_path.parent
    published: dict[str, ToolPort] = {}

    def publish(tools: Mapping[str, ToolPort]) -> tuple[str, ...]:
        published.clear()
        published.update(tools)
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
        manager.wait_for_startup(timeout=options.startup_wait_seconds)
        with manager.publications_held():
            ports = dict(published)
            entries = {
                status.entry.name: status.entry.config for status in manager.servers()
            }
        manager.deliver_notices(lambda _level, text: stream(text))
    except BaseException:
        manager.close()
        raise
    return manager, ports, entries


def _mcp_tools(
    ports: Mapping[str, ToolPort], entries: Mapping[str, Mapping[str, Any]]
) -> list[DurableTool]:
    from pipy_harness.native.durable.tool_adapters import mcp_tool
    from pipy_harness.native.mcp.config import get_mcp_tool_exposure
    from pipy_harness.native.mcp.tools import McpToolPort

    tools = []
    for port in ports.values():
        if not isinstance(port, McpToolPort):
            continue  # The resource tools are not registry tools.
        config = entries.get(port.server)
        exposure = None if config is None else get_mcp_tool_exposure(config, port.tool)
        try:
            tool = mcp_tool(port, exposure)
        except ValueError:
            continue
        if tool is not None:
            tools.append(tool)
    return tools


__all__ = ["HostAgent", "open_host_agent"]
