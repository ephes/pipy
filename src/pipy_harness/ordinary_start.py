"""What one ordinary start composes for a durable session (DE44m).

The ordinary SDK, print, JSON, terminal and RPC routes run a durable session
under the same start: the system prompt the ordinary session would send
(:func:`ordinary_system_prompt`), the tool budget, the resources and extension
commands a prompt may name (:func:`expand_prompt`) and the resolution of its
``@path`` and ``@image:`` references (:func:`resolve_references`).
:func:`ordinary_start` composes them over a bound catalog
(``ordinary_catalog``); each route stores the start's prompt and budget
before its first admission.

:class:`DurableOrdinaryUnsupported` is how every ordinary route refuses, by
name and before any effect, what its durable binding cannot keep.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Never

from pipy_harness.adapters.native import CodingSessionAdapter
from pipy_harness.native.agent import ProductContent
from pipy_harness.native.agent.content import ImageContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
)
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.file_references import resolve_file_references
from pipy_harness.native.image_attachment import resolve_image_attachments
from pipy_harness.native.settings import SettingsManager
from pipy_harness.native.workspace_context import (
    default_workspace_instruction_loader,
    empty_workspace_instruction_loader,
)

if TYPE_CHECKING:
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.resources import WorkspaceResources
    from pipy_harness.ordinary_catalog import CatalogChange, OrdinaryCatalog
    from pipy_harness.ordinary_hooks import OrdinaryHooks

# How a refusal ends: what the caller can do instead of a new durable
# session, and that an existing store has no such choice.
LEGACY = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"
ALWAYS_DURABLE = "a durable store always opens durably"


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


@dataclasses.dataclass(frozen=True)
class OrdinaryInput:
    """What one ordinary prompt admits (DE44m, DE44t): the ``text`` the
    session stores, the ``@image:`` images stored after it (DE44n/o) and,
    when an ``@path`` reference loaded, ``provider_text``: the text with its
    bounded excerpts, which every request of the input's run sends instead
    (stored privately with the submission, never shown). ``mark``: where an
    extension route took it (``NextTurnMessages.intake``, DE44zi), for its
    run's retained handoff."""

    text: str
    images: tuple[ImageContent, ...] = ()
    provider_text: str | None = None
    mark: int | None = None

    @property
    def content(self) -> str | AgentUserMessage:
        """The stored input: the text, or a user message with its images;
        text the product refuses refuses ``invalid_request`` here too."""
        if not self.images:
            return self.text
        try:
            return AgentUserMessage(ProductContent(self.text), self.images)
        except (TypeError, ValueError):
            raise DurableProductError("invalid_request") from None


def resolve_references(
    content: str, workspace: Path, diagnostic: Callable[[str], None] | None
) -> OrdinaryInput:
    """``content``'s ``@path`` and ``@image:`` references as the ordinary loop
    resolves an accepted prompt's (``CodingAcceptedInputPreparer``): the same
    resolvers under the same limits, the same diagnostic lines in the same
    order (a missing or unreadable file is skipped with its line), the
    excerpts as the provider text and the loaded images (DE44t)."""
    files = resolve_file_references(content, workspace_root=workspace)
    images = resolve_image_attachments(content, workspace_root=workspace)
    if diagnostic is not None:
        for line in (*files.diagnostics(), *images.diagnostics()):
            diagnostic(line)
    return OrdinaryInput(
        content,
        tuple(
            ImageContent(attachment.data_base64, attachment.media_type)
            for attachment in images.attachments()
        ),
        files.augmented_prompt(content) if files.used else None,
    )


def ordinary_resources(
    workspace: Path,
    settings: SettingsManager | None,
    options: RuntimeResourceOptions | None,
) -> WorkspaceResources:
    """The skills, prompt templates and custom commands the ordinary session
    discovers (``wiring``: package resources, the explicit paths, the
    defaults, the settings' enablement) and its theme registry (DE44m)."""
    from pipy_harness.native.package_runtime import compose_package_runtime
    from pipy_harness.native.resource_loading import RuntimeResourceOptions
    from pipy_harness.native.resources import WorkspaceResources

    options = options or RuntimeResourceOptions.empty()
    settings = settings or SettingsManager.for_workspace(
        workspace, project_trusted=False
    )
    package_roots = compose_package_runtime(
        settings,
        workspace,
        include_package_themes=not options.no_themes,
        explicit_theme_paths=options.theme_paths,
    )
    return WorkspaceResources.discover(
        workspace,
        package_roots=package_roots,
        explicit_skill_paths=options.skill_paths,
        explicit_prompt_template_paths=options.prompt_template_paths,
        include_skills_defaults=not options.no_skills,
        include_prompt_template_defaults=not options.no_prompt_templates,
        include_workspace_defaults=settings.project_trusted,
    ).with_enablement(
        skills_patterns=settings.get_skills_patterns(),
        prompts_patterns=settings.get_prompts_patterns(),
        enable_skill_commands=settings.get_enable_skill_commands(),
    )


def expand_prompt(
    content: str,
    resources: WorkspaceResources,
    commands: frozenset[str],
    suffix: str,
    diagnostic: Callable[[str], None] | None = None,
    hooks: OrdinaryHooks | None = None,
    *,
    workspace: Path,
    mcp: Callable[[str], bool] | None = None,
) -> OrdinaryInput | None:
    """The input an ordinary prompt admits (DE44m), as Pi's ``prompt`` and the
    ordinary automation modes resolve it (``dispatch_prompt``), ``None`` when
    it admits nothing. A ``/name`` naming an extension command runs it
    (DE44v, ``hooks``; its failure goes to ``diagnostic`` as the ordinary
    prompt mode reports it) and admits nothing; one ``hooks`` does not run
    (``/mcp``) refuses ``commands`` unless ``mcp`` ran it (DE44za). Then the
    ``input`` hooks see the typed
    text: one may change it or handle it (nothing is admitted). A skill
    command, prompt template or custom command in their text is expanded and
    its expansion is the input (the ordinary resource turn stores it as the
    user message and reads no reference in it); every other text, an unknown
    ``/name`` included, is the input as it stands with its references
    resolved (``resolve_references``, DE44t) from the hooks' text, as the
    ordinary loop resolves them after its ``input`` hooks. A resource's
    message and the references' lines go to ``diagnostic``."""
    from pipy_harness.native.resources import dispatch_resource_command

    if content.startswith("/") and _command(
        content, commands, suffix, diagnostic, hooks, mcp
    ):
        return None
    mark = None
    if hooks is not None:
        mark = hooks.intake()
        hooked = hooks.input(content)
        if hooked is None:
            return None
        content = hooked
    if content.startswith("/"):
        resource = dispatch_resource_command(content, resources, prompt=True)
        if resource is not None:
            if resource.message and diagnostic is not None:
                diagnostic(resource.message)
            if resource.is_run:
                return OrdinaryInput(resource.provider_text or "", mark=mark)
    admitted = resolve_references(content, workspace, diagnostic)
    return dataclasses.replace(admitted, mark=mark)


def _command(
    content: str,
    commands: frozenset[str],
    suffix: str,
    diagnostic: Callable[[str], None] | None,
    hooks: OrdinaryHooks | None,
    mcp: Callable[[str], bool] | None = None,
) -> bool:
    """Whether ``content`` ran an extension command (DE44v) or ``/mcp``
    (``mcp``, DE44za); a command neither runs refuses ``commands``."""
    if hooks is not None and hooks.command(content) is not None:
        report = hooks.run_command(content).report()
        if report is not None and diagnostic is not None:
            diagnostic(report)
        return True
    if mcp is not None and mcp(content):
        return True
    # The extension dispatcher's split: the name ends at the first space.
    name = content[1:].partition(" ")[0]
    if name in commands:
        raise DurableOrdinaryUnsupported(
            "commands",
            f"send the text without the command (/{name} is not run by a "
            "durable session), " + suffix,
        )
    return False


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
    load_context_files: bool,
    *,
    tools: Mapping[str, ToolRegistration] | None,
    settings: SettingsManager | None = None,
    system_prompt_source: str | None = None,
    append_sources: list[str] | None = None,
    declared: Mapping[str, Any] | None = None,
    resources: RuntimeResourceOptions | None = None,
) -> str:
    """The system prompt the ordinary session composes with the same tools
    (``None``: the built-in tools), so a durable request carries the same
    one (preamble, tools and their rules, ``--system-prompt`` and
    ``--append-system-prompt`` sources, workspace instructions). Without
    ``settings`` project sources fail closed, as in the ordinary session
    without settings; the CLI passes the settings its trust decision
    built (DE44d).
    ``declared`` are the ports of a bound catalog's declared tools (DE44l:
    built-in, extension and MCP tools), listed instead of ``tools``.
    ``resources`` are the start's resource options (DE44m: ``--skill``,
    ``--prompt-template``, ``--no-skills``, ...), as the ordinary
    composition reads them."""
    from pipy_harness.native.resource_loading import RuntimeResourceOptions

    options = resources or RuntimeResourceOptions.empty()
    adapter = CodingSessionAdapter(
        provider=_PromptOnly(profile),
        tool_registry=(
            dict(declared)
            if declared is not None
            else None
            if tools is None
            else {name: registration.port for name, registration in tools.items()}
        ),
        instruction_loader=(
            default_workspace_instruction_loader
            if load_context_files
            else empty_workspace_instruction_loader
        ),
        settings_manager=settings,
        system_prompt_source=system_prompt_source,
        append_system_prompt_sources=append_sources,
        resource_options=options,
    )
    return adapter.prepare_session_context(workspace).system_prompt


def as_given(content: str) -> OrdinaryInput:
    """An input expanded before the session existed: admitted as it is."""
    return OrdinaryInput(content)


@dataclasses.dataclass(frozen=True)
class OrdinaryStart:
    """What one ordinary start composed (DE44m): the system prompt the
    ordinary session would send, the ``--tool-budget`` of the process (None:
    the SDK names none, so a store keeps its budget, as Pi's ``configure``
    changes only what it is given), the resources its prompts may name and
    the extension commands they may not (``expand``). Every route stores the
    prompt and budget at its boundary (``configure``), before its first
    admission."""

    system_prompt: str
    tool_budget: int | None
    resources: WorkspaceResources
    commands: frozenset[str]
    # The directory ``@path`` and ``@image:`` references resolve in (DE44t).
    workspace: Path
    # The bound ``input`` hooks and extension commands (DE44v).
    hooks: OrdinaryHooks | None = None
    # DE44zh: makes the source of the catalog bound again after a ``/mcp``
    # form changed a server, with this start's prompt over it, one per
    # product session (``OrdinaryCatalog.follower``).
    catalog: Callable[[], Callable[[], CatalogChange | None]] | None = None

    def expander(
        self,
        suffix: str,
        diagnostic: Callable[[str], None] | None = None,
        *,
        mcp: Callable[[str], bool] | None = None,
    ) -> Callable[[str], OrdinaryInput | None]:
        """``mcp`` runs a ``/mcp`` prompt where the route binds it
        (DE44za: print and JSON), whether it ran."""
        return lambda text: expand_prompt(
            text,
            self.resources,
            self.commands,
            suffix,
            diagnostic,
            self.hooks,
            workspace=self.workspace,
            mcp=mcp,
        )

    def options(self) -> dict[str, Any]:
        """What every route configures before its first admission: the
        prompt and budget (stored) and, when an extension has
        ``before_agent_start`` hooks, those hooks (DE44zc, not stored); with
        extensions bound, their next-turn custom messages (DE44zf)."""
        options: dict[str, Any] = {
            "system_prompt": self.system_prompt,
            "tool_budget": self.tool_budget,
        }
        if self.hooks is not None:
            options["next_turn"] = self.hooks.messages
            if self.hooks.runs_before_run():
                options["before_run"] = self.hooks.before_run
        if self.catalog is not None:
            options["catalog"] = self.catalog()
        return options

    def apply(self, configure: Callable[..., object]) -> None:
        configure(**self.options())


def ordinary_start(
    workspace: Path,
    profile: DurableProviderProfile,
    catalog: OrdinaryCatalog,
    *,
    settings: SettingsManager | None,
    resources: RuntimeResourceOptions | None,
    load_context_files: bool = True,
    system_prompt_source: str | None = None,
    append_sources: list[str] | None = None,
    tool_budget: int | None = None,
) -> OrdinaryStart:
    """Compose an ordinary start over the bound ``catalog``: the ordinary
    system prompt under ``settings`` and ``resources`` and the resources
    and commands its prompts resolve against. ``profile`` is the route's,
    an extension provider's model bound to the catalog's extension
    (``OrdinaryCatalog.provider_profile``, DE44zd); one the catalog cannot
    run refuses ``extension_providers`` (DE44za)."""
    if catalog.provider_profile(profile) is not profile:
        raise DurableOrdinaryUnsupported(
            "extension_providers",
            "bind the profile to the route's catalog first",
        )
    catalog.refuse_agent_start(profile)

    def compose() -> str:
        # Over the catalog as it is bound now (DE44zh: also after a
        # rebinding within the lifetime).
        return ordinary_system_prompt(
            workspace,
            profile,
            load_context_files,
            tools=catalog.tools,
            declared=catalog.declared,
            settings=settings,
            system_prompt_source=system_prompt_source,
            append_sources=append_sources,
            resources=resources,
        )

    return OrdinaryStart(
        compose(),
        tool_budget,
        ordinary_resources(workspace, settings, resources),
        catalog.command_names(),
        workspace,
        catalog.hooks,
        catalog.follower(compose),
    )


__all__ = [
    "ALWAYS_DURABLE",
    "LEGACY",
    "DurableOrdinaryUnsupported",
    "OrdinaryInput",
    "OrdinaryStart",
    "as_given",
    "expand_prompt",
    "ordinary_resources",
    "ordinary_start",
    "ordinary_system_prompt",
    "resolve_references",
]
