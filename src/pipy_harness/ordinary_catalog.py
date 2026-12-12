"""The ordinary tool catalog on the durable routes (DE44l).

An ordinary session's tools are the built-in tools, the tools its
extensions register and the tools of its MCP servers, narrowed by
``--tools``, ``--exclude-tools``, ``--no-builtin-tools``, ``--no-tools`` and
the ``defaultTools`` setting. Under the durable policy the ordinary routes
(print, JSON, RPC, TUI and the ordinary SDK) bind that catalog once, when a
session is created or opened, through the explicit durable host's adapters
(``durable_host_agent.open_host_agent``, ``tool_adapters``): extension tools
are registry tools of their extension, MCP tools of the ``pipy.mcp``
extension, and ``tool_search`` comes with the ``tool-search`` extension
(DE34d). With
any of them the selected built-in tools are registry tools too (of the
``pipy.builtin`` extension, first): with an agent the durable generation
offers the model the registry's tools only.

The selection is the ordinary one: :class:`NativeToolCapabilities` is built
over the same ports, filter options and ``defaultTools`` reader as the
ordinary session's, and the binding keeps

* a tool the model calls directly (built-in, extension, ``direct`` MCP
  tool, the MCP resource tools; DE44y) when the ordinary selection declares
  it, and a deferred or code-mode tool the selection names, declared from
  the start as the ordinary session declares it (DE44y),
* a ``deferred`` tool when the ordinary filters keep it registered and the
  selection declares ``tool_search``, which reaches it, and
* with code mode, or an extension tool that declares ``reaches_tools``
  (DE44y), every tool the filters keep registered that scripts and
  ``ctx.execute_tool`` reach (``codemode`` MCP tools, deferred tools).

``tool_search`` is installed exactly when the ordinary selection declares
it (with the ``tool-search`` extension, DE34d). Durable code mode (DE38c1,
``durable_codemode``) is installed where the ordinary session registers
its built-in ``codemode``: the selection names it (``--tools``,
``defaultTools``) or a ``codemode`` MCP server activates it
(``autoEnableCodemode``), the ``codemode`` built-in extension is on (the
ordinary SDK: its ``codemode`` option) and the filters keep it, no other
tool owns the name and the runtime probe passes.

What the binding cannot keep refuses by name before any store write
(``DurableOrdinaryUnsupported``): code mode under ``codemode.mode``
``"only"``, an activated extension that registers hooks other than
``tool_call``, ``tool_result`` and ``input`` (those run through
``ordinary_hooks``, DE44v) and an extension tool with ``prepare_loadout``
(``reaching_tools``: it changes what the model sees while declared). The
project trust is resolved as
the ordinary startup resolves it, a global extension's ``project_trust``
decision included, and the extensions that decision activated are
finalized, not activated again (DE44u). The catalog is bound per run (DE44p): an
open whose selection, extensions or MCP servers differ from the store's
rebinds the store at its next run boundary
(``native/durable/catalog_rebinding.py``); a store whose history carries
``pi.system`` entries continues with an agent (``history_agent``) also when
the selection binds none, so its next run plans the transition.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.durable_codemode import CodemodeChoice
from pipy_harness.durable_host_agent import HostAgent, McpOffer, open_host_agent
from pipy_harness.native.durable.prompt import PromptInput, PromptSection
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    builtin_registrations,
)

if TYPE_CHECKING:
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
    from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
    from pipy_harness.native.extensions.contracts import ExtensionActivationBatch
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.session_builtins import CodemodeOptions
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.native.tool_capabilities import ToolFilterOptions
    from pipy_harness.native.tool_renderer_lookup import ToolRendererLookup
    from pipy_harness.native.tools.base import ToolPort
    from pipy_harness.ordinary_events import Observe
    from pipy_harness.ordinary_hooks import OrdinaryHooks

TOOL_SEARCH = "tool_search"
CODEMODE = "codemode"
# The MCP tools' extension on the ordinary routes: in the ``pipy.``
# namespace with ``pipy.builtin``, apart from a workspace extension ``mcp``.
MCP_EXTENSION = "pipy.mcp"


@dataclass
class OrdinaryCatalog:
    """The bound catalog and the host that keeps its tools alive.

    ``tools`` are the built-in registrations (``None``: all seven, as DE44i
    binds them), ``host.agent`` the extension and MCP tools, ``declared``
    the ports the ordinary system prompt lists, ``settings`` the settings
    it was bound under (a route's provider profile reads the same ones).
    ``close`` after the product session closed (idempotent)."""

    tools: dict[str, ToolRegistration] | None
    host: HostAgent = field(default_factory=HostAgent)
    declared: dict[str, ToolPort] = field(default_factory=dict)
    settings: SettingsManager | None = None
    # The refusals' next action (``bind_catalog``'s ``suffix``).
    suffix: str = ""

    @property
    def agent(self) -> AgentSource | None:
        return self.host.agent

    @property
    def history_agent(self) -> AgentSource | None:
        """The agent a store whose history carries ``pi.system`` entries
        continues with when the selection binds none (DE44p)."""
        return self.host.agent or self.host.history_agent

    def command_names(self) -> frozenset[str]:
        """The extension commands (and ``/mcp``) a prompt names as a command."""
        return self.host.command_names()

    @property
    def hooks(self) -> OrdinaryHooks | None:
        """The bound ``input`` hooks and extension commands (DE44v)."""
        return self.host.hooks

    def start(self) -> None:
        """The route's lifetime opened: ``session_start`` once (DE44z)."""
        if self.host.hooks is not None:
            self.host.hooks.events.start()

    def observe(self) -> Observe | None:
        """The lifecycle observers of each delivered agent event (DE44z),
        ``None`` without one."""
        hooks = self.host.hooks
        if hooks is None or not hooks.events.observes():
            return None
        return hooks.events.observe

    def tool_renderers(self) -> ToolRendererLookup | None:
        """What draws the stored calls of the bound tools on the durable
        terminal and its line mode (DE44za), as the ordinary session draws
        stored calls (``published_tool_renderer_lookup``): every extension
        tool, with or without renderers, the resolvers extensions
        registered and the MCP tools' titles. ``None`` without extensions."""
        from pipy_harness.native.tool_renderer_lookup import ToolRendererLookup

        runtime = self.host._runtime
        if runtime is None:
            return None
        return ToolRendererLookup(
            tools={r.tool.name: r.tool for r in runtime.tools},
            # Every tool the servers published, also one the selection
            # leaves out (a stored call to it keeps its title).
            mcp_labels=dict(self.host.mcp_labels),
            resolvers=runtime.tool_renderers,
        )

    def hidden_providers(self) -> frozenset[str]:
        """The providers (lower case) an activated extension registers: the
        ordinary catalog shows the extension's models in place of the
        built-in rows of the same name (``ProviderCatalogState``), and a
        durable generation cannot run an extension's provider (DE44za)."""
        from pipy_harness.native.catalog_state import (
            _derive_extension_provider_overlay_maps,
        )

        runtime = self.host._runtime
        if runtime is None:
            return frozenset()
        shown, _ = _derive_extension_provider_overlay_maps(
            runtime.providers, runtime.unregistered_providers
        )
        return frozenset(shown)

    def refuse_provider(self, provider: str) -> None:
        """Refuse a route whose model is of a provider an extension
        registers (DE44za): the ordinary session would send its requests to
        the extension's provider, the durable one to the built-in wire."""
        if provider.lower() in self.hidden_providers():
            raise _refuse(
                "extension_providers",
                "pass -ne or disable the extension that registers the "
                f"provider {provider!r}, or choose a model of another provider "
                "(the ordinary session sends this model's requests to the "
                "extension's provider, which a durable session cannot run)",
                self.suffix,
            )

    def run_mcp(self, text: str, notify: Callable[[str, str], None]) -> bool:
        """Run ``text`` (``/mcp`` and its arguments) as the ordinary
        ``/mcp`` of a session without a UI (DE44za): no manager view, no
        browser, nothing to choose from (``McpCommand``), notices to
        ``notify``. Only the forms that change nothing (the status and the
        usage): ``login``, ``logout`` and ``reconnect`` change a server or
        its credentials, which a route would do before its store opened
        (print, JSON) or in a lifetime whose catalog does not take the
        change (line mode, DE44p). Whether it ran: ``False`` for another
        text, a changing form or without the built-in MCP (the ordinary
        session has no ``/mcp`` then)."""
        from pipy_harness.native.mcp.commands import McpCommand

        if not self.runs_mcp(text):
            return False
        manager, home = self.host._manager, self.host._mcp_home
        assert manager is not None and home is not None
        McpCommand(
            manager,
            config_home=home,
            notify=notify,
            select=lambda _title, _options: None,
            # Only a reconnect or a sign-in asks for it; neither runs here.
            ensure_discovery=lambda: None,
        ).run(text.partition(" ")[2])
        return True

    def runs_mcp(self, text: str) -> bool:
        """Whether :meth:`run_mcp` runs ``text``."""
        name, _, args = text.partition(" ")
        return (
            name == "/mcp"
            and self.host._manager is not None
            and self.host._mcp_home is not None
            and not mcp_changes_servers(args)
        )

    def close(self) -> None:
        self.host.close()


def mcp_changes_servers(args: str) -> bool:
    """Whether ``/mcp <args>`` is a form that changes a server
    (``McpCommand.run``: one of its actions with at most a server name);
    every other form shows the status or the usage."""
    from pipy_harness.native.mcp.commands import _ACTIONS

    words = args.split()
    return bool(words) and len(words) <= 2 and words[0] in _ACTIONS


def _refuse(capability: str, action: str, suffix: str) -> Exception:
    from pipy_harness.product_durable import DurableOrdinaryUnsupported

    return DurableOrdinaryUnsupported(capability, f"{action}, {suffix}")


def cli_catalog(
    args: Any,
    settings: SettingsManager,
    workspace: Path,
    suffix: str,
    *,
    notify: Callable[[str], None] | None = None,
    preloaded: ExtensionActivationBatch | None = None,
) -> OrdinaryCatalog:
    """The catalog of an ordinary command line (print, JSON, RPC, TUI):
    its tool flags as the ordinary command parses them (an invalid
    combination raises its ordinary ``ValueError``), its resource flags
    (``-e``, ``-ne``, ``--no-mcp``, extension flags) and ``settings``.
    ``preloaded`` is the batch the startup's ``project_trust`` decision
    activated, which the catalog finalizes (DE44u; it owns it)."""
    from pipy_harness.cli import (
        _resource_options_from_args,
        _tool_filter_options_from_args,
    )
    from pipy_harness.native.session_builtins import CodemodeOptions

    catalog = bind_catalog(
        workspace,
        settings,
        _tool_filter_options_from_args(args),
        _resource_options_from_args(args),
        suffix,
        notify=notify,
        offer_tool_search=True,
        # The command line offers code mode under its settings.
        codemode=CodemodeOptions(),
        preloaded=preloaded,
    )
    catalog.settings = settings
    return catalog


def bind_catalog(
    workspace: Path,
    settings: SettingsManager,
    options: ToolFilterOptions,
    resources: RuntimeResourceOptions,
    suffix: str,
    *,
    builtins: Mapping[str, ToolRegistration] | None = None,
    mcp: bool | None = None,
    mcp_options: McpOptions | None = None,
    notify: Callable[[str], None] | None = None,
    offer_tool_search: bool,
    codemode: CodemodeOptions | None = None,
    preloaded: ExtensionActivationBatch | None = None,
) -> OrdinaryCatalog:
    """Activate the extensions and start the MCP servers the ordinary
    session would, and bind the tools its selection offers.

    ``builtins`` are the built-in registrations (``None``: the production
    tools, whose selection reads ``defaultTools`` as the ordinary one does;
    a mapping is the SDK caller's, taken as given). ``mcp`` overrides
    whether MCP starts (the SDK's ``mcp`` argument). ``offer_tool_search``
    says whether the ordinary session offers ``tool_search``; ``codemode``
    whether it offers code mode, and with which options (``None``: it
    does not, as the ordinary SDK without its ``codemode`` option).
    ``preloaded``: see :func:`cli_catalog`."""
    registrations = dict(builtin_registrations() if builtins is None else builtins)
    if options.no_tools:
        # Nothing is registered: the extensions still activate (their hooks
        # refuse below), no MCP server starts.
        mcp = False
    select = _Selector(
        workspace,
        settings,
        options,
        resources,
        registrations,
        builtins is None,
        offer_tool_search,
        suffix,
        codemode,
    )
    host = open_host_agent(
        workspace,
        settings,
        mcp_options=mcp_options,
        notify=notify,
        resources=resources,
        mcp=mcp,
        select=select,
        builtins=select.builtins,
        sections=system_prompt_sections(),
        # The ordinary session reserves its own tools' names (the SDK
        # caller's included) against extension tools.
        reserved=tuple(registrations),
        mcp_extension=MCP_EXTENSION,
        codemode=None
        if codemode is None
        else CodemodeChoice(codemode.models, codemode.inline_budget),
        preloaded=preloaded,
    )
    try:
        _refuse_hooks(host, suffix)
        tools = select.builtins(None)
        ports: dict[str, ToolPort] = {n: r.port for n, r in tools.items()}
        if host.agent is not None:
            for _, tool in host.agent.registry.snapshot().tools():
                if _direct(tool) and tool.name in select.declared:
                    ports.setdefault(tool.name, _port(tool))
        if host.codemode:
            # Listed in the ordinary system prompt as the ordinary session
            # lists its built-in ``codemode`` (snippet and guidelines).
            from pipy_harness.native.tools.codemode import CodemodeTool

            ports.setdefault(CODEMODE, CodemodeTool())
        full = builtins is None and tools.keys() == registrations.keys()
        return OrdinaryCatalog(None if full else tools, host, ports, suffix=suffix)
    except BaseException:
        host.close()
        raise


class _Selector:
    """The host's ``select``: the ordinary selection over the tools the
    host found (``open_host_agent`` calls it once, also without any)."""

    def __init__(
        self,
        workspace: Path,
        settings: SettingsManager,
        options: ToolFilterOptions,
        resources: RuntimeResourceOptions,
        registrations: dict[str, ToolRegistration],
        production: bool,
        offer_tool_search: bool,
        suffix: str,
        codemode: CodemodeOptions | None = None,
    ) -> None:
        self._inputs = (workspace, settings, options, resources)
        self._suffix = suffix
        self._registrations = registrations
        self._production = production
        self._offer_tool_search = offer_tool_search
        self._codemode = codemode
        self.declared: frozenset[str] = frozenset()

    def __call__(
        self,
        groups: list[tuple[str, tuple[DurableTool, ...]]],
        offer: McpOffer,
    ) -> tuple[frozenset[str], bool | None, bool, dict[str, bool]]:
        workspace, settings, options, resources = self._inputs
        found = (*[t for _, tools in groups for t in tools], *offer.tools)
        owned = {name: r.port for name, r in self._registrations.items()}
        # Every extension tool, ``hidden`` ones included: in the ordinary
        # composition each owns its name against the built-in optional
        # tools and the MCP tools.
        extension_ports = {
            **offer.hidden_ports,
            **{t.name: _port(t) for _, tools in groups for t in tools},
        }
        others = owned.keys() | extension_ports.keys()
        codemode = self._wants_codemode(offer, others)
        declared, loadable, kept = _ordinary_selection(
            workspace,
            settings,
            options,
            resources,
            owned,
            self._production,
            extension_ports,
            {t.name: _port(t) for t in offer.tools},
            self._offer_tool_search,
            offer.exposures,
            offer.auto_enable_codemode,
        )
        # The built-in ``tool_search`` as the ordinary selection decides:
        # bound when it declares it and no other tool owns the name (a
        # caller's or extension's ``tool_search`` is its own tool, which
        # reaches nothing).
        search = TOOL_SEARCH in declared and TOOL_SEARCH not in others
        if not search:
            loadable = frozenset()
        listed = {
            name: port
            for name, port in extension_ports.items()
            if name in kept and name not in offer.hidden_ports
        }
        presenting = sorted(
            name for name, port in listed.items() if port.definition.prepare_loadout
        )
        if presenting:
            # A tool that presents other tools changes what the model sees
            # while it is declared (an extension's ``codemode``); the durable
            # agent does not plan that (DE44y limit).
            raise _refuse(
                "reaching_tools",
                "extension tools that present other tools ("
                + ", ".join(presenting)
                + ") cannot run in a durable session yet; exclude them with "
                "--exclude-tools",
                self._suffix,
            )
        caller = sorted(
            name
            for name, port in owned.items()
            if name in declared
            and (
                port.definition.reaches_tools is not None
                or port.definition.prepare_loadout is not None
            )
        )
        if caller:
            # An SDK caller's own tool that reaches or presents other tools
            # (a ``codemode`` the discovery activates, say): the durable
            # route runs that for extension tools only, the caller's calls
            # would be blocked ``incompatible`` (DE44y review round 2).
            raise _refuse(
                "reaching_tools",
                "SDK tools that reach or present other tools ("
                + ", ".join(caller)
                + ") cannot run in a durable session yet; leave them out of "
                "tools",
                self._suffix,
            )
        # A tool the model calls directly is kept when declared, one
        # ``tool_search`` can load when the binding can load it too (a
        # deferred tool), and a deferred or code-mode tool the selection
        # names is declared from the start, as the ordinary session declares
        # it (DE44y). A code-mode MCP tool the ordinary search can load is
        # bound deferred, so the durable ``tool_search`` loads it as the
        # ordinary one does (scripts still call it); an extension's
        # code-mode tool it could load refuses, since the binding has no
        # search route for it.
        shown: dict[str, bool] = {
            t.name: False for t in found if not _direct(t) and t.name in declared
        }
        shown.update(
            (t.name, True)
            for t in offer.tools
            if not (t.deferred or _direct(t) or t.name in shown) and t.name in loadable
        )
        reached = {
            t.name
            for t in found
            if t.name in shown
            or (t.name in declared if _direct(t) else t.deferred and t.name in loadable)
        }
        unreached = loadable - reached - owned.keys()
        if unreached:
            raise _refuse(
                "codemode",
                "tool_search could load extension code-mode tools ("
                + ", ".join(sorted(unreached))
                + "), which the durable tool_search cannot load; exclude them "
                "with --exclude-tools",
                self._suffix,
            )
        reaching = any(
            port.definition.reaches_tools is not None and name in reached
            for name, port in listed.items()
        )
        if codemode or reaching:
            # Scripts, and a tool that reaches other tools, call every tool
            # the filters keep registered (the ordinary ``ctx.tools``: the
            # declared tools and every code-mode or deferred one).
            reached |= {t.name for t in found if not _direct(t) and t.name in kept}
        self.declared = declared
        # A tool of the session's own (an SDK caller's) or a ``hidden``
        # extension tool owns its name: an MCP tool of that name is not
        # registered in the ordinary composition.
        return (
            frozenset(reached - owned.keys() - offer.hidden_ports.keys()),
            search,
            codemode,
            shown,
        )

    def _wants_codemode(self, offer: McpOffer, others: Collection[str]) -> bool:
        """Whether the ordinary session registers its built-in ``codemode``
        (before the runtime probe, which the host runs): the session offers
        it, the built-in extension is on and the filters keep it, no other
        tool owns the name, and the selection names it or a ``codemode``
        server activates it (``autoEnableCodemode``)."""
        workspace, settings, options, resources = self._inputs
        if (
            self._codemode is None
            or CODEMODE in others
            or not _codemode_eligible(settings, options, resources)
        ):
            return False
        auto = CODEMODE in offer.exposures and offer.auto_enable_codemode
        if not (auto or _wants_codemode(options, settings, self._production)):
            return False
        mode = self._codemode.mode or settings.get_codemode_mode()
        if mode == "only":
            raise _refuse(
                "codemode",
                'set codemode.mode to "on" (a durable session offers the other '
                'tools to the model too; mode "only" is not bound)',
                self._suffix,
            )
        return True

    def builtins(self, _kept: frozenset[str] | None) -> dict[str, ToolRegistration]:
        """The selected built-in registrations, in the ordinary order."""
        return {n: r for n, r in self._registrations.items() if n in self.declared}


# The ordinary loop's section names in the order it renders them (Pi
# ``buildSystemPromptSections``; ``system_prompt_sections.py``).
ORDINARY_SECTIONS = (
    "preamble",
    "tools",
    "rules",
    "docs",
    "addendum",
    "project_context",
    "skills",
    "cwd",
    "resume",
)


@functools.lru_cache(maxsize=8)
def ordinary_sections(prompt: str) -> tuple[tuple[str, str], ...]:
    """``prompt`` as the ordinary loop records it: its named sections.

    The ordinary prompt is its sections joined by a blank line, the untagged
    ``preamble`` first and every later one wrapped ``<name>\\n...\\n</name>``
    in :data:`ORDINARY_SECTIONS` order. The first split into such sections
    wins (each covers the prompt exactly); a prompt that splits no such way
    is one ``preamble``, as the ordinary loop records a prompt it did not
    compose (``sections_for_prompt``)."""
    found = _tagged(prompt, 0, ORDINARY_SECTIONS[1:])
    cut = prompt.find("\n\n<")
    while found is None and cut != -1:
        rest = _tagged(prompt, cut + 2, ORDINARY_SECTIONS[1:])
        if rest is not None:
            found = [("preamble", prompt[:cut]), *rest]
        cut = prompt.find("\n\n<", cut + 1)
    if found is None:
        return (("preamble", prompt),) if prompt else ()
    return tuple(found)


def _tagged(
    prompt: str, start: int, keys: tuple[str, ...]
) -> list[tuple[str, str]] | None:
    """The tagged sections ``prompt[start:]`` is, in ``keys`` order."""
    for index, key in enumerate(keys):
        if prompt.startswith(f"<{key}>\n", start):
            found = _closed(prompt, start, key, keys[index + 1 :])
            if found is not None:
                return found
    return None


def _closed(
    prompt: str, start: int, key: str, later: tuple[str, ...]
) -> list[tuple[str, str]] | None:
    """Section ``key`` from ``start`` up to one of its closing tags, then
    the sections of ``later`` keys (or the end)."""
    closing = f"\n</{key}>"
    end = prompt.find(closing, start + len(key) + 2)
    while end != -1:
        stop = end + len(closing)
        if stop == len(prompt):
            return [(key, prompt[start:stop])]
        if prompt.startswith("\n\n", stop):
            rest = _tagged(prompt, stop + 2, later)
            if rest is not None:
                return [(key, prompt[start:stop]), *rest]
        end = prompt.find(closing, end + 1)
    return None


def system_prompt_sections() -> tuple[PromptSection, ...]:
    """The ordinary system prompt as the agent's first sections, by name.

    With an agent the durable generation sends no system prompt of the
    request template's, only the agent's sections (Pi). These render the
    system prompt of the template the run was seeded from (``seed``), which
    the route composed as the ordinary session does (DE44d) and stored with
    its start (DE44m), so a run keeps its prompt across a later start and
    its recovery, as without an agent; without a seed they render the
    store's current template. DE44r: each section is one of the ordinary
    loop's (:func:`ordinary_sections`), so the agent's ``pi.system`` rows
    patch a migrated branch's imported sections by name as the ordinary
    loop does, and a native tree the reverse export writes holds the
    sections the ordinary loop records."""

    def section(key: str) -> PromptSection:
        async def render(prompt: PromptInput) -> str | None:
            text = await _seeded_prompt(prompt)
            return dict(ordinary_sections(text)).get(key) if text else None

        return PromptSection(key, render, tag=False)

    return tuple(section(key) for key in ORDINARY_SECTIONS)


async def _seeded_prompt(prompt: PromptInput) -> str:
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
    from pipy_harness.native.durable.canonical_codec import decode_canonical
    from pipy_harness.native.durable.recovery_catalog import HEADER

    seed = prompt.seed
    if isinstance(seed, AgentProviderRequestSnapshot):
        return seed.request.system_prompt
    found = await prompt.read.asnapshot(HEADER)
    if found is None:
        return ""
    value = cast("dict[str, Any]", found.value.thaw())
    template = cast("AgentProviderRequestSnapshot", decode_canonical(value["template"]))
    return template.request.system_prompt


def _port(tool: DurableTool) -> ToolPort:
    """The port the host adapted (its own declaration, with its exposure)."""
    registration = tool.registration
    shown = registration.port
    return getattr(shown, "port", shown)  # type: ignore[no-any-return]


def _direct(tool: DurableTool) -> bool:
    """Whether the model calls the tool without ``tool_search``."""
    return not tool.deferred and (tool.callers is None or "model" in tool.callers)


def _wants_codemode(
    options: ToolFilterOptions,
    settings: SettingsManager,
    production: bool,
) -> bool:
    """Whether the ordinary selection names ``codemode`` (in the allowlist,
    the default selection or a modifier) without excluding it."""
    from pipy_harness.native.tool_capabilities import apply_tool_modifiers

    if options.no_tools or options.excludes("codemode"):
        return False
    if options.allow:
        # Named, not matched: a pattern such as ``*`` binds the other tools
        # without code mode, and without the runtime probe the ordinary
        # session runs for it (DE44l; DE38c1 limit).
        return "codemode" in options.allow
    configured = (
        settings.get_default_tools()
        if production and not options.no_builtin_tools
        else None
    )
    selected = apply_tool_modifiers(configured or (), options.modifiers)
    return "codemode" in selected


def _codemode_eligible(
    settings: SettingsManager,
    options: ToolFilterOptions,
    resources: RuntimeResourceOptions,
) -> bool:
    """Whether the ordinary ``pipy`` session could register its built-in
    ``codemode`` (the ``codemode`` built-in extension is on and the filters
    keep it), decided without the runtime probe."""
    from pipy_harness.native.tool_capabilities import _filters_keep_codemode

    enabled = resources.builtin_extension_enabled(
        CODEMODE, configured=settings.builtin_extension_enabled(CODEMODE)
    )
    return enabled and _filters_keep_codemode(options)


def _ordinary_selection(
    workspace: Path,
    settings: SettingsManager,
    options: ToolFilterOptions,
    resources: RuntimeResourceOptions,
    builtin_ports: Mapping[str, ToolPort],
    production: bool,
    extension_ports: Mapping[str, ToolPort],
    mcp_ports: Mapping[str, ToolPort],
    offer_tool_search: bool,
    exposures: frozenset[str],
    auto_enable_codemode: bool = False,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """The names the ordinary session declares, those its ``tool_search``
    may load (``loadable_tools``) and those its filters keep registered, from its own capability composition after
    its MCP discovery (Pi ``ensureDiscoveryActive``) activated
    ``tool_search`` for deferred tools and an extension ``codemode`` that
    reaches tools for code-mode servers (``auto_enable_codemode``). The
    built-in code mode is not registered (the caller decides it without the
    probe a registration would run)."""
    from pipy_harness.native.mcp.discovery import McpDiscovery
    from pipy_harness.native.tool_capabilities import (
        NativeToolCapabilities,
        _kept_names,
    )
    from pipy_harness.native.tools.registry import ProductionToolRegistry

    registry: dict[str, ToolPort] = (
        ProductionToolRegistry(builtin_ports) if production else dict(builtin_ports)
    )
    capabilities = NativeToolCapabilities(
        registry,
        {},
        workspace_root=workspace,
        filter_options=options,
        cancel_join_timeout_seconds=1.0,
        default_tools=settings.get_default_tools,
        optional_builtins=frozenset({TOOL_SEARCH})
        if offer_tool_search
        else frozenset(),
        builtin_extension_enabled=lambda name: resources.builtin_extension_enabled(
            name, configured=settings.builtin_extension_enabled(name)
        ),
    )
    capabilities.publish(capabilities.prepare_extensions(extension_ports))
    capabilities.publish_mcp_tools(mcp_ports)
    McpDiscovery(
        configured_exposures=lambda: exposures,
        auto_enable_codemode=auto_enable_codemode,
        tools=_NoCodemodeProbe(capabilities),
        notify=lambda _level, _message: None,
    ).ensure_active()
    return (
        frozenset(capabilities.declared_tool_names()),
        frozenset(d.name for d in capabilities.loadable_tools()),
        frozenset(_kept_names(capabilities.state)),
    )


class _NoCodemodeProbe:
    """The capability value as the selection's discovery sees it: the
    built-in ``codemode`` is never registered (no runtime probe), an
    extension ``codemode`` that reaches tools is activated as the ordinary
    discovery activates it."""

    def __init__(self, capabilities: Any) -> None:
        self._capabilities = capabilities

    def __getattr__(self, name: str) -> Any:
        return getattr(self._capabilities, name)

    def register_codemode(self) -> bool:
        return False


def _refuse_hooks(host: HostAgent, suffix: str) -> None:
    """An activated extension with hooks for an event the durable routes do
    not run (DE44v, DE44z: ``before_agent_start``, ``before_provider_request``,
    ``before_provider_headers``, ``mcp_servers_change``):
    its hooks would silently not run."""
    from pipy_harness.ordinary_hooks import unbound_events

    runtime = host._runtime
    if runtime is None:
        return
    events = unbound_events(runtime)
    if events:
        raise _refuse(
            "extension_hooks",
            "pass -ne or disable the extensions that register "
            + ", ".join(events)
            + " hooks (a durable session runs every hook except "
            "before_agent_start, before_provider_request, "
            "before_provider_headers and mcp_servers_change)",
            suffix,
        )


__all__ = ["OrdinaryCatalog", "bind_catalog", "cli_catalog"]
