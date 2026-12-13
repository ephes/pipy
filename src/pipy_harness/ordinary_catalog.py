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
its built-in ``codemode``: the selection names it (``--tools``, also by
a pattern, ``defaultTools``) or a ``codemode`` MCP server activates it
(``autoEnableCodemode``), the ``codemode`` built-in extension is on (the
ordinary SDK: its ``codemode`` option) and the filters keep it, no other
tool owns the name and the runtime probe passes.

The ordinary loadout is presented at the binding (DE44zb): the
selection reads the declared tools' descriptions and hidden declarations
an extension tool's ``prepare_loadout`` gives (and, under
``codemode.mode: "only"``, the ``direct`` tools scripts call, hidden once
code mode is installed); a presented description is the bound
declaration, a hidden tool is callable by tools only (Pi durable
``modelTools``) and the system prompt does not list it. Beside
``tool_search`` with tools to load, each round is presented again from the
tools the run has loaded (``ordinary_loadout.RoundPresentation``, applied
by the generation prepare, the saved request recording it); beside durable
code mode, the presentation is merged with the built-in ``codemode``'s as
the ordinary loadout merges them (``ordinary_loadout.codemode_presentation``);
an SDK caller's ``prepare_loadout`` runs in the selection (DE44zj).

What the binding cannot keep refuses by name before any store write
(``DurableOrdinaryUnsupported``): an activated extension that registers
hooks for an event the routes do not run (``ordinary_hooks``, DE44v,
DE44z), a presenter beside durable code mode and ``tool_search`` with
tools to load together, a presenter that changes ``codemode``'s
declaration and an SDK caller's tool that reaches other tools
(``reaching_tools``, DE44zj). The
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
import os
import threading
import weakref
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.durable_codemode import CodemodeChoice
from pipy_harness.durable_host_agent import (
    HostAgent,
    McpOffer,
    Presented,
    open_host_agent,
)
from pipy_harness.native.durable.codemode_discovery import CODEMODE_INTERNAL_PREFIX
from pipy_harness.native.durable.prompt import PromptInput, PromptSection
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    builtin_registrations,
)

if TYPE_CHECKING:
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
    from pipy_harness.native.durable.product_values import DurableProviderProfile
    from pipy_harness.native.extension_types import RegisteredProvider
    from pipy_harness.native.extensions.contracts import ExtensionActivationBatch
    from pipy_harness.native.mcp.manager import McpManager
    from pipy_harness.native.mcp.manager_flow import McpBackgroundActions
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.session_builtins import CodemodeOptions
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.native.tool_capabilities import ToolFilterOptions
    from pipy_harness.native.tool_renderer_lookup import ToolRendererLookup
    from pipy_harness.native.tools.base import ToolPort
    from pipy_harness.native.tools.loadout import PrepareToolLoadout
    from pipy_harness.ordinary_events import Observe
    from pipy_harness.ordinary_hooks import OrdinaryHooks

TOOL_SEARCH = "tool_search"
CODEMODE = "codemode"
# The MCP tools' extension on the ordinary routes: in the ``pipy.``
# namespace with ``pipy.builtin``, apart from a workspace extension ``mcp``.
MCP_EXTENSION = "pipy.mcp"


@dataclass(frozen=True)
class CatalogChange:
    """A catalog bound again within a route's lifetime (DE44zh): the
    built-in registrations (``None``: the production tools), the agent,
    the history agent and the start's system prompt over it."""

    tools: dict[str, ToolRegistration] | None
    agent: AgentSource | None
    history_agent: AgentSource | None
    system_prompt: str


@dataclass(frozen=True)
class McpUiPorts:
    """What a route's UI gives ``/mcp`` (the ordinary ``_mcp_command``): who
    chooses a server, the manager view, the browser of a sign-in and who
    is asked for its redirect URL; ``None``: the route has none."""

    select: Callable[[str, Sequence[str]], str | None] | None = None
    show_manager: Callable[..., None] | None = None
    open_url: Callable[[str], object] | None = None
    ask_input: Callable[..., str | None] | None = None


def _stderr_line(message: str) -> None:
    from pipy_harness.durable_host_agent import _stderr

    _stderr(message)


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
    # The extension providers' rows bound to their factories (DE44zd).
    _bound_providers: list[NativeModelSpec] = field(default_factory=list)
    # DE44zh: what binds the tools again within the lifetime (the
    # selection, the selectable built-ins, whether they are the production
    # tools) and where a binding that refuses is reported.
    _rebinding: tuple[_Selector, dict[str, ToolRegistration], bool] | None = None
    _notify: Callable[[str], None] | None = None
    # Whether a ``/mcp`` form changed a server since the catalog was bound,
    # and how often it was bound again since the route's start.
    _changed: bool = False
    _version: int = 0
    # Once a ``/mcp`` form changed a server, every later publication of the
    # manager's tools (a change the manager view left running) binds them
    # again; the publication the catalog was last bound at.
    _following: bool = False
    _bound_at: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    # The manager view's changes it does not wait for, one per lifetime as
    # the ordinary ``servers.actions`` is one per configuration.
    _actions: McpBackgroundActions | None = None
    # Whether each product session following the catalog is busy (a run or
    # compaction live or executing, review round 2): a changing ``/mcp``
    # form refuses then.
    # Weakly (review round 3): a closed session the editor switched away
    # from is not kept.
    _busy: list[weakref.WeakMethod[Callable[[], bool]]] = field(default_factory=list)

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

    def _shown_providers(self) -> Mapping[str, RegisteredProvider]:
        from pipy_harness.native.catalog_state import (
            _derive_extension_provider_overlay_maps,
        )

        runtime = self.host._runtime
        if runtime is None:
            return {}
        shown, _ = _derive_extension_provider_overlay_maps(
            runtime.providers, runtime.unregistered_providers
        )
        return shown

    def hidden_providers(self) -> frozenset[str]:
        """The providers (lower case) an activated extension registers: the
        ordinary catalog shows the extension's models in place of the
        built-in rows of the same name (``ProviderCatalogState``)."""
        return frozenset(self._shown_providers())

    def extension_model(
        self, provider: str | None, model: str | None
    ) -> NativeModelSpec | None:
        """The extension row the ordinary startup resolves a route's
        selection to (``resolve_cli_selection`` over the ordinary catalog's
        rows, an activated extension's provider in place of the built-in
        rows of its name), bound to the extension's factory until
        :meth:`close` (DE44zd); ``None`` when it resolves to another row or
        to none. Refuses the custom model id the ordinary resolver accepts
        for an extension's provider: the extension does not list it."""
        from pipy_harness.native.catalog_state import ProviderCatalogState
        from pipy_harness.native.repl_state import resolve_cli_selection

        shown = self._shown_providers()
        runtime = self.host._runtime
        if not shown or runtime is None or (provider is None and model is None):
            return None
        state = ProviderCatalogState(
            env=dict(os.environ),
            extension_providers=runtime.providers,
            extension_unregistered_providers=runtime.unregistered_providers,
        )
        selection, _ = resolve_cli_selection(provider, model, state.get_all())
        if selection is None:
            return None
        registered = shown.get(selection.provider_name.lower())
        if registered is None:
            return None
        # The ordinary session builds the port from the row it finds for
        # the selection (``resolve_spec``: ``find``, case-insensitive).
        row = state.find(selection.provider_name, selection.model_id)
        return self._bind(
            registered, selection.model_id if row is None else row.model_id
        )

    def switched_model(self, provider: str, model: str) -> NativeModelSpec:
        """The extension row RPC ``set_model`` switches to (DE44zh), its
        selection proven listed: the row the ordinary construction finds
        for ``provider``/``model`` (``resolve_spec``), bound to its factory
        as :meth:`extension_model` binds one."""
        from pipy_harness.native.catalog_state import ProviderCatalogState

        runtime = self.host._runtime
        registered = self._shown_providers().get(provider.lower())
        if runtime is None or registered is None:
            raise self.unlisted(provider)
        row = ProviderCatalogState(
            env=dict(os.environ),
            extension_providers=runtime.providers,
            extension_unregistered_providers=runtime.unregistered_providers,
        ).find(provider, model)
        return self._bind(registered, model if row is None else row.model_id)

    def _bind(self, registered: RegisteredProvider, model: str) -> NativeModelSpec:
        from pipy_harness.native.durable import extension_provider

        if model not in registered.provider.models:
            raise self.unlisted(registered.provider.name)
        spec = extension_provider.bind(registered, model)
        self._bound_providers.append(spec)
        return spec

    def unlisted(self, provider: str) -> Exception:
        """The refusal of a model of ``provider`` the bound catalog cannot
        run (:meth:`provider_profile`)."""
        return _refuse(
            "extension_providers",
            "choose a model the extension that registers the provider "
            f"{provider!r} lists, or pass -ne or disable that extension "
            "(the ordinary catalog lists only the extension's models of "
            "that provider)",
            self.suffix,
        )

    def provider_profile(
        self, profile: DurableProviderProfile
    ) -> DurableProviderProfile:
        """``profile`` with an extension provider's model bound to the
        activated extension's provider (DE44zd: an SDK caller's
        ``extension-provider`` row), else ``profile``. Refuses a model of a
        provider an extension registers that the bound catalog cannot run:
        a built-in row the extension hides (the ordinary catalog lists the
        extension's models in its place), a model the extension does not
        list (the row's exact id), an extension provider no activated
        extension registers."""
        from pipy_harness.native.durable import extension_provider
        from pipy_harness.native.durable.product_values import (
            DurableProviderProfile,
        )

        provider, model, api = profile._selection
        registered = self._shown_providers().get(provider.lower())
        if api == extension_provider.API and not profile._unbound:
            if extension_provider.bound(profile._driver.spec) is registered:
                return profile
        elif api != extension_provider.API and registered is None:
            return profile
        if api != extension_provider.API or registered is None:
            raise self.unlisted(provider)
        spec = self._bind(registered, model)
        driver = profile._driver
        return DurableProviderProfile(
            spec,
            auth_path=driver.auth_path,
            env=driver.env,
            thinking=driver.thinking,
            options=driver.options,
            pricing=driver.pricing,
            identity=driver.identity,
            retry=driver.retry_policy,
            deferred=driver.deferred,
            block_images=driver.block_images,
        )

    def refuse_agent_start(self, profile: DurableProviderProfile) -> None:
        """A start whose model takes mid-conversation system messages
        refuses ``before_agent_start`` hooks (DE44zc,
        ``OrdinaryHooks.refuse_mid_convo``) before any store write."""
        from pipy_harness.native.provider_construction import (
            resolve_transcript_compat,
        )

        hooks = self.host.hooks
        spec = profile._driver.spec
        if (
            hooks is not None
            and resolve_transcript_compat(spec).supports_mid_convo_system_messages
        ):
            hooks.refuse_mid_convo()

    def run_mcp(
        self,
        text: str,
        notify: Callable[[str, str], None],
        *,
        changes: bool = True,
        ui: McpUiPorts | None = None,
        settled: bool = False,
    ) -> bool:
        """Run ``text`` (``/mcp`` and its arguments) as the ordinary ``/mcp``
        (``McpCommand`` over the bound manager, DE44za), notices to
        ``notify``; ``ui`` is what the route's UI gives it (the editor's
        manager view, an RPC client's dialogs; none: nothing to choose from
        and no browser). A form that changes a server (``login``,
        ``logout``, ``reconnect``, the manager view) runs when ``changes``
        (DE44zh) and marks the catalog for a rebinding at the next run
        boundary (:meth:`follower`); else it does not run. Whether it ran:
        ``False`` for another text or without the built-in MCP (the
        ordinary session has no ``/mcp`` then)."""
        from pipy_harness.native.mcp.commands import McpCommand

        name, _, args = text.partition(" ")
        manager, home = self.host._manager, self.host._mcp_home
        if name != "/mcp" or manager is None or home is None:
            return False
        ui = ui or McpUiPorts()
        changing = mcp_changes_servers(args) or (
            ui.show_manager is not None and not args.split()
        )
        if changing and not changes:
            return False
        if changing and not settled and (refused := self._busy_refusal(text)):
            notify("error", refused)
            return True
        try:
            McpCommand(
                manager,
                config_home=home,
                notify=notify,
                select=ui.select or (lambda _title, _options: None),
                # The next run's binding runs the ordinary discovery over
                # the changed tools (DE44zh).
                ensure_discovery=lambda: None,
                open_url=ui.open_url,
                show_manager=ui.show_manager,
                ask_input=ui.ask_input,
                actions=self._background(manager),
            ).run(args)
        finally:
            if changing:
                with self._lock:
                    self._changed = self._following = True
        return True

    def _busy_refusal(self, text: str) -> str | None:
        """The refusal of a form that changes a server while a product
        session following the catalog is busy (review round 2): the change
        would reach no run of it, and a run its settlement seeds from the
        queue would keep the old catalog. ``settled``: the route checked
        the store instead (RPC, whose dialogs run on a thread)."""
        for ref in list(self._busy):
            busy = ref()
            if busy is None:
                self._busy.remove(ref)
            elif busy():
                return busy_mcp(text)
        return None

    def _background(self, manager: McpManager) -> McpBackgroundActions:
        from pipy_harness.native.mcp.manager_flow import McpBackgroundActions

        with self._lock:
            if self._actions is None:
                self._actions = McpBackgroundActions(manager)
            return self._actions

    def runs_mcp(self, text: str, *, changes: bool = True) -> bool:
        """Whether :meth:`run_mcp` runs ``text`` (without the manager view)."""
        name, _, args = text.partition(" ")
        return (
            name == "/mcp"
            and self.host._manager is not None
            and self.host._mcp_home is not None
            and (changes or not mcp_changes_servers(args))
        )

    def rebind(self) -> None:
        """Bind the tools again within the lifetime (DE44zh): the ordinary
        selection over the activated extensions and the MCP tools the
        manager publishes now, with the refusals of the open. A refusal
        keeps the bound catalog."""
        assert self._rebinding is not None
        select, registrations, production = self._rebinding
        fresh = self.host.rebound()
        self.tools, self.declared = _bound(
            fresh, select, registrations, production, self.suffix
        )
        self.host.take(fresh)

    def follower(
        self, compose: Callable[[], str]
    ) -> Callable[[], Callable[[], CatalogChange | None]]:
        """What makes the source a product session asks at each idle run
        boundary (DE44zh, ``DurableProductSession.configure(catalog=...)``),
        one per product session the route opens with the tools it bound at
        its start: ``None`` while the catalog is the one the session took
        last, else the catalog as bound now, with the system prompt
        ``compose`` gives over it (the route's start). A ``/mcp`` form that
        changed a server since binds the tools again first; a binding that
        refuses is reported to the route's notices and keeps the bound
        catalog, as an open would refuse it."""

        def source() -> Callable[[], CatalogChange | None]:
            return _Follower(self, compose)

        return source

    def _refresh(self) -> None:
        """Under the lock: after a ``/mcp`` form changed a server, the
        tools bound again (a new version), or the refusal reported."""
        from pipy_harness.product_durable import DurableOrdinaryUnsupported

        published = self.host.publications
        if self._rebinding is None or not (
            self._changed or (self._following and published != self._bound_at)
        ):
            return
        self._changed, self._bound_at = False, published
        try:
            self.rebind()
        except (DurableOrdinaryUnsupported, ValueError) as refused:
            report = self._notify or _stderr_line
            report(
                "the changed MCP servers' tools are not bound, the session "
                f"keeps its tools: {refused}"
            )
            return
        self._version += 1

    def close(self) -> None:
        from pipy_harness.native.durable import extension_provider

        try:
            self.host.close()
        finally:
            while self._bound_providers:
                extension_provider.unbind(self._bound_providers.pop())


class _Follower:
    """One product session's source (:meth:`OrdinaryCatalog.follower`):
    called, the change since it last took one."""

    def __init__(self, catalog: OrdinaryCatalog, compose: Callable[[], str]) -> None:
        self._catalog = catalog
        self._compose = compose
        self._taken = 0

    def pending(self) -> bool:
        """Whether a change waits that this session has not taken (a
        ``/mcp`` form changed a server, or the catalog was bound again
        since it took one; review round 5)."""
        catalog = self._catalog
        with catalog._lock:
            followed = (
                catalog._following and catalog.host.publications != catalog._bound_at
            )
            return catalog._changed or followed or catalog._version != self._taken

    def watch(self, busy: Callable[[], bool]) -> None:
        # ``busy`` is a bound method of the product session (held weakly).
        """Let ``busy`` (the product session's) refuse a changing ``/mcp``
        form while it holds (review round 2)."""
        self._catalog._busy.append(weakref.WeakMethod(busy))

    def __call__(self) -> CatalogChange | None:
        catalog = self._catalog
        with catalog._lock:
            catalog._refresh()
            if catalog._version == self._taken:
                return None
            self._taken = catalog._version
            return CatalogChange(
                catalog.tools, catalog.agent, catalog.history_agent, self._compose()
            )


# A ``/mcp`` form that changes a server waits for no run: the change takes
# effect at the next idle boundary, so a run live or queued (its successor
# would keep the old catalog) refuses it (DE44zh review round 2).
BUSY_MCP = (
    "A durable session changes MCP servers only when no run or compaction "
    "is live or queued; wait for the run to end"
)


def busy_mcp(text: str) -> str:
    return f"{BUSY_MCP} ({text.strip()})."


def changes_mcp(text: str) -> bool:
    """Whether the editor's ``text`` is a ``/mcp`` form that changes a
    server: a changing action, or the bare ``/mcp`` (the manager view)."""
    name, _, args = text.strip().partition(" ")
    return name == "/mcp" and (not args.split() or mcp_changes_servers(args))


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
        notify,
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
        tools, ports = _bound(host, select, registrations, builtins is None, suffix)
        catalog = OrdinaryCatalog(tools, host, ports, suffix=suffix)
        catalog._rebinding = (select, registrations, builtins is None)
        catalog._bound_at = host.publications
        catalog._notify = notify
        return catalog
    except BaseException:
        host.close()
        raise


def _bound(
    host: HostAgent,
    select: _Selector,
    registrations: dict[str, ToolRegistration],
    production: bool,
    suffix: str,
) -> tuple[dict[str, ToolRegistration] | None, dict[str, ToolPort]]:
    """The refusals of ``host``'s binding and the catalog's built-in
    registrations (``None``: all production tools) and prompt ports."""
    _refuse_hooks(host, suffix)
    if host.codemode and select.presenting and select.loads:
        # Beside durable code mode the binding presents once (DE44zj): the
        # per-round presentation does not merge ``codemode``'s.
        raise _refuse(
            "reaching_tools",
            "tools that present other tools ("
            + ", ".join(select.presenting)
            + ") cannot run beside durable code mode and tool_search with "
            "tools to load yet; exclude them, codemode or tool_search with "
            "--exclude-tools",
            suffix,
        )
    if host.codemode and select.codemode_conflict:
        # Durable code mode keeps Pi durable's ``codemode`` description and
        # declaration (DE44zj limit).
        raise _refuse(
            "reaching_tools",
            "tools that present other tools ("
            + ", ".join(select.presenting)
            + ") cannot change codemode's description or declaration in a "
            "durable session yet; exclude them or codemode with "
            "--exclude-tools",
            suffix,
        )
    unreachable = _unscripted(host, select.scripted)
    if unreachable:
        raise _refuse(
            "codemode",
            'under codemode.mode "only" durable scripts cannot call '
            + ", ".join(unreachable)
            + ", which would be unreachable; exclude them with "
            '--exclude-tools or set codemode.mode to "on"',
            suffix,
        )
    tools = select.builtins(None, host.presented, host.per_round)
    # The ordinary system prompt lists the tools requests declare: not
    # those the loadout hides (DE44zb).
    ports: dict[str, ToolPort] = {
        n: r.port for n, r in tools.items() if n not in host.hidden
    }
    if host.agent is not None:
        for _, tool in host.agent.registry.snapshot().tools():
            if (
                _direct(tool)
                and tool.name in select.declared
                and tool.name not in host.hidden
            ):
                ports.setdefault(tool.name, _port(tool))
    if host.codemode:
        # Listed in the ordinary system prompt as the ordinary session
        # lists its built-in ``codemode`` (snippet and guidelines).
        from pipy_harness.native.tools.codemode import CodemodeTool

        ports.setdefault(CODEMODE, CodemodeTool())
    full = production and all(tools.get(n) is r for n, r in registrations.items())
    return (None if full else tools), ports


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
        notify: Callable[[str], None] | None = None,
    ) -> None:
        self._inputs = (workspace, settings, options, resources)
        self._suffix = suffix
        self._registrations = registrations
        self._production = production
        self._offer_tool_search = offer_tool_search
        self._codemode = codemode
        self._notify = notify
        self.declared: frozenset[str] = frozenset()
        # The declared extension and SDK caller tools whose
        # ``prepare_loadout`` presents the loadout (DE44zb, DE44zj).
        self.presenting: tuple[str, ...] = ()
        # Whether ``tool_search`` has tools to load, and whether a presenter
        # changes ``codemode`` itself (DE44zj).
        self.loads = False
        self.codemode_conflict = False
        self.scripted: frozenset[str] = frozenset()
        # ``codemode.mode: "only"`` (DE44zb).
        self._only = False
        self._descriptions: Mapping[str, str] = {}

    def __call__(
        self,
        groups: list[tuple[str, tuple[DurableTool, ...]]],
        offer: McpOffer,
    ) -> tuple[frozenset[str], bool | None, bool, dict[str, bool], Presented]:
        workspace, settings, options, resources = self._inputs
        found = (*[t for _, tools in groups for t in tools], *offer.tools)
        owned = {name: r.port for name, r in self._registrations.items()}
        # A caller's presenter refuses below; its function never runs.
        quiet = {
            name: _Unpresented(port)
            if port.definition.prepare_loadout is not None
            and port.definition.reaches_tools is not None
            else port
            for name, port in owned.items()
        }
        # Every extension tool, ``hidden`` ones included: in the ordinary
        # composition each owns its name against the built-in optional
        # tools and the MCP tools.
        extension_ports = {
            **offer.hidden_ports,
            **{t.name: _port(t) for _, tools in groups for t in tools},
        }
        others = owned.keys() | extension_ports.keys()
        codemode = self._wants_codemode(offer, others)
        merged = None
        if codemode:
            # The built-in ``codemode``'s loadout the ordinary merge takes in
            # once code mode is installed (DE44zj).
            from pipy_harness.native.coding.codemode_description import (
                CodemodeLoadout,
            )

            merged = CodemodeLoadout(mode="only" if self._only else "on")
        declared, loadable, kept, presented = _ordinary_selection(
            workspace,
            settings,
            options,
            resources,
            quiet,
            self._production,
            extension_ports,
            {t.name: _port(t) for t in offer.tools},
            self._offer_tool_search,
            offer.exposures,
            offer.auto_enable_codemode,
            self._only and codemode,
            self._report,
            merged,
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
        self.presenting = tuple(
            sorted(
                {
                    name
                    for name, port in listed.items()
                    if port.definition.prepare_loadout is not None
                    and (name in declared or name in loadable)
                }
                | {
                    name
                    for name, port in quiet.items()
                    if port.definition.prepare_loadout is not None and name in declared
                }
            )
        )
        # The ordinary loop presents the loadout again when ``tool_search``
        # loads a tool (the declared tools change within a run): the
        # generation presents each round (DE44zj, ``ordinary_loadout``).
        self.loads = bool(loadable)
        if not (self.presenting and loadable):
            presented = replace(presented, rounds=None)
        self.codemode_conflict = bool(
            codemode and self.presenting and presented.codemode is None
        )
        caller = sorted(
            name
            for name, port in owned.items()
            if name in declared and port.definition.reaches_tools is not None
        )
        if caller:
            # An SDK caller's own tool that reaches other tools (a
            # ``codemode`` the discovery activates, say): the durable route
            # runs the reach for extension tools only, the caller's calls
            # would be blocked ``incompatible`` (DE44y review round 2). A
            # caller's presenter is presented as an extension's (DE44zj).
            raise _refuse(
                "reaching_tools",
                "SDK tools that reach other tools ("
                + ", ".join(caller)
                + ") cannot run in a durable session yet; leave them out of "
                "tools",
                self._suffix,
            )
        # A tool the model calls directly is kept when declared, one
        # ``tool_search`` can load when the binding can load it too (a
        # deferred tool), and a deferred or code-mode tool the selection
        # names is declared from the start, as the ordinary session declares
        # it (DE44y). A code-mode tool the ordinary search can load (an MCP
        # server's, DE38c1, or an extension's, DE44zb) is bound deferred,
        # so the durable ``tool_search`` loads it as the ordinary one does
        # (scripts still call it).
        shown: dict[str, bool] = {
            t.name: False for t in found if not _direct(t) and t.name in declared
        }
        shown.update(
            (t.name, True)
            for t in found
            if not (t.deferred or _direct(t) or t.name in shown) and t.name in loadable
        )
        reached = {
            t.name
            for t in found
            if t.name in shown
            or (t.name in declared if _direct(t) else t.deferred and t.name in loadable)
        }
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
        self._descriptions = presented.descriptions
        self.scripted = presented.scripted
        # A tool of the session's own (an SDK caller's) or a ``hidden``
        # extension tool owns its name: an MCP tool of that name is not
        # registered in the ordinary composition.
        return (
            frozenset(reached - owned.keys() - offer.hidden_ports.keys()),
            search,
            codemode,
            shown,
            presented,
        )

    def _report(self, message: str) -> None:
        """A failed ``prepare_loadout``, reported as the ordinary session
        reports it (once, ``pipy: ...``)."""
        line = message.removeprefix("pipy: ")
        if self._notify is not None:
            self._notify(line)
        else:
            from pipy_harness.durable_host_agent import _stderr

            _stderr(line)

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
        # Under ``only`` the direct tools scripts call are hidden from
        # requests once the unit is installed (DE44zb).
        self._only = (self._codemode.mode or settings.get_codemode_mode()) == "only"
        return True

    def builtins(
        self,
        _kept: frozenset[str] | None,
        presented: Mapping[str, str] | None = None,
        per_round: bool = False,
    ) -> dict[str, ToolRegistration]:
        """The selected built-in registrations, in the ordinary order, with
        the descriptions the ordinary loadout gives them (DE44zb): the
        product catalog's construction registrations and the registry's
        agree. ``presented``: the host's final presentation (DE44zj: merged
        with code mode's); ``per_round``: each is declared presentable."""
        from pipy_harness.native.durable.tool_adapters import presented_registration

        chosen = {}
        for name, registration in self._registrations.items():
            if name not in self.declared:
                continue
            own = registration.port.definition
            # Presented per round, each is bound with its own declaration
            # (the generation presents each round, DE44zj).
            description = (
                None
                if per_round
                else (self._descriptions if presented is None else presented).get(name)
            )
            if (
                per_round
                or (description is not None and description != own.description)
                or own.prepare_loadout is not None
            ):
                # A caller's presenter is declared without its
                # ``prepare_loadout`` (DE44zj), so it runs.
                registration = presented_registration(
                    registration,
                    own.description if description is None else description,
                    per_round,
                )
            chosen[name] = registration
        return chosen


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
        # Named or matched by a pattern such as ``*``, as the ordinary
        # session decides (DE44zb); the host runs the runtime probe.
        return options.allows("codemode")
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
    only: bool = False,
    report: Callable[[str], None] | None = None,
    codemode: PrepareToolLoadout | None = None,
) -> tuple[frozenset[str], frozenset[str], frozenset[str], Presented]:
    """The names the ordinary session declares, those its ``tool_search``
    may load (``loadable_tools``) and those its filters keep registered, from its own capability composition after
    its MCP discovery (Pi ``ensureDiscoveryActive``) activated
    ``tool_search`` for deferred tools and an extension ``codemode`` that
    reaches tools for code-mode servers (``auto_enable_codemode``), and
    what its loadout presents (DE44zb): the declared tools' descriptions
    and hidden declarations as its extension tools' ``prepare_loadout``
    make them (a failure goes to ``report``, as the ordinary session's
    warning), and with ``only`` (``codemode.mode: "only"``) the direct
    tools the built-in ``codemode`` hides. The built-in code mode is not
    registered (the caller decides it without the probe a registration
    would run); with ``codemode`` (the built-in's loadout, code mode
    wanted) and a declared presenter the presentation once it is installed
    is computed too (DE44zj, ``Presented.codemode``), and the ordinary
    composition is kept for a per-round presentation (``rounds``)."""
    from pipy_harness.native.coding.codemode_description import CodemodeLoadout
    from pipy_harness.native.mcp.discovery import McpDiscovery
    from pipy_harness.native.tool_capabilities import (
        NativeToolCapabilities,
        NativeToolCapabilitySnapshot,
        _kept_names,
    )
    from pipy_harness.native.tools.loadout import ToolLoadout
    from pipy_harness.native.tools.registry import ProductionToolRegistry
    from pipy_harness.ordinary_loadout import RoundPresentation, codemode_presentation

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
        diagnostic=report,
    )
    capabilities.publish(capabilities.prepare_extensions(extension_ports))
    capabilities.publish_mcp_tools(mcp_ports)
    McpDiscovery(
        configured_exposures=lambda: exposures,
        auto_enable_codemode=auto_enable_codemode,
        tools=_NoCodemodeProbe(capabilities),
        notify=lambda _level, _message: None,
    ).ensure_active()
    state = capabilities.state
    kept = frozenset(_kept_names(state))
    snapshot = NativeToolCapabilitySnapshot(capabilities, state)
    shown = snapshot.definitions()
    scripted: frozenset[str] = frozenset()
    if only:
        registered = tuple(p.definition for n, p in state.registry.items() if n in kept)
        loadout = ToolLoadout(shown, snapshot.callable_tools(), registered)
        scripted = CodemodeLoadout(mode="only")(loadout).hidden_declarations
    loadable = frozenset(d.name for d in capabilities.loadable_tools())
    variant = None
    if codemode is not None and any(d.prepare_loadout is not None for d in shown):
        found = codemode_presentation(capabilities, state, codemode)
        if found is not None:
            variant = Presented(found[0], found[1], scripted)
    return (
        frozenset(capabilities.declared_tool_names()),
        loadable,
        kept,
        Presented(
            {d.name: d.description for d in shown},
            snapshot.hidden_declarations(),
            scripted,
            variant,
            RoundPresentation(capabilities, state, loadable),
        ),
    )


def _unscripted(host: HostAgent, scripted: frozenset[str]) -> list[str]:
    """The tools ``only`` hides for scripts (DE44zb) that the installed
    durable scripts cannot call: the script table keeps, in callable order,
    the first tool of each name and identifier and never an internal
    ``pi_codemode__`` tool (``codemode_journal._declared``)."""
    from pipy_harness.native.codemode.declarations import to_codemode_identifier

    hidden = scripted & host.hidden
    if not (host.codemode and hidden and host.agent is not None):
        return []
    reached: set[str] = set()
    names: set[str] = set()
    for _, tool in host.agent.registry.snapshot().tools():
        if tool.callers is not None and "tools" not in tool.callers:
            continue
        identifier = to_codemode_identifier(tool.name)
        if (
            tool.name.startswith(CODEMODE_INTERNAL_PREFIX)
            or {
                tool.name,
                identifier,
            }
            & names
        ):
            continue
        names.update((tool.name, identifier))
        reached.add(tool.name)
    return sorted(hidden - reached)


class _Unpresented:
    """A caller's port as the selection sees it: without its
    ``prepare_loadout`` (it refuses ``reaching_tools`` when declared)."""

    def __init__(self, port: ToolPort) -> None:
        from dataclasses import replace

        self._port = port
        self.definition = replace(port.definition, prepare_loadout=None)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._port, name)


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
    """An activated extension with hooks the durable route would not run
    refuses by name before any store write. DE44zc binds
    ``before_agent_start`` and ``mcp_servers_change`` where the ordinary
    meaning holds; DE44ze binds ``before_provider_request`` and
    ``before_provider_headers`` through the agent (``generation_request``),
    so they refuse where no agent binds."""
    from pipy_harness.ordinary_hooks import provider_events

    runtime = host._runtime
    if runtime is None:
        return
    events = provider_events(runtime)
    if events and host.agent is None:
        raise _refuse(
            "extension_hooks",
            "pass -ne or disable the extensions that register "
            + ", ".join(events)
            + " hooks (a durable session runs them only with tools or "
            "prompt sections)",
            suffix,
        )
    if runtime.before_agent_start_hooks and host.lists_servers:
        # The ordinary run's sections hold the ``mcp_servers`` list, which
        # its hooks may change and its appended text follows; the durable
        # agent renders that list per request after the run's prompt.
        raise _refuse(
            "extension_hooks",
            "pass --no-mcp or disable the extensions that register "
            "before_agent_start hooks (a durable session runs them only "
            "while it lists no MCP servers)",
            suffix,
        )
    if runtime.lifecycle_hooks.get("mcp_servers_change") and host._manager is not None:
        # The ordinary built-in MCP connects every registration change as
        # well; the durable one connects what was registered at the open.
        raise _refuse(
            "extension_hooks",
            "pass --no-mcp or disable the extensions that register "
            "mcp_servers_change hooks (a durable session runs them only "
            "beside no built-in MCP)",
            suffix,
        )


__all__ = ["OrdinaryCatalog", "bind_catalog", "cli_catalog"]
