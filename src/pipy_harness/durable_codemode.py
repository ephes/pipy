"""Durable codemode in the durable hosts (DE38c1).

Pi durable 1.5.0 (pin ``f9a26365``) ``codemode/codemode.ts``
(``createCodemodeExtension``): the ``codemode`` tool, its two hidden model
tools unless ``models === false``, and the ``codemode`` section, installed
as one extension. The coding agent registers code mode when a selection
names it (``--tools``, ``defaultTools``) or its MCP discovery activates it
for a ``codemode`` server (``autoEnableCodemode``); pipy's ordinary session
also needs the optional WASI runtime (its probe).

:func:`codemode_unit` builds that extension for a durable host
(``durable_host_agent.open_host_agent``): the scripts' ``models`` answer
from the host's catalog state and run the paid calls through the host's
native transports (:func:`model_services`: ``TypedModelCatalog`` over
``ProviderCatalogState`` and ``host_model_operations``), unless the
host's choice turns ``models`` off. Nothing is installed, and no catalog
or operations port is built, when a workspace tool or extension already
has one of the unit's names (the workspace keeps its name, the host
reports it) or the runtime probe fails (reported as the ordinary session
reports it). Which hosts want the unit is theirs to decide
(:func:`explicit_wanted` for the explicit hosts, ``ordinary_catalog`` for
the ordinary routes). See ``docs/specs/2026-12-09-durable-de38-slices.md``
(DE38c1).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pipy_harness.native.durable.codemode_model_tools import (
    CLASSIFY_TOOL,
    GENERATE_IMAGES_TOOL,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_EXTENSION,
    CODEMODE_TOOL_NAME,
)

if TYPE_CHECKING:
    from pipy_harness.native.catalog_types import ModelCatalogPort
    from pipy_harness.native.codemode.runtime import CodemodePaths
    from pipy_harness.native.durable.codemode_discovery import CodemodeNamespace
    from pipy_harness.native.durable.generation_agent import DurableTool
    from pipy_harness.native.durable.registry import Extension
    from pipy_harness.native.mcp.manager import McpManager
    from pipy_harness.native.model_operations import ModelOperationsPort
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.settings import SettingsManager

# The tool names the unit installs: a workspace tool with one of them keeps
# it, and the unit is not installed.
UNIT_TOOL_NAMES = (CODEMODE_TOOL_NAME, CLASSIFY_TOOL, GENERATE_IMAGES_TOOL)


@dataclass(frozen=True, slots=True)
class CodemodeChoice:
    """The host's options for the unit (Pi ``CodemodeExtensionOptions``
    without ``mode``): ``models`` gives scripts the ``models`` functions
    (default on), ``inline_budget`` replaces the ``codemode.inlineBudget``
    setting (``None``: the setting). ``api_key`` is the session's runtime
    key (``--api-key``, an SDK profile's ``runtime_api_key``), which the
    scripts' catalog and paid calls use for ``api_key_provider`` alone, as
    the session's own catalog does; it is never shown."""

    models: bool = True
    inline_budget: float | None = None
    api_key: str | None = field(default=None, repr=False)
    api_key_provider: str | None = None


def model_services(
    api_key: str | None = None, api_key_provider: str | None = None
) -> tuple[ModelCatalogPort, ModelOperationsPort]:
    """The host's typed catalog and model operations port over one
    ``ProviderCatalogState`` of the process environment and the session's
    runtime key for its provider (DE38a2 decision 1, DE38b1 decision 1).
    Tests replace this function."""
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.catalog_types import TypedModelCatalog
    from pipy_harness.native.model_operation_hosts import host_model_operations

    state = ProviderCatalogState(env=dict(os.environ), runtime_api_key=api_key or None)
    if api_key and api_key_provider:
        # The catalog's spelling of the provider, as the session resolves
        # its startup row (provider names match without case).
        rows = state.models_for(api_key_provider)
        state.runtime_api_key_provider = (
            rows[0].provider_name if rows else api_key_provider
        )
    return TypedModelCatalog(state), host_model_operations(state)


def runtime_paths() -> CodemodePaths | None:
    """The sandbox the scripts run in (``None``: the installed runtime).
    Tests replace this function."""
    return None


def runtime_available(notify: Callable[[str], None]) -> bool:
    """The ordinary session's probe of the optional runtime; when it fails,
    its warning goes to ``notify``."""
    from pipy_harness.native.codemode import selftest

    result = selftest.availability()
    if not result.available:
        reason = " ".join((result.reason or "self-test failed").split())[:300]
        notify(f"codemode unavailable: {reason}")
    return result.available


def explicit_wanted(
    settings: SettingsManager,
    resources: RuntimeResourceOptions | None,
    manager: McpManager | None,
    mcp_tools: Sequence[DurableTool],
) -> bool:
    """Whether an explicit host installs the unit: the ``codemode`` built-in
    extension is on and an MCP tool is reachable only from scripts while
    ``autoEnableCodemode`` is on (as the explicit hosts install
    ``tool-search`` for a deferred tool)."""
    configured = settings.builtin_extension_enabled(CODEMODE_TOOL_NAME)
    enabled = (
        configured
        if resources is None
        else resources.builtin_extension_enabled(
            CODEMODE_TOOL_NAME, configured=configured
        )
    )
    return (
        enabled
        and manager is not None
        and manager.auto_enable_codemode
        and any(tool.callers == ("tools",) for tool in mcp_tools)
    )


def codemode_unit(
    settings: SettingsManager,
    choice: CodemodeChoice,
    taken: Collection[str],
    extensions: Collection[str],
    mcp_tools: Sequence[DurableTool],
    notify: Callable[[str], None],
) -> Extension[DurableTool] | None:
    """The ``codemode`` extension, or ``None`` (reported to ``notify``):
    a tool of ``taken`` or an extension of ``extensions`` has one of its
    names, or the runtime is unavailable."""
    clash = [name for name in UNIT_TOOL_NAMES if name in taken]
    if CODEMODE_EXTENSION in extensions:
        clash.append(f"extension {CODEMODE_EXTENSION}")
    if clash:
        notify(
            "codemode is not installed: the workspace already has " + ", ".join(clash)
        )
        return None
    if not runtime_available(notify):
        return None
    from pipy_harness.native.durable.codemode_tool import (
        CodemodeToolOptions,
        codemode_extension,
    )

    catalog, operations = (
        model_services(choice.api_key, choice.api_key_provider)
        if choice.models
        else (None, None)
    )
    budget = (
        settings.get_codemode_inline_budget()
        if choice.inline_budget is None
        else choice.inline_budget
    )
    return codemode_extension(
        CodemodeToolOptions(
            namespaces=_namespaces(mcp_tools),
            inline_budget=budget,
            paths=runtime_paths(),
            models=catalog,
            operations=operations,
        )
    )


def _namespaces(tools: Sequence[DurableTool]) -> tuple[CodemodeNamespace, ...]:
    """The MCP servers' namespaces (``mcp__<server>``, prefix
    ``mcp__<server>__``) with their description and instructions."""
    from pipy_harness.native.durable.codemode_discovery import CodemodeNamespace

    found: dict[str, CodemodeNamespace] = {}
    for tool in tools:
        namespace = tool.registration.port.definition.namespace
        if namespace is None or namespace.name in found:
            continue
        found[namespace.name] = CodemodeNamespace(
            namespace.name,
            namespace.name + "__",
            namespace.description,
            namespace.instructions,
        )
    return tuple(found.values())


__all__ = [
    "UNIT_TOOL_NAMES",
    "CodemodeChoice",
    "codemode_unit",
    "explicit_wanted",
    "model_services",
    "runtime_available",
    "runtime_paths",
]
