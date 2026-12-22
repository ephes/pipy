"""Command-line interface for the pipy product harness."""

from __future__ import annotations

# The durable subcommand dispatches before constructing an interactive adapter.
__lazy_modules__ = (
    "pipy_harness.adapters",
    "pipy_harness.adapters.native",
    "pipy_harness.native",
    "pipy_harness.native.catalog_state",
    "pipy_harness.native.export_distribution",
    "pipy_harness.native.package_runtime",
    "pipy_harness.native.repl_state",
    "pipy_harness.native.session_tree_commands",
    "pipy_harness.native.tools.registry",
    "pipy_harness.native.workspace_context",
)

import argparse
import json
import os
import subprocess
import sys
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.adapters import (
    PipyNativeAdapter,
    SubprocessAdapter,
)
from pipy_harness.adapters.native import CodingSessionAdapter
from pipy_harness.capture import CapturePolicy
from pipy_harness.exit_signals import exit_on_termination_signals
from pipy_harness.models import (
    RunRequest,
)
from pipy_harness.native import (
    DEFAULT_NATIVE_MODELS,
    SUPPORTED_REPL_INPUT_RUNTIMES,
    NativeDefaultsStore,
    NativeModelSelection,
    NativeReplProviderState,
    OpenAICodexAuthManager,
    OpenAICodexProviderError,
    ProviderPort,
    ReplInputUnavailableError,
    default_native_defaults_path,
    default_openai_codex_auth_path,
    default_selection_for,
    validate_native_repl_input_runtime,
)
from pipy_harness.native.agent.loop_policy import MAX_AGENT_TOOL_BUDGET
from pipy_harness.native.auth_store import AuthStore
from pipy_harness.native.catalog import THINKING_LEVELS
from pipy_harness.native.catalog_state import ProviderCatalogState, format_list_models
from pipy_harness.native.export_distribution import (
    NativeExportError,
    export_from_file,
)
from pipy_harness.native.extensions.contracts import (
    ExtensionActivationBatch,
)
from pipy_harness.native.package_runtime import compose_package_runtime
from pipy_harness.native.prompt_history import PromptHistoryStore
from pipy_harness.native.provider import StreamChunkSink
from pipy_harness.native.provider_construction import ConstructionOptions
from pipy_harness.native.provider_registry import (
    native_provider_spec,
)
from pipy_harness.native.repl_state import ModelRuntime
from pipy_harness.native.resource_loading import RuntimeResourceOptions
from pipy_harness.native.session_tree_commands import StartupSessionAborted
from pipy_harness.native.settings import (
    SettingsManager,
    local_state_base_defaults,
    retry_policy_from_settings,
    timeout_ms_to_seconds,
)
from pipy_harness.native.themes import (
    THEME_ENV_VAR,
    NativeThemeStore,
    resolve_active_theme_name,
)
from pipy_harness.native.thinking import DEFAULT_THINKING_LEVEL
from pipy_harness.native.tool_capabilities import (
    ToolFilterOptions,
    apply_tool_modifiers,
)
from pipy_harness.native.tools import ToolPort
from pipy_harness.native.tools.registry import production_tool_registry
from pipy_harness.native.version_check import (
    PIPY_OFFLINE_ENV,
    PIPY_SKIP_VERSION_CHECK_ENV,
    compare_versions,
    fetch_latest_pipy_version,
    pipy_version,
    self_update_plan,
)
from pipy_harness.native.workspace_context import (
    default_workspace_instruction_loader,
    empty_workspace_instruction_loader,
)
from pipy_harness.runner import (
    FileSessionRecorder,
    HarnessRunner,
    NullSessionRecorder,
)

if TYPE_CHECKING:
    from pipy_harness.native.project_trust import (
        ProjectTrustOption,
        ProjectTrustResolution,
    )


STREAMING_NATIVE_PROVIDERS = frozenset({"openai-codex", "fake"})
"""Native providers that advertise streaming text deltas through
`ProviderPort.complete(..., stream_sink=...)`. `--stream` fails closed
with a stderr diagnostic when the active provider is not in this set."""


def _add_trust_override_flags(parser: argparse.ArgumentParser) -> None:
    parser.set_defaults(trust_override=None)
    parser.add_argument(
        "--approve",
        "-a",
        dest="trust_override",
        action="store_const",
        const=True,
        help="Trust project-local inputs for this command only; do not persist.",
    )
    parser.add_argument(
        "--no-approve",
        "-na",
        dest="trust_override",
        action="store_const",
        const=False,
        help="Ignore project-local inputs for this command only; do not persist.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipy",
        usage="pipy [options] [prompt]\n       pipy <command> ...",
        description=(
            "pipy is an interactive coding agent. Run `pipy` (or `pipy "
            '"<prompt>"`) to start the interactive session; a bare positional '
            "prompt seeds the first message. The subcommands below "
            "(auth/run/config/install/...) cover one-shot and management tasks; "
            "`pipy repl --help` lists every interactive/automation flag."
        ),
        epilog=(
            "Without a recognized subcommand or top-level flag, pipy launches "
            "the interactive session. The prompt is a single token, so quote it: "
            '`pipy`, `pipy "explain this code"`, `pipy "@file.py summarize"` '
            "(an @file reference works inside the quoted prompt), `pipy -p "
            '"one-shot"`. Use `pipy repl "<word>"` or `pipy -p "<word>"` to send '
            'a subcommand name (e.g. "auth") as a prompt.'
        ),
    )
    parser.add_argument(
        "--version",
        "-v",
        action="version",
        version=f"pipy {pipy_version()}",
        help="Print the pipy version and exit.",
    )
    parser.add_argument(
        "--export",
        nargs="+",
        metavar="FILE",
        help="Export a native session JSONL file to HTML and exit; optional second value is output path.",
    )
    subparsers = parser.add_subparsers(dest="command", required=False)

    subparsers.add_parser(
        "durable",
        add_help=False,
        help="Opt-in native durable start/resume/inspect (pipy durable --help).",
    )

    from pipy_harness.native.codemode.cli import configure_parser

    codemode_parser = subparsers.add_parser(
        "codemode", help="Install or check the optional Python codemode runtime."
    )
    configure_parser(codemode_parser, dest="codemode_command")

    auth_parser = subparsers.add_parser("auth", help="Manage provider authentication.")
    auth_subparsers = auth_parser.add_subparsers(dest="auth_provider", required=True)
    openai_codex_auth = auth_subparsers.add_parser(
        "openai-codex",
        help="Manage OpenAI Codex subscription OAuth credentials.",
    )
    openai_codex_auth_subparsers = openai_codex_auth.add_subparsers(
        dest="auth_action", required=True
    )
    openai_codex_login = openai_codex_auth_subparsers.add_parser(
        "login",
        help="Run OpenAI Codex OAuth login and store pipy-owned credentials.",
    )
    openai_codex_login.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the OAuth URL without attempting to open a browser.",
    )

    run_parser = subparsers.add_parser(
        "run", help="Run one agent command with partial capture."
    )
    run_parser.add_argument(
        "--agent", required=True, help="Logical agent name, for example codex."
    )
    run_parser.add_argument(
        "--slug", required=True, help="Short run label for the session filename."
    )
    run_parser.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Working directory for the child process. Defaults to the current directory.",
    )
    run_parser.add_argument("--goal", help="Optional short goal for the run record.")
    run_parser.add_argument(
        "--native-provider",
        help=(
            "Native provider for --agent pipy-native (built-in or a custom "
            "models.json provider). Defaults to the deterministic fake provider."
        ),
    )
    run_parser.add_argument(
        "--native-model",
        help=(
            "Native model identifier for --agent pipy-native. Defaults to fake-native-bootstrap "
            "for --native-provider fake and is required for real native providers."
        ),
    )
    run_parser.add_argument(
        "--stream",
        action="store_true",
        help=(
            "Stream provider-emitted assistant text deltas to stdout. Requires "
            "--agent pipy-native and a streaming-capable native provider "
            "(openai-codex or fake). Off by default; the final buffered "
            "result is still emitted on completion."
        ),
    )
    run_parser.add_argument(
        "--record-files",
        action="store_true",
        help="Record changed git file paths only, not diffs or contents.",
    )
    run_parser.add_argument(
        "--root",
        type=Path,
        help="Session root. Defaults to PIPY_SESSION_DIR or ~/.local/state/pipy/sessions.",
    )
    run_parser.add_argument(
        "native_command", nargs=argparse.REMAINDER, help="Command to run after --."
    )

    repl_parser = subparsers.add_parser(
        "repl",
        help="Run the bounded pipy-native REPL.",
    )
    repl_parser.add_argument(
        "--agent",
        default="pipy-native",
        help="Logical agent name. Only pipy-native is supported. Defaults to pipy-native.",
    )
    repl_parser.add_argument(
        "--slug",
        # ``None`` when omitted, so a durable start can tell a given one
        # (DE44h); the record's label defaults to native-repl.
        default=None,
        help="Short run label for the session filename. Defaults to native-repl.",
    )
    repl_parser.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Working directory for the native provider. Defaults to the current directory.",
    )
    repl_parser.set_defaults(trust_override=None)
    repl_parser.add_argument(
        "--approve",
        "-a",
        dest="trust_override",
        action="store_const",
        const=True,
        help=(
            "Trust project settings/resources for this run only. Does not "
            "write trust.json; when repeated with --no-approve, the last flag wins."
        ),
    )
    repl_parser.add_argument(
        "--no-approve",
        "-na",
        dest="trust_override",
        action="store_const",
        const=False,
        help=(
            "Disable project settings/resources for this run only. Does not "
            "write trust.json; when repeated with --approve, the last flag wins."
        ),
    )
    repl_parser.add_argument(
        "--goal",
        help="Optional short goal for the REPL run record. Conversation turns are not archived.",
    )
    repl_parser.add_argument(
        "--native-provider",
        help=(
            "Native provider for --agent pipy-native (built-in or a custom "
            "models.json provider). A legacy session (PIPY_DURABLE_DEFAULT=0) "
            "defaults to the deterministic fake provider; a durable session, "
            "the default, needs a catalog provider and model."
        ),
    )
    repl_parser.add_argument(
        "--native-model",
        help=(
            "Native model identifier for --agent pipy-native. Defaults to fake-native-bootstrap "
            "for --native-provider fake and is required for real native providers."
        ),
    )
    repl_parser.add_argument(
        "--root",
        type=Path,
        help="Session root. Defaults to PIPY_SESSION_DIR or ~/.local/state/pipy/sessions.",
    )
    repl_parser.add_argument(
        "--input-runtime",
        choices=SUPPORTED_REPL_INPUT_RUNTIMES,
        default="auto",
        help=(
            "Native REPL input runtime. auto prefers prompt-toolkit when it is "
            "available on real TTY streams, then falls back to the stdlib "
            "readline editor (Tab completion, no external deps), and finally "
            "to plain stdin/stderr."
        ),
    )
    repl_parser.add_argument(
        "--tool-budget",
        type=int,
        default=50,
        help=(
            "Per-user-turn tool invocation budget for the model-driven tool "
            "loop. Default 50, capped at 200."
        ),
    )
    repl_parser.add_argument(
        "--mode",
        choices=["text", "json", "rpc"],
        default="text",
        help=(
            "Headless automation mode (Pi-compatible). text (default) is the "
            "interactive REPL, or with --print/-p a one-shot final-text run "
            "(piped non-TTY stdin stays interactive REPL input — use --print or "
            "--mode json for one-shot). json emits the native session header then "
            "the full Pi-shaped session event stream as LF-only JSONL on stdout. "
            "rpc starts the long-lived stdin/stdout JSONL command protocol. See "
            "docs/automation-rpc.md."
        ),
    )
    repl_parser.add_argument(
        "--print",
        "-p",
        dest="print_mode",
        action="store_true",
        help=(
            "Run one non-interactive turn and print only the final assistant "
            "text to stdout (Pi -p). Consumes the trailing positional prompt."
        ),
    )
    repl_parser.add_argument(
        "prompt",
        nargs="?",
        default=None,
        help=(
            "Single positional prompt: the one-shot text for --mode json / "
            "--print, or the seed for the interactive session's first message "
            "(quote it; an @file reference works inside the quoted prompt)."
        ),
    )
    repl_parser.add_argument(
        "--extension",
        "-e",
        dest="extensions",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "Load an extension file, extension directory, or directory of "
            "extensions for this run, or a built-in extension such as "
            "builtin:mcp. May be repeated. Explicit extensions still load "
            "with --no-extensions."
        ),
    )
    repl_parser.add_argument(
        "--no-extensions",
        "-ne",
        action="store_true",
        help=(
            "Disable default workspace/global/package extension discovery and "
            "the built-in extensions (mcp, codemode, tool-search) for this run. "
            "Explicit --extension paths still load, and --extension "
            "builtin:<name> keeps a built-in extension."
        ),
    )
    repl_parser.add_argument(
        "--no-mcp",
        action="store_true",
        help=(
            "Disable the built-in MCP support for this run: no mcp.json is "
            "read, no server connects and there are no MCP tools."
        ),
    )
    repl_parser.add_argument(
        "--skill",
        dest="skills",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "Load a skill Markdown file or directory for this run. May be "
            "repeated. Explicit skills still load with --no-skills."
        ),
    )
    repl_parser.add_argument(
        "--no-skills",
        "-ns",
        action="store_true",
        help=(
            "Disable default workspace/global/package skill discovery for this "
            "run. Explicit --skill paths still load."
        ),
    )
    repl_parser.add_argument(
        "--prompt-template",
        dest="prompt_templates",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "Load a prompt-template Markdown file or directory for this run. "
            "May be repeated. Explicit templates still load with "
            "--no-prompt-templates."
        ),
    )
    repl_parser.add_argument(
        "--no-prompt-templates",
        "-np",
        action="store_true",
        help=(
            "Disable default workspace/global/package prompt-template "
            "discovery for this run. Explicit --prompt-template paths still "
            "load."
        ),
    )
    repl_parser.add_argument(
        "--theme",
        dest="themes",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "Load a theme TOML file or directory for this run. This makes the "
            "theme selectable by settings, PIPY_THEME, or the /settings theme "
            "picker; it does not select the active theme by itself."
        ),
    )
    repl_parser.add_argument(
        "--no-themes",
        action="store_true",
        help=(
            "Disable package theme discovery for this run. Explicit --theme "
            "paths and built-in themes remain available."
        ),
    )
    # Retired metadata-only session flags. They are still *recognized* (hidden)
    # so they fail with a clear retirement message instead of argparse silently
    # abbreviating "--resume" to "--resume-session" (the picker flag) and
    # treating the value as a positional prompt.
    repl_parser.add_argument(
        "--resume",
        dest="retired_resume",
        metavar="RECORD",
        help=argparse.SUPPRESS,
    )
    repl_parser.add_argument(
        "--branch",
        dest="retired_branch",
        metavar="LABEL",
        help=argparse.SUPPRESS,
    )
    # Native product session-tree startup controls (Pi-style). These select
    # the durable native session under the native-session store; ``pipy-session``
    # remains a separate metadata archive and is never the product source.
    repl_parser.add_argument(
        "-c",
        "--continue",
        dest="continue_recent",
        action="store_true",
        help=(
            "Continue the most recent native product session for this workspace "
            "(Pi `-c`). Creates a fresh native session when none exists."
        ),
    )
    repl_parser.add_argument(
        "-r",
        "--resume-session",
        dest="resume_picker",
        action="store_true",
        help=(
            "Open the native product session at startup (Pi `-r`). In a TTY this "
            "is the interactive picker; otherwise it continues the most recent "
            "native session."
        ),
    )
    repl_parser.add_argument(
        "--session",
        dest="session_target",
        metavar="PATH_OR_ID",
        help=(
            "Open a specific native product session file or partial id "
            "(Pi `--session`)."
        ),
    )
    repl_parser.add_argument(
        "--fork",
        dest="fork_target",
        metavar="PATH_OR_ID",
        help=(
            "Fork a native product session file or partial id into a new native "
            "session (Pi `--fork`)."
        ),
    )
    repl_parser.add_argument(
        "--session-id",
        dest="session_id",
        metavar="ID",
        help=(
            "Open the native product session with this exact id for the current "
            "workspace, or create a fresh one carrying it (Pi `--session-id`). "
            "Mutually exclusive with --session/--continue/--resume-session/"
            "--no-session."
        ),
    )
    repl_parser.add_argument(
        "--session-dir",
        dest="session_dir",
        metavar="DIR",
        help=(
            "Use DIR as the native session store root instead of the default "
            "state directory (Pi `--session-dir`). Per-project session files "
            "live in encoded-cwd subdirectories under it."
        ),
    )
    repl_parser.add_argument(
        "-n",
        "--name",
        dest="session_name",
        metavar="NAME",
        help=(
            "Name the native product session for this run (Pi `--name`/`-n`). "
            "Applied after the session is created/opened/forked."
        ),
    )
    repl_parser.add_argument(
        "--no-session",
        dest="no_session",
        action="store_true",
        help=(
            "Ephemeral mode (Pi `--no-session`): do not create or write a native "
            "session tree, and suppress the pipy-session metadata archive record "
            "for this run."
        ),
    )
    repl_parser.add_argument(
        "--system-prompt",
        dest="system_prompt",
        metavar="TEXT_OR_FILE",
        help=(
            "Replace the default system prompt (Pi `--system-prompt`). The value "
            "is literal text, or a file path when it names an existing file "
            "(read unbounded). Also auto-discovered from .pipy/SYSTEM.md then "
            "<config>/SYSTEM.md when omitted."
        ),
    )
    repl_parser.add_argument(
        "--append-system-prompt",
        dest="append_system_prompt",
        metavar="TEXT_OR_FILE",
        action="append",
        help=(
            "Append to the system prompt (Pi `--append-system-prompt`, "
            "repeatable). Each value is literal text or an existing file path. "
            "Also auto-discovered from .pipy/APPEND_SYSTEM.md then "
            "<config>/APPEND_SYSTEM.md when omitted."
        ),
    )
    repl_parser.add_argument(
        "--no-context-files",
        "-nc",
        dest="no_context_files",
        action="store_true",
        help=(
            "Disable AGENTS.md / pipy.md context-file discovery for this run "
            "(Pi `--no-context-files`/`-nc`): no instruction files are read, "
            "injected into the system prompt, or recorded as safe metadata."
        ),
    )
    repl_parser.add_argument(
        "--verbose",
        dest="verbose_startup",
        action="store_true",
        help=(
            "Force verbose startup chrome for this run, overriding the "
            "quietStartup setting without changing it (Pi `--verbose`)."
        ),
    )
    repl_parser.add_argument(
        "--offline",
        dest="offline",
        action="store_true",
        help="Disable startup network operations for this run (same as PIPY_OFFLINE=1).",
    )

    # Listed for `pipy --help` and the router; `main` hands the arguments of
    # `pipy mcp` to the command's own parser before argparse sees them.
    subparsers.add_parser(
        "mcp",
        add_help=False,
        help="Add, remove and check MCP servers (`pipy mcp --help`).",
    )

    config_parser = subparsers.add_parser(
        "config",
        help=(
            "View or toggle resource enablement (skills/prompts/themes/"
            "extensions and the built-in MCP support)."
        ),
    )
    config_parser.add_argument(
        "action",
        nargs="?",
        choices=["list", "enable", "disable", "inherit"],
        default="list",
        help="list (default) shows discovered resources and their enabled state; "
        "enable/disable write a +pattern/-pattern entry to settings; inherit "
        "removes a project's entries for a built-in, so the user settings "
        "decide again.",
    )
    config_parser.add_argument(
        "resource_type",
        nargs="?",
        choices=["skill", "prompt", "theme", "extension", "builtin"],
        help="Resource type for enable/disable/inherit; builtin names a part of "
        "pipy (mcp, codemode, tool-search).",
    )
    config_parser.add_argument(
        "name", nargs="?", help="Resource name (or glob) for enable/disable."
    )
    config_parser.add_argument(
        "--scope",
        choices=["global", "project"],
        default=None,
        help="Settings scope to write to (default global; inherit always "
        "writes the project settings).",
    )
    config_parser.add_argument(
        "-l",
        "--local",
        dest="scope",
        action="store_const",
        const="project",
        help="Write project-local resource config (.pipy/settings.json).",
    )
    config_parser.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Workspace directory for project scope and resource discovery.",
    )
    config_parser.add_argument(
        "--json",
        dest="config_json",
        action="store_true",
        help="Emit machine-readable JSON (for list).",
    )
    _add_trust_override_flags(config_parser)

    # Package manager. `config` above is the resource
    # enable/disable surface; these manage the `packages` settings array.
    for _name, _help in (
        ("install", "Install an extension package source."),
        ("remove", "Remove a configured package source."),
        ("uninstall", "Remove a configured package source (alias of remove)."),
    ):
        _pkg = subparsers.add_parser(_name, help=_help)
        _pkg.add_argument("source", help="Local-path or git package source.")
        _pkg.add_argument(
            "-l",
            "--local",
            action="store_true",
            help="Write to project settings (.pipy/settings.json) instead of user.",
        )
        _pkg.add_argument(
            "--cwd", type=Path, default=Path.cwd(), help="Workspace root."
        )
        _add_trust_override_flags(_pkg)
    _list = subparsers.add_parser("list", help="List configured packages.")
    _list.add_argument("--cwd", type=Path, default=Path.cwd(), help="Workspace root.")
    _add_trust_override_flags(_list)

    update_parser = subparsers.add_parser(
        "update",
        help="Update pipy itself and installed extension packages.",
    )
    update_parser.add_argument(
        "target",
        nargs="?",
        default=None,
        help=(
            "Update target. Bare `pipy update` updates packages and pipy; "
            "`self`/`pipy` updates pipy only; any other value updates one package."
        ),
    )
    update_parser.add_argument(
        "--extensions",
        action="store_true",
        help="Update installed extension packages only.",
    )
    update_parser.add_argument(
        "--extension",
        dest="extension_source",
        help="Update one installed extension package source.",
    )
    update_parser.add_argument(
        "--force", action="store_true", help="Run even if already current."
    )
    update_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the planned update command/targets without executing them.",
    )
    update_parser.add_argument(
        "--cwd", type=Path, default=Path.cwd(), help="Workspace root."
    )

    _add_catalog_flags(run_parser)
    _add_catalog_flags(repl_parser)

    return parser


def _add_catalog_flags(parser: argparse.ArgumentParser) -> None:
    """Provider/model catalog flags shared by ``run`` and ``repl`` (Pi parity)."""

    parser.add_argument(
        "--list-models",
        dest="list_models",
        nargs="?",
        const="",
        default=None,
        metavar="SEARCH",
        help=(
            "Print the table of available provider/models (optionally fuzzy-"
            "filtered by SEARCH over 'provider id') and exit. Runs no provider "
            "turn."
        ),
    )
    parser.add_argument(
        "--thinking",
        dest="thinking",
        default=None,
        metavar="LEVEL",
        help=(
            "Accepted thinking level: off|minimal|low|medium|high|xhigh|max. "
            "Stored in local provider-selection state and mapped into provider "
            "requests for catalog-backed adapters that advertise a thinking "
            "shape. Invalid values warn and fall back to the default."
        ),
    )
    parser.add_argument(
        "--models",
        dest="scoped_models",
        default=None,
        metavar="PATTERNS",
        help=(
            "Comma-separated model patterns (globs, each with an optional "
            ":level suffix which is ignored for scoping). In `pipy repl` these "
            "apply as a final CLI override of `enabledModels`, constraining the "
            "`/scoped-models` set and Ctrl+P cycling for the session (CLI wins "
            "over settings.json). The per-pattern :level initial preference is "
            "not yet applied (see docs/provider-catalog.md)."
        ),
    )
    parser.add_argument(
        "--api-key",
        dest="api_key",
        default=None,
        help=(
            "Runtime API key override for the selected catalog-backed provider. "
            "It wins over stored/env/models.json auth where the adapter uses "
            "API-key auth and is kept out of archives."
        ),
    )
    parser.add_argument(
        "--no-tools",
        "-nt",
        dest="no_tools",
        action="store_true",
        help="Disable all tools by default (built-in and extension).",
    )
    parser.add_argument(
        "--no-builtin-tools",
        "-nbt",
        dest="no_builtin_tools",
        action="store_true",
        help="Disable built-in tools by default but keep extension/custom tools enabled.",
    )
    parser.add_argument(
        "--tools",
        "-t",
        dest="tools",
        default=None,
        metavar="TOOLS",
        help=(
            "Comma-separated allowlist of tool names or patterns (* matches any "
            "characters), or exact +name/-name modifiers of defaultTools."
        ),
    )
    parser.add_argument(
        "--exclude-tools",
        "-xt",
        dest="exclude_tools",
        default=None,
        metavar="TOOLS",
        help=(
            "Comma-separated tool names or patterns (* matches any characters) "
            "to disable."
        ),
    )


def _parse_tool_name_list(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(name for name in (part.strip() for part in value.split(",")) if name)


def _tool_filter_options_from_args(args: Any) -> ToolFilterOptions:
    entries = _parse_tool_name_list(getattr(args, "tools", None))
    modifiers = tuple(entry for entry in entries if entry.startswith(("+", "-")))
    if modifiers and len(modifiers) != len(entries):
        raise ValueError("tool names cannot be mixed with +name or -name entries")
    pattern = next((entry for entry in modifiers if "*" in entry), None)
    if pattern is not None:
        raise ValueError(
            f"+name and -name entries take exact tool names, not patterns: {pattern}"
        )
    exclude = _parse_tool_name_list(getattr(args, "exclude_tools", None))
    no_tools = bool(getattr(args, "no_tools", False))
    no_builtin_tools = bool(getattr(args, "no_builtin_tools", False)) and not no_tools
    # Pi ``createAgentSession``: the no-tools flags only empty the default
    # selection. Modifiers then start from nothing, and with ``--no-tools``
    # what they select is the allowlist. A plain list, also an empty one,
    # replaces the selection and is the allowlist whatever the flags say.
    if modifiers:
        if no_tools:
            allow = apply_tool_modifiers((), modifiers)
            return ToolFilterOptions(allow=allow, exclude=exclude, no_tools=not allow)
        return ToolFilterOptions(
            modifiers=modifiers, exclude=exclude, no_builtin_tools=no_builtin_tools
        )
    if getattr(args, "tools", None) is not None:
        return ToolFilterOptions(allow=entries, exclude=exclude, no_tools=not entries)
    return ToolFilterOptions(
        exclude=exclude, no_tools=no_tools, no_builtin_tools=no_builtin_tools
    )


def _parser_subcommands(parser: argparse.ArgumentParser) -> frozenset[str]:
    """Return the registered subcommand names from a built parser.

    Read once from the argparse subparser action so the router stays in sync
    with ``build_parser`` instead of carrying a hand-maintained copy that can
    drift when a subcommand is added or removed.
    """

    names: set[str] = set()
    subparsers = getattr(parser, "_subparsers", None)
    if subparsers is not None:
        for action in subparsers._group_actions:
            choices = getattr(action, "choices", None)
            if choices:
                names.update(choices.keys())
    return frozenset(names)


# Built once from the parser's subparser names so the router never drifts from
# ``build_parser``. ``auth run repl config install remove uninstall list update``.
KNOWN_SUBCOMMANDS: frozenset[str] = _parser_subcommands(build_parser())

# Root-level-only options handled by the top-level parser (help/version/export).
# A bare invocation that starts with one of these is dispatched unchanged and
# never re-routed into the implicit ``repl``. The catalog flags (``--list-models``
# et al.) live on the ``repl``/``run`` subparsers, so they intentionally fall
# through to the ``repl`` injection below.
_TOP_LEVEL_ONLY_FLAGS: frozenset[str] = frozenset(
    {"-h", "--help", "-v", "--version", "--export"}
)


def route_argv(
    argv: list[str], known_subcommands: "frozenset[str] | set[str]"
) -> list[str]:
    """Inject ``repl`` for non-subcommand invocations (Pi-shape top-level).

    - empty argv -> ``["repl"]`` (bare ``pipy`` -> interactive)
    - first token is a known subcommand -> unchanged
    - first token is a root-level-only flag -> unchanged (help/version/export),
      including the ``--flag=value`` form (e.g. ``--export=session.jsonl``)
    - otherwise -> ``["repl", *argv]`` so the existing ``repl`` subparser owns
      the positional prompt, repl flags, ``@files``, etc.

    Reserved-word exception: a bare first token that is *exactly* a subcommand
    name (``pipy auth``) dispatches that subcommand even if it was meant as a
    one-word prompt; use ``pipy repl "<word>"`` / ``pipy -p "<word>"`` to force
    a prompt. A multi-word prompt is a single positional token and is never
    confused with a subcommand.
    """

    if not argv:
        return ["repl"]
    first = argv[0]
    if first in known_subcommands:
        return list(argv)
    # Treat both ``--export FILE`` and ``--export=FILE`` as top-level: argparse
    # accepts the ``--flag=value`` form, so compare the part before ``=`` against
    # the root-only set as well as the exact token.
    if (
        first in _TOP_LEVEL_ONLY_FLAGS
        or first.split("=", 1)[0] in _TOP_LEVEL_ONLY_FLAGS
    ):
        return list(argv)
    return ["repl", *argv]


# Retired automation flags mapped to a guidance message pointing at the
# replacement. ``run`` has no extension-flag passthrough (argparse would only say
# "unrecognized arguments"), and ``repl`` would otherwise route an unknown flag
# into the extension-flag tail and surface it as an "unknown extension flag", so
# an explicit guard is needed to produce the migration guidance for each.
_REMOVED_FLAG_GUIDANCE: dict[str, str] = {
    "--native-output": (
        "--native-output was removed; use --mode json for the Pi-shaped session "
        'event stream (e.g. pipy repl --mode json "<prompt>"), or run '
        "pipy run --agent pipy-native for the metadata-recording one-shot path."
    ),
    "--archive-transcript": (
        "--archive-transcript was removed; the native session tree is the "
        "transcript. Use /export in-session or the top-level --export to write a "
        "portable copy."
    ),
}


def _guard_removed_flags(parser: argparse.ArgumentParser, argv: list[str]) -> None:
    """Reject retired flags with guidance pointing at the replacement.

    Detects a removed flag token (``--flag`` or ``--flag=value``) in the
    harness-option region and calls ``parser.error`` so the user gets a
    migration message instead of a bare "unrecognized arguments" / "unknown
    extension flag".

    Scanning stops at the first ``--`` separator: ``pipy run`` forwards the
    tokens after ``--`` to a child command (argparse.REMAINDER), so a child
    token that happens to be named like a retired pipy flag is left untouched.
    """

    for token in argv:
        if token == "--":
            break
        name = token.split("=", 1)[0]
        guidance = _REMOVED_FLAG_GUIDANCE.get(name)
        if guidance is not None:
            parser.error(guidance)


def _ordered_repl_extension_flag_tokens(
    raw_argv: list[str],
    args: Any,
    unknown_args: list[str],
) -> list[str]:
    """Return extension flag tokens in original argv order.

    ``argparse.parse_known_args`` leaves unknown option tokens in ``unknown_args``
    but can still bind a following bare value to the REPL's optional ``prompt``
    positional. For interactive text mode, that bare value belongs to the
    extension-flag tail, so reconstruct the tail from the original argv instead
    of appending the stolen prompt value at the end.
    """

    if (
        not unknown_args
        or getattr(args, "prompt", None) is None
        or getattr(args, "print_mode", False)
        or getattr(args, "mode", "text") != "text"
    ):
        return list(unknown_args)
    prompt = str(args.prompt)
    prompt_reclaimed = False
    remaining_unknown = list(unknown_args)
    ordered: list[str] = []
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        if remaining_unknown and token == remaining_unknown[0]:
            ordered.append(token)
            remaining_unknown.pop(0)
            if (
                not prompt_reclaimed
                and index + 1 < len(raw_argv)
                and raw_argv[index + 1] == prompt
            ):
                ordered.append(raw_argv[index + 1])
                prompt_reclaimed = True
                index += 2
                continue
            index += 1
            continue
        index += 1
    if prompt_reclaimed:
        args.prompt = None
        ordered.extend(remaining_unknown)
        return ordered
    return list(unknown_args)


def _bind_tool_modifier_values(argv: list[str]) -> list[str]:
    """Let argparse consume a leading -name as the --tools value, like Pi."""
    if not argv or argv[0] != "repl":
        return argv
    bound: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            bound.extend(argv[index:])
            break
        if (
            token in ("--tools", "-t")
            and index + 1 < len(argv)
            and argv[index + 1].startswith("-")
            and not argv[index + 1].startswith("--")
        ):
            bound.append(f"{token}={argv[index + 1]}")
            index += 2
        else:
            bound.append(token)
            index += 1
    return bound


def main(argv: list[str] | None = None) -> int:
    incoming = sys.argv[1:] if argv is None else argv
    if incoming[:1] == ["durable"]:
        # Before legacy signal handlers, argparse and all session/resource setup.
        from pipy_harness.durable_cli import durable_main

        return durable_main(list(incoming[1:]))
    # SIGTERM and SIGHUP unwind the command like any other exit, so a session
    # restores its terminal and ends its MCP servers (Pi's signal handlers).
    with exit_on_termination_signals():
        return _main(argv)


def _main(argv: list[str] | None) -> int:
    parser = build_parser()
    incoming_argv = sys.argv[1:] if argv is None else argv
    if incoming_argv[:1] == ["mcp"]:
        # Pi-shape: the command parses its own arguments, so the options of a
        # server command (`pipy mcp add files npx -y server`) pass through.
        return _cmd_mcp(list(incoming_argv[1:]))
    # Front-controller router (Pi-shape): bare ``pipy``, a positional prompt, or
    # bare repl flags launch the interactive product session by injecting the
    # implicit ``repl`` subcommand; subcommands and the root-only flags
    # (help/version/export) dispatch unchanged. The injected ``repl`` is what
    # the extension-flag passthrough below composes with.
    raw_argv = _bind_tool_modifier_values(
        route_argv(list(incoming_argv), KNOWN_SUBCOMMANDS)
    )
    # Retired automation flags (--native-output, --archive-transcript) produce a
    # migration message instead of argparse's generic "unrecognized arguments" /
    # the repl extension-flag passthrough's "unknown extension flag".
    _guard_removed_flags(parser, raw_argv)
    args, unknown_args = parser.parse_known_args(raw_argv)
    if bool(getattr(args, "offline", False)):
        os.environ[PIPY_OFFLINE_ENV] = "1"
        os.environ[PIPY_SKIP_VERSION_CHECK_ENV] = "1"
    if unknown_args and getattr(args, "command", None) != "repl":
        parser.error(f"unrecognized arguments: {' '.join(unknown_args)}")
    if unknown_args and getattr(args, "command", None) == "repl":
        unknown_args = _ordered_repl_extension_flag_tokens(
            raw_argv,
            args,
            unknown_args,
        )
    setattr(args, "extension_flag_tokens", tuple(unknown_args))

    try:
        if getattr(args, "export", None):
            return _cmd_product_export(args.export)
        if getattr(args, "list_models", None) is not None:
            cwd = getattr(args, "cwd", Path.cwd()).expanduser().resolve()
            options = _resource_options_from_args(args, report_load_errors=False)
            trust_resolution, pretrust_extensions = (
                _resolve_runtime_project_trust_startup(
                    args,
                    cwd,
                    app_mode="print",
                    resource_options=options,
                )
            )
            settings_manager = _build_runtime_settings(
                cwd, project_trusted=trust_resolution.trusted
            )
            extensions = _build_extension_activation_batch(
                cwd,
                settings_manager=settings_manager,
                resource_options=options,
                preloaded=pretrust_extensions,
            )
            return _handle_list_models(
                args.list_models or None,
                cwd=cwd,
                settings_manager=settings_manager,
                resource_options=options,
                api_key=getattr(args, "api_key", None),
                extension_batch=extensions,
            )
        if args.command == "codemode":
            from pipy_harness.native.codemode.cli import run as run_codemode

            return run_codemode(
                args.codemode_command,
                source=getattr(args, "from_file", None),
                force=getattr(args, "force", False),
            )
        if args.command == "config":
            return _cmd_config(args)
        if args.command == "update":
            return _cmd_update(args)
        if args.command in {"install", "remove", "uninstall", "list"}:
            return _cmd_package(args)
        if args.command == "auth":
            if args.auth_provider == "openai-codex" and args.auth_action == "login":
                OpenAICodexAuthManager().login_interactive(
                    input_stream=sys.stdin,
                    output_stream=sys.stderr,
                    open_browser=not args.no_browser,
                )
                print(
                    "pipy: openai-codex OAuth login stored.",
                    file=sys.stderr,
                )
                return 0
        if args.command == "run":
            cwd = args.cwd.expanduser().resolve()
            run_settings_manager = (
                _build_runtime_settings(
                    cwd,
                    scoped_models=_parse_models_flag(
                        getattr(args, "scoped_models", None)
                    ),
                )
                if args.agent == "pipy-native"
                else None
            )
            run_resource_options = (
                _resource_options_from_args(args)
                if args.agent == "pipy-native"
                else None
            )
            run_catalog_state = (
                _build_catalog_state(
                    runtime_api_key=getattr(args, "api_key", None),
                    cwd=cwd,
                    settings_manager=run_settings_manager,
                    resource_options=run_resource_options,
                )
                if args.agent == "pipy-native"
                else None
            )
            # Resolve the native selection once (catalog-aware) so stream
            # validation and adapter construction agree on the EFFECTIVE provider
            # (a bare --native-model can resolve to a real provider, not fake).
            run_selection = (
                _resolve_run_selection(
                    args.native_provider,
                    args.native_model,
                    api_key=getattr(args, "api_key", None),
                    catalog_state=run_catalog_state,
                )
                if args.agent == "pipy-native"
                else None
            )
            _validate_stream(
                args.agent,
                args.stream,
                native_provider=(
                    run_selection.provider_name
                    if run_selection is not None
                    else args.native_provider
                ),
            )
            command = _native_command(args.native_command, agent=args.agent)
            if args.agent == "pipy-native" and not args.goal:
                raise ValueError("pipy-native runs require --goal")
            stream_sink: StreamChunkSink | None = None
            if args.stream:
                stream_sink = _build_stream_sink()
            adapter = _adapter_for(
                args.agent,
                args.native_provider,
                args.native_model,
                stream_sink=stream_sink,
                thinking=getattr(args, "thinking", None),
                api_key=getattr(args, "api_key", None),
                settings_manager=run_settings_manager,
                selection=run_selection,
                catalog_state=run_catalog_state,
            )
            request = RunRequest(
                agent=args.agent,
                slug=args.slug,
                command=command,
                cwd=args.cwd,
                goal=args.goal,
                root=args.root,
                capture_policy=CapturePolicy(record_file_paths=args.record_files),
                native_provider=args.native_provider,
                native_model=args.native_model,
            )
            result = HarnessRunner(adapter=adapter).run(request)
            if result.error_type is not None:
                detail = f": {result.error_message}" if result.error_message else ""
                print(
                    f"pipy: run ended with {result.error_type}{detail}; session finalized at "
                    f"{result.record.jsonl_path}",
                    file=sys.stderr,
                )
            else:
                print(
                    f"pipy: session finalized at {result.record.jsonl_path}",
                    file=sys.stderr,
                )
            return result.exit_code
        if args.command == "repl":
            if args.agent != "pipy-native":
                raise ValueError("pipy repl currently requires --agent pipy-native")
            # Validate session flags (retired --resume/--branch + mutual
            # exclusion) up front and unconditionally, before any repl-mode
            # branch or native-session resolution, so the rejection never
            # depends on a downstream code path being reached.
            _validate_native_session_flags(args)
            if _select_repl_app_mode(args) in ("print", "json"):
                # DE44d: select the session once through the DE44a selector;
                # a durable selection runs on the product, else ``None``.
                from pipy_harness.headless_durable import run_headless_durable

                durable_code = run_headless_durable(
                    args,
                    app_mode=_select_repl_app_mode(args),
                    sessions_root=_native_sessions_root_override(args),
                    stdin_is_tty=_startup_stdin_is_tty,
                )
                if durable_code is not None:
                    return durable_code
            if _select_repl_app_mode(args) == "interactive":
                # DE44f: a durable selection runs the durable terminal session.
                from pipy_harness.tui_durable import run_if_durable as run_tui

                durable_code = run_tui(
                    args,
                    _native_sessions_root_override(args),
                    stdin_is_tty=_startup_stdin_is_tty,
                )
                if durable_code is not None:
                    return durable_code
            if _select_repl_app_mode(args) == "rpc":
                # DE44e: a durable selection is served before any host exists.
                from pipy_harness.rpc_durable import run_if_durable

                durable_code = run_if_durable(
                    args, _native_sessions_root_override(args)
                )
                if durable_code is not None:
                    return durable_code
            repl_adapter: CodingSessionAdapter
            # The native product session tree (Pi-style --session/--fork/-c/-r)
            # is the product session source; the old metadata-only --resume
            # RECORD / --branch LABEL repl flags were retired in favour of it.
            # `pipy-session resume-info` remains the separate archive utility.
            resume_context = None
            resume_lineage = None
            resume_branch_label = None
            resource_options = _resource_options_from_args(args)
            # Resolve the product session before project trust: an opened
            # session carries the final runtime cwd, and no project settings or
            # resources may be observed for the shell's preliminary cwd.
            native_session = _resolve_native_startup_session(args)
            cwd = args.cwd.expanduser().resolve()
            if native_session is not None:
                session_cwd = getattr(native_session.get_header(), "cwd", "")
                if session_cwd:
                    cwd = Path(session_cwd).expanduser().resolve()
            args.cwd = cwd
            # Input-runtime validation is workspace-dependent, so it must use
            # the session's final cwd. Session-resolution errors intentionally
            # take precedence when both inputs are invalid.
            validate_native_repl_input_runtime(
                input_stream=sys.stdin,
                error_stream=sys.stderr,
                input_runtime=args.input_runtime,
                workspace=cwd,
            )
            app_mode = _select_repl_app_mode(args)
            interactive_tty = app_mode == "interactive" and _startup_stdin_is_tty()
            trust_resolution, pretrust_extensions = (
                _resolve_runtime_project_trust_startup(
                    args,
                    cwd,
                    interactive_tty=interactive_tty,
                    app_mode=app_mode,
                    resource_options=resource_options,
                )
            )
            project_trusted = trust_resolution.trusted
            # Layered settings: a settings.json defaultProvider/defaultModel/theme
            # is the source of truth over the legacy local-state store (CLI flags
            # still win). The store remains the fallback for selection.
            settings_manager = _build_runtime_settings(
                cwd,
                scoped_models=_parse_models_flag(getattr(args, "scoped_models", None)),
                project_trusted=project_trusted,
            )
            startup_tool_registry = production_tool_registry()
            extension_batch = _build_extension_activation_batch(
                cwd,
                settings_manager=settings_manager,
                resource_options=resource_options,
                preloaded=pretrust_extensions,
                reserved_tool_names=tuple(startup_tool_registry),
                report=True,
            )
            file_settings = settings_manager.merged_file_settings()
            _apply_settings_theme_env(file_settings)
            eff_native_provider = args.native_provider or _settings_str(
                file_settings, "defaultProvider"
            )
            eff_native_model = args.native_model or _settings_str(
                file_settings, "defaultModel"
            )
            startup_catalog_state = _build_catalog_state(
                runtime_api_key=args.api_key,
                cwd=cwd,
                settings_manager=settings_manager,
                resource_options=resource_options,
                extension_batch=extension_batch,
            )
            # The product REPL is always the bounded model-driven tool loop.
            if args.tool_budget < 1 or args.tool_budget > MAX_AGENT_TOOL_BUDGET:
                raise ValueError(
                    "--tool-budget must be in "
                    f"[1, {MAX_AGENT_TOOL_BUDGET}]; got {args.tool_budget}"
                )
            repl_adapter = _tool_repl_adapter_for(
                eff_native_provider,
                eff_native_model,
                cwd=cwd,
                tool_budget=args.tool_budget,
                input_runtime=args.input_runtime,
                resume_context=resume_context,
                resume_branch_label=resume_branch_label,
                native_session=native_session,
                thinking=args.thinking,
                # Only the CLI flags pin a model over the session's own; a
                # settings default is a fallback (Pi options.model).
                cli_model_explicit=(
                    args.native_provider is not None or args.native_model is not None
                ),
                api_key=args.api_key,
                settings_manager=settings_manager,
                system_prompt_source=args.system_prompt,
                append_system_prompt_sources=args.append_system_prompt,
                no_context_files=args.no_context_files,
                resource_options=resource_options,
                catalog_state=startup_catalog_state,
                tool_filter_options=_tool_filter_options_from_args(args),
                verbose_startup=bool(getattr(args, "verbose_startup", False)),
                auto_trust_on_reload_cwd=(
                    cwd if trust_resolution.source == "no_resources" else None
                ),
                initial_extension_batch=extension_batch,
                tool_registry=startup_tool_registry,
            )
            # Headless automation surfaces (Pi --mode json/rpc, --print). These
            # drive the same tool-loop adapter for a one-shot run (json/print) or
            # the long-lived JSONL protocol (rpc). The interactive REPL — which
            # includes piped (non-TTY) stdin as REPL input — is the default.
            if app_mode != "interactive":
                return _run_repl_automation(
                    app_mode,
                    args,
                    repl_adapter=repl_adapter,
                    native_session=native_session,
                )
            if args.prompt is not None:
                # Pi-shape: a bare positional prompt seeds the interactive
                # session's first user message (one-shot/RPC are handled above).
                repl_adapter.initial_messages = (str(args.prompt),)
            request = RunRequest(
                agent=args.agent,
                slug="native-repl" if args.slug is None else args.slug,
                command=[],
                cwd=cwd,
                goal=args.goal or "Native REPL",
                root=args.root,
                capture_policy=CapturePolicy(),
                native_provider=args.native_provider,
                native_model=args.native_model,
                resume=resume_lineage,
            )
            repl_recorder = (
                NullSessionRecorder() if args.no_session else FileSessionRecorder()
            )
            result = HarnessRunner(adapter=repl_adapter, recorder=repl_recorder).run(
                request
            )
            if result.error_type is not None:
                detail = f": {result.error_message}" if result.error_message else ""
                print(
                    f"pipy: repl ended with {result.error_type}{detail}; session finalized at "
                    f"{result.record.jsonl_path}",
                    file=sys.stderr,
                )
            else:
                print(
                    f"pipy: session finalized at {result.record.jsonl_path}",
                    file=sys.stderr,
                )
            return result.exit_code
    except StartupSessionAborted:
        # Declined the cross-project fork prompt (Pi prints "Aborted." / exit 0).
        print("pipy: aborted.", file=sys.stderr)
        return 0
    except ExtensionLoadError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        print(_EXTENSION_LOAD_FAILURE_HINT, file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 2
    except ReplInputUnavailableError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 2
    except OpenAICodexProviderError as exc:
        print(
            f"pipy: openai-codex auth failed with {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    except OSError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 1

    parser.error("unknown command")
    return 2


def _cmd_product_export(values: list[str]) -> int:
    if len(values) not in (1, 2):
        print(
            "pipy: --export expects <session.jsonl> and optional <output.html>",
            file=sys.stderr,
        )
        return 2
    source = Path(values[0])
    output = Path(values[1]) if len(values) == 2 else None
    try:
        exported = export_from_file(source, output)
    except NativeExportError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 1
    print(f"Exported to: {exported}")
    return 0


def _cmd_update(args: Any) -> int:
    target = getattr(args, "target", None)
    extension_source = getattr(args, "extension_source", None)
    extensions_only = bool(getattr(args, "extensions", False))
    self_target = target in {"self", "pipy"}
    package_target = extension_source or (None if self_target else target)

    selected = sum(
        1
        for value in (
            self_target,
            extensions_only,
            extension_source is not None,
            bool(target and not self_target),
        )
        if value
    )
    if selected > 1:
        print(
            "pipy: update accepts only one of self/pipy, --extensions, "
            "--extension <source>, or a package source",
            file=sys.stderr,
        )
        return 2

    if extensions_only or package_target is not None:
        return _cmd_package_update(args, target=package_target)

    if target is None:
        package_code = _cmd_package_update(args, target=None)
        if package_code != 0:
            return package_code
        return _cmd_self_update(args)

    return _cmd_self_update(args)


def _cmd_self_update(args: Any) -> int:
    current = pipy_version()
    latest = None if args.force else fetch_latest_pipy_version()
    if latest is not None and compare_versions(current, latest) >= 0:
        print(f"pipy is already up to date (v{current})")
        return 0
    plan = self_update_plan(force=args.force)
    if not plan.automatic:
        print(
            "pipy: automatic self-update is unavailable for this install "
            f"({plan.method}); {plan.reason}. Executable: {plan.executable}",
            file=sys.stderr,
        )
        return 0
    command_text = " ".join(plan.command)
    if args.dry_run:
        print(f"pipy update plan ({plan.method}): {command_text}")
        return 0
    completed = subprocess.run(plan.command, check=False)
    return int(completed.returncode)


def _cmd_package_update(args: Any, *, target: str | None) -> int:
    from pipy_harness.native import package_manager as pkg
    from pipy_harness.native.settings import (
        global_settings_path,
        project_settings_path,
        resolve_config_home,
    )

    cwd = getattr(args, "cwd", Path.cwd()).expanduser().resolve()
    listing = pkg.list_packages(
        user_path=global_settings_path(),
        project_path=project_settings_path(cwd),
    )
    sources = [(source, "project") for source in listing.project]
    sources.extend((source, "user") for source in listing.user)
    planned = pkg.select_update_sources(
        sources=sources,
        workspace_root=cwd,
        target=target,
    )
    if target is not None and not planned:
        print(f"pipy: No matching package found for {target}", file=sys.stderr)
        return 1
    if args.dry_run:
        if not planned:
            print("pipy update packages plan: no installed packages")
        else:
            for source, scope in planned:
                print(f"pipy update packages plan: {scope} {source}")
        return 0
    try:
        results = pkg.update_configured_packages(
            sources=sources,
            workspace_root=cwd,
            config_home=resolve_config_home(),
            target=target,
        )
    except pkg.PackageSourceError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 1
    failed = False
    if not results:
        print("No packages installed.")
        return 0
    for result in results:
        if result.status == "failed":
            failed = True
            print(
                f"pipy: package update failed ({result.scope} {result.source}): "
                f"{result.detail}",
                file=sys.stderr,
            )
        elif result.status == "updated":
            print(f"Updated {result.source}")
        else:
            print(f"Skipped {result.source} ({result.detail})")
    return 1 if failed else 0


def _validate_stream(
    agent: str,
    stream: bool,
    *,
    native_provider: str | None,
) -> None:
    if not stream:
        return
    if agent != "pipy-native":
        raise ValueError("--stream requires --agent pipy-native")
    selected = native_provider or "fake"
    if selected not in STREAMING_NATIVE_PROVIDERS:
        raise ValueError(
            "--stream requires a streaming-capable native provider "
            f"(one of: {', '.join(sorted(STREAMING_NATIVE_PROVIDERS))}); "
            f"got {selected}"
        )


def _build_stream_sink() -> StreamChunkSink:
    def _sink(chunk: str) -> None:
        sys.stdout.write(chunk)
        sys.stdout.flush()

    return _sink


def _native_command(command: list[str], *, agent: str) -> list[str]:
    if command and command[0] == "--":
        command = command[1:]
    if agent == "pipy-native":
        if command:
            raise ValueError("pipy-native runs do not accept a command after --")
        return []
    if not command:
        raise ValueError("run requires a command after --")
    return command


def _adapter_for(
    agent: str,
    native_provider: str | None,
    native_model: str | None,
    *,
    stream_sink: StreamChunkSink | None = None,
    thinking: str | None = None,
    api_key: str | None = None,
    settings_manager: SettingsManager | None = None,
    selection: "NativeModelSelection | None" = None,
    catalog_state: ProviderCatalogState | None = None,
) -> SubprocessAdapter | PipyNativeAdapter:
    if agent == "pipy-native":
        if selection is None:
            selection = _resolve_run_selection(
                native_provider,
                native_model,
                api_key=api_key,
                catalog_state=catalog_state,
            )
        return PipyNativeAdapter(
            provider=_run_provider_for_selection(
                selection,
                thinking=thinking,
                api_key=api_key,
                settings_manager=settings_manager,
                catalog_state=catalog_state,
            ),
            instruction_loader=default_workspace_instruction_loader,
            stream_sink=stream_sink,
        )
    if native_provider is not None or native_model is not None:
        raise ValueError(
            "--native-provider and --native-model require --agent pipy-native"
        )
    if stream_sink is not None:
        raise ValueError("--stream requires --agent pipy-native")
    return SubprocessAdapter()


def _resolve_run_selection(
    native_provider: str | None,
    native_model: str | None,
    *,
    api_key: str | None = None,
    catalog_state: ProviderCatalogState | None = None,
) -> NativeModelSelection:
    """Resolve the one-shot ``pipy run`` selection (catalog-aware).

    Both-None keeps the deterministic ``fake`` bootstrap; ``--native-provider
    fake`` passes through; otherwise the selection is catalog-resolved (a custom
    ``models.json`` provider resolves its default, a bare ``--native-model``
    resolves its provider). The run-only "a built-in real provider needs an
    explicit model" rule is enforced against the RESOLVED canonical provider, so
    case variants and inferred providers are validated too.
    """

    if native_provider is None and native_model is None:
        return NativeModelSelection("fake", "fake-native-bootstrap")
    if native_provider == "fake":
        return NativeModelSelection("fake", native_model or "fake-native-bootstrap")
    if catalog_state is None:
        catalog_state = _build_catalog_state(runtime_api_key=api_key)
    selection = default_selection_for(
        native_provider=native_provider,
        native_model=native_model,
        rows=catalog_state.get_all(),
    )
    if native_model is None:
        spec = native_provider_spec(selection.provider_name)
        if spec is not None and spec.requires_model_for_run:
            raise ValueError(
                "--native-model is required for --native-provider "
                f"{selection.provider_name}"
            )
    return selection


def _run_provider_for_selection(
    selection: NativeModelSelection,
    *,
    thinking: str | None = None,
    api_key: str | None = None,
    settings_manager: SettingsManager | None = None,
    catalog_state: ProviderCatalogState | None = None,
) -> ProviderPort:
    """Construct the one-shot ``pipy run`` provider via catalog construction.

    Mirrors the REPL's catalog-first construction
    (:class:`NativeReplProviderState`): catalog-wired families are built from the
    selected ``NativeModelSpec`` plus resolved auth/headers/thinking, so a custom
    ``models.json`` provider, ``--api-key``, base URLs, headers and ``--thinking``
    all reach the one-shot turn the same way they reach a REPL turn. Every
    family, including ``fake`` and ``openai-codex``, is built by the total
    construction boundary from the settings-derived ``ConstructionOptions``
    (codex keeps its settings-derived ``RetryPolicy``).
    """

    if catalog_state is None:
        catalog_state = _build_catalog_state(runtime_api_key=api_key)
    provider_state = NativeReplProviderState(
        selection=selection,
        construction_options=_construction_options_for(settings_manager),
        auth_manager_factory=OpenAICodexAuthManager,
        model_runtime=ModelRuntime(catalog=catalog_state),
        thinking_level=_startup_thinking_level(thinking, settings_manager),
        persist_defaults=False,
    )
    provider_state.thinking_level = provider_state.clamp_thinking_level(
        selection, provider_state.thinking_level
    )
    return provider_state.current_provider()


_CONFIG_RESOURCE_KEYS = {
    "skill": "skills",
    "prompt": "prompts",
    "theme": "themes",
    "extension": "extensions",
}


def _build_management_settings(args: Any, cwd: Path) -> SettingsManager:
    """Resolve project trust for one package/config management command."""

    resolution, _batch = _resolve_runtime_project_trust_startup(
        args,
        cwd,
        interactive_tty=_startup_stdin_is_tty(),
        enable_extension_decision=False,
    )
    return _build_runtime_settings(cwd, project_trusted=resolution.trusted)


def _cmd_package(args: Any) -> int:
    """`pipy install/remove/uninstall/list`: manage extension packages.

    Sources are recorded in the `packages` array of the user settings
    (`<config>/settings.json`) or, with `-l/--local`, the project settings
    (`<cwd>/.pipy/settings.json`). Local-path and git sources are supported;
    npm / PyPI sources are rejected until a broader supply-chain policy exists.
    """

    from pipy_harness.native import package_manager as pkg
    from pipy_harness.native.settings import (
        global_settings_path,
        project_settings_path,
        resolve_config_home,
    )

    cwd = args.cwd.expanduser().resolve()
    manager = _build_management_settings(args, cwd)
    if bool(getattr(args, "local", False)) and not manager.project_trusted:
        print(
            "pipy: project is not trusted; use --approve to modify local "
            "package config.",
            file=sys.stderr,
        )
        return 1
    if args.command == "list":
        listing = pkg.list_packages(
            user_path=global_settings_path(),
            project_path=(
                project_settings_path(cwd) if manager.project_trusted else None
            ),
        )
        print(pkg.format_package_listing(listing))
        return 0

    source = args.source
    settings_path = project_settings_path(cwd) if args.local else global_settings_path()
    try:
        if args.command == "install":
            print(
                pkg.install_package_source(
                    source,
                    settings_path,
                    workspace_root=cwd,
                    config_home=resolve_config_home(),
                    local=bool(args.local),
                )
            )
            return 0
        # remove / uninstall
        message = pkg.remove_package_source(
            source,
            settings_path,
            workspace_root=cwd,
            config_home=resolve_config_home(),
            local=bool(args.local),
        )
    except pkg.PackageSourceError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 2
    except (pkg.PackageSettingsError, pkg.PackageCommandError) as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 1
    if message is None:
        print(f"pipy: package source not configured: {source}", file=sys.stderr)
        return 1
    print(message)
    return 0


def _cmd_mcp(args: list[str]) -> int:
    """`pipy mcp`: add, remove and check MCP servers without a session.

    Uses the current directory and the user's config home. No settings are
    read and no extension is loaded, so `--no-mcp` and `-builtin:mcp` do not
    apply (Pi `pi mcp`).
    """

    from pipy_harness.native.mcp.shell_cli import McpCommandOptions, run_mcp_command
    from pipy_harness.native.settings import resolve_config_home
    from pipy_harness.native.version_check import pipy_version

    try:
        return run_mcp_command(
            args,
            McpCommandOptions(
                cwd=Path.cwd(),
                config_home=resolve_config_home(),
                client_version=pipy_version(),
            ),
        )
    except OSError as exc:
        print(f"pipy: {exc}", file=sys.stderr)
        return 1


def _cmd_config(args: Any) -> int:
    """`pipy config`: view or toggle resource enablement via settings patterns.

    `list` reports the discovered skills/prompts and their enabled state under
    the resolved settings; `enable`/`disable` write a `+pattern`/`-pattern` entry
    into the relevant settings array at the chosen scope (Pi's `pi config`
    model — discovered paths are never removed). Runs no provider turn.
    """

    from pipy_harness.native.resource_enablement import (
        BUILTIN_EXTENSION_PREFIX,
        BUILTIN_EXTENSIONS,
        builtin_extension_name,
        disable_entry,
        enable_entry,
        inherit_builtin_extension_entry,
        is_resource_enabled,
        set_builtin_extension_entry,
    )
    from pipy_harness.native.resources import WorkspaceResources
    from pipy_harness.native.settings import SCOPE_GLOBAL, SCOPE_PROJECT

    cwd = args.cwd.expanduser().resolve()
    action = getattr(args, "action", "list") or "list"
    if action == "inherit" and args.scope == "global":
        print(
            "pipy: `pipy config inherit` removes a project's entries; it has "
            "no global form.",
            file=sys.stderr,
        )
        return 2
    scope_name = args.scope or ("project" if action == "inherit" else "global")
    manager = _build_management_settings(args, cwd)
    if (
        action in ("enable", "disable", "inherit")
        and scope_name == "project"
        and not manager.project_trusted
    ):
        print(
            "pipy: project is not trusted; use --approve to modify local "
            "resource config.",
            file=sys.stderr,
        )
        return 1

    if action == "list":
        skills_patterns = manager.get_skills_patterns()
        prompts_patterns = manager.get_prompts_patterns()
        enable_skill_commands = manager.get_enable_skill_commands()
        themes_patterns = manager.get_themes_patterns()
        extensions_patterns = manager.get_extensions_patterns()
        # Include installed local-path package resources in the listing so
        # `pipy config` reflects what a session would discover, for all four
        # resource kinds. Resources are discovered UNFILTERED here; the
        # enabled/disabled state is computed per kind below, so a disabled
        # package resource (skill/prompt/theme/extension) still appears with
        # enabled=false rather than vanishing. No global theme registry is
        # installed (listing has no lasting effect on session state).
        from pipy_harness.native.extensions.packages import discover_extensions
        from pipy_harness.native.package_runtime import compose_package_runtime
        from pipy_harness.native.theme_files import build_theme_registry
        from pipy_harness.native.themes import builtin_palettes

        package_roots = compose_package_runtime(
            manager, cwd, install_theme_registry=False
        )
        resources = WorkspaceResources.discover(
            cwd,
            package_roots=package_roots,
            include_workspace_defaults=manager.project_trusted,
        )
        descriptors = discover_extensions(
            cwd,
            package_roots=package_roots.extensions,
            include_workspace_defaults=manager.project_trusted,
        )
        theme_names = build_theme_registry(package_roots.themes).names()
        builtin_theme_names = set(builtin_palettes())
        skills = [
            {
                "name": s.name,
                "enabled": enable_skill_commands
                and is_resource_enabled(s.name, skills_patterns),
            }
            for s in resources.skills
        ]
        prompts = [
            {"name": t.name, "enabled": is_resource_enabled(t.name, prompts_patterns)}
            for t in resources.templates
        ]
        # Built-in themes are always selectable at runtime (filters apply only
        # to package themes), so report them as enabled regardless of filters.
        theme_items = [
            {
                "name": name,
                "enabled": name in builtin_theme_names
                or is_resource_enabled(name, themes_patterns),
            }
            for name in theme_names
        ]
        # A descriptor's `disabled` status (unsafe/duplicate/etc.) and the
        # `+/-pattern` filter both gate whether an extension is active.
        extension_items = [
            {
                "name": d.name,
                "enabled": d.status == "loadable"
                and is_resource_enabled(d.name, extensions_patterns),
            }
            for d in descriptors
        ]
        # Parts of pipy that `-builtin:<name>` in `extensions` turns off.
        builtin_items = [
            {
                "name": BUILTIN_EXTENSION_PREFIX + builtin,
                "enabled": manager.builtin_extension_enabled(builtin),
            }
            for builtin in BUILTIN_EXTENSIONS
        ]
        report = {
            "enableSkillCommands": enable_skill_commands,
            "builtin": builtin_items,
            "skills": skills,
            "prompts": prompts,
            "themes": theme_items,
            "extensions": extension_items,
            "skillsPatterns": skills_patterns,
            "promptsPatterns": prompts_patterns,
            "themesPatterns": themes_patterns,
            "extensionsPatterns": extensions_patterns,
        }
        if getattr(args, "config_json", False):
            print(json.dumps(report, sort_keys=True))
        else:
            print("pipy config — resource enablement:")
            print(f"  enableSkillCommands: {enable_skill_commands}")
            for label, items in (
                ("skills", skills),
                ("prompts", prompts),
                ("themes", theme_items),
                ("extensions", extension_items),
                ("built-in", builtin_items),
            ):
                print(f"  {label}:")
                if not items:
                    print("    (none discovered)")
                for item in items:
                    state = "enabled" if item["enabled"] else "disabled"
                    print(f"    {item['name']} [{state}]")
        return 0

    resource_type = getattr(args, "resource_type", None)
    name = getattr(args, "name", None)
    if resource_type is None or not name:
        print(
            f"pipy: `pipy config {action}` requires a resource type and name, "
            "e.g. `pipy config disable skill review`.",
            file=sys.stderr,
        )
        return 2
    if action == "inherit" and resource_type != "builtin":
        print(
            "pipy: `pipy config inherit` applies to built-in extensions, "
            "e.g. `pipy config inherit builtin mcp`.",
            file=sys.stderr,
        )
        return 2
    scope = SCOPE_PROJECT if scope_name == "project" else SCOPE_GLOBAL
    if resource_type == "builtin":
        # Stored as `-builtin:<name>` in the scope's own `extensions` array;
        # a project entry decides over the user-level one.
        builtin = builtin_extension_name(name) or name
        if builtin not in BUILTIN_EXTENSIONS:
            print(
                f"pipy: unknown built-in {name!r}; known: "
                f"{', '.join(BUILTIN_EXTENSIONS)}.",
                file=sys.stderr,
            )
            return 2
        scope_value = manager.raw_scope(scope).get("extensions")
        scope_patterns = [
            entry
            for entry in (scope_value if isinstance(scope_value, list) else [])
            if isinstance(entry, str)
        ]
        base_dir = (
            manager.global_path
            if scope == SCOPE_GLOBAL
            else manager.project_path or cwd / ".pipy" / "settings.json"
        ).parent
        if action == "inherit":
            updated = inherit_builtin_extension_entry(
                scope_patterns, builtin, base_dir=base_dir, workspace=cwd
            )
            if updated == scope_patterns:
                print(
                    "pipy: project settings (extensions) have no entry that "
                    f"names built-in {builtin!r}."
                )
                return 0
        else:
            updated = set_builtin_extension_entry(
                scope_patterns,
                builtin,
                enabled=action == "enable",
                base_dir=base_dir,
                workspace=cwd,
            )
        try:
            manager.set_resource_patterns("extensions", updated, scope=scope)
        except (RuntimeError, ValueError) as exc:
            print(f"pipy: could not update extensions: {exc}", file=sys.stderr)
            return 1
        if action == "inherit":
            print(
                f"pipy: removed the entries that name built-in {builtin!r} "
                "from project settings (extensions)."
            )
        else:
            print(
                f"pipy: {action}d built-in {builtin!r} in {scope} settings "
                "(extensions)."
            )
        return 0
    key = _CONFIG_RESOURCE_KEYS[resource_type]
    # A project array replaces the user-level one, so a user-level change starts
    # from the user's own entries. A project change starts from the entries in
    # effect: the project's first array must keep what the user turned off.
    user_value = manager.raw_scope(SCOPE_GLOBAL).get(key)
    current = (
        [
            entry
            for entry in (user_value if isinstance(user_value, list) else [])
            if isinstance(entry, str)
        ]
        if scope == SCOPE_GLOBAL
        else manager.get_extensions_patterns()
        if key == "extensions"
        else (
            manager.get_skills_patterns()
            if key == "skills"
            else manager.get_prompts_patterns()
            if key == "prompts"
            else manager.get_themes_patterns()
        )
    )
    updated = (
        enable_entry(current, name)
        if action == "enable"
        else disable_entry(current, name)
    )
    try:
        manager.set_resource_patterns(key, updated, scope=scope)
    except (RuntimeError, ValueError) as exc:
        print(f"pipy: could not update {key}: {exc}", file=sys.stderr)
        return 1
    print(f"pipy: {action}d {resource_type} {name!r} in {scope} settings ({key}).")
    return 0


_MODELS_THINKING_LEVELS = frozenset(THINKING_LEVELS)


def _parse_models_flag(value: str | None) -> list[str] | None:
    """Parse ``--models`` into scoped-model patterns.

    Each comma-separated token is a model pattern with an optional trailing
    ``:level`` thinking-level suffix. Model references can themselves contain
    colons (e.g. Bedrock ``...sonnet-...-v1:0``), so only a **trailing** suffix
    after the **last** colon is stripped, and only when it is a known thinking
    level; otherwise the token is kept verbatim (the ``:level`` initial
    preference is not yet applied — see docs/provider-catalog.md).
    """

    if not value:
        return None
    patterns: list[str] = []
    for raw in value.split(","):
        token = raw.strip()
        if not token:
            continue
        head, sep, tail = token.rpartition(":")
        if sep and head.strip() and tail.strip().lower() in _MODELS_THINKING_LEVELS:
            token = head.strip()
        patterns.append(token)
    return patterns or None


def _build_runtime_settings(
    cwd: Path,
    *,
    scoped_models: list[str] | None = None,
    project_trusted: bool = True,
) -> SettingsManager:
    """Build the layered settings manager for a ``pipy repl`` run.

    Imports the existing local-state store values (provider/model/theme/
    prompt-history) as the lowest-precedence ``base_defaults`` layer so they
    surface through settings without rewriting the runtime-state files, while a
    user ``settings.json`` still overrides them. ``--models`` patterns, when
    given, apply as a final CLI override of ``enabledModels`` so they constrain
    the scoped-model / Ctrl+P cycle for the session (CLI wins over the file).
    """

    stored = NativeDefaultsStore(default_native_defaults_path()).load()
    theme = resolve_active_theme_name(store=NativeThemeStore())
    base = local_state_base_defaults(
        provider=stored.provider_name if stored is not None else None,
        model=stored.model_id if stored is not None else None,
        theme=theme,
        prompt_history_enabled=PromptHistoryStore().enabled,
    )
    overrides = {"enabledModels": scoped_models} if scoped_models else None
    return SettingsManager.for_workspace(
        cwd,
        base_defaults=base,
        overrides=overrides,
        project_trusted=project_trusted,
    )


def _resolve_runtime_project_trust(
    args: Any,
    cwd: Path,
    *,
    interactive_tty: bool = False,
) -> bool:
    """Resolve core project trust before any project settings/resources load."""

    resolution, _batch = _resolve_runtime_project_trust_startup(
        args,
        cwd,
        interactive_tty=interactive_tty,
        enable_extension_decision=False,
    )
    return resolution.trusted


def _resolve_runtime_project_trust_startup(
    args: Any,
    cwd: Path,
    *,
    interactive_tty: bool = False,
    app_mode: str | None = None,
    resource_options: RuntimeResourceOptions | None = None,
    enable_extension_decision: bool = True,
) -> tuple[ProjectTrustResolution, ExtensionActivationBatch | None]:
    """Resolve trust and retain the pending pre-trust activation, when used."""

    from pipy_harness.native.project_trust import (
        ProjectTrustExtensionDecision,
        ProjectTrustStore,
        get_project_trust_options,
        resolve_project_trust,
    )

    # Load global settings only. Project settings cannot choose their own gate.
    bootstrap = _build_runtime_settings(cwd, project_trusted=False)
    pending_batch: ExtensionActivationBatch | None = None

    def _select(resolved_cwd: Path) -> ProjectTrustOption | None:
        from pipy_harness.native.startup_selectors import (
            run_startup_project_trust_selector,
        )

        return run_startup_project_trust_selector(
            cwd=resolved_cwd,
            options=get_project_trust_options(resolved_cwd, include_session_only=True),
        )

    def _extension_decision(
        resolved_cwd: Path,
    ) -> ProjectTrustExtensionDecision | None:
        nonlocal pending_batch
        from pipy_harness.native.extension_hooks import (
            dispatch_project_trust_hooks,
        )

        pending_batch = _build_extension_activation_batch(
            resolved_cwd,
            settings_manager=bootstrap,
            resource_options=resource_options,
            pending=True,
        )
        trust_mode = "tui" if (app_mode or "") == "interactive" else app_mode
        if trust_mode not in {"tui", "print", "json", "rpc"}:
            trust_mode = "tui" if interactive_tty else "print"
        terminal_ui = None
        ui_driver = None
        has_trust_handlers = any(
            extension.hooks.get("project_trust")
            for extension in pending_batch.activated
            if extension.status == "activated"
        )
        if interactive_tty and has_trust_handlers:
            from pipy_harness.native.tui import TerminalUi

            live_ui = TerminalUi(
                input_stream=sys.stdin,
                terminal_stream=sys.stdout,
                cwd=resolved_cwd,
            )
            terminal_ui = live_ui

            class _StartupUiDriver:
                dialog_timeouts = True

                def select(
                    self, title: str, options: Any, timeout: int | None = None
                ) -> str | None:
                    return live_ui.components.modals.run_extension_select(
                        title, options, timeout=timeout
                    )

                def input(
                    self,
                    title: str,
                    placeholder: str | None = None,
                    timeout: int | None = None,
                ) -> str | None:
                    return live_ui.components.modals.run_extension_input(
                        title, placeholder, timeout=timeout
                    )

                def confirm(
                    self, title: str, message: str, timeout: int | None = None
                ) -> bool:
                    return live_ui.components.modals.run_extension_confirm(
                        title, message, timeout=timeout
                    )

            ui_driver = _StartupUiDriver()

        def notify(_kind: str, message: str) -> None:
            bounded = str(message)
            if len(bounded) > 2000:
                bounded = bounded[:1980] + "… [truncated]"
            print(f"pipy: {bounded}", file=sys.stderr)

        try:
            dispatched = dispatch_project_trust_hooks(
                pending_batch.activated,
                cwd=str(resolved_cwd),
                mode=cast(Any, trust_mode),
                has_ui=interactive_tty,
                notify_sink=notify,
                ui_driver=cast(Any, ui_driver),
            )
        finally:
            if terminal_ui is not None:
                terminal_ui.components.screen.close()
        for error in dispatched.errors:
            print(
                f'pipy: Extension "{error.extension}" project_trust error: '
                f"{error.error}",
                file=sys.stderr,
            )
        if dispatched.trusted is None:
            return None
        return ProjectTrustExtensionDecision(
            trusted=dispatched.trusted == "yes",
            remember=dispatched.remember,
        )

    resolution = resolve_project_trust(
        cwd,
        trust_store=ProjectTrustStore(),
        trust_override=getattr(args, "trust_override", None),
        default_project_trust=bootstrap.get_default_project_trust(),
        extension_decision=(_extension_decision if enable_extension_decision else None),
        select=_select if interactive_tty else None,
        on_diagnostic=(
            (lambda message: print(f"pipy: {message}", file=sys.stderr))
            if interactive_tty
            else None
        ),
    )
    return resolution, pending_batch


def _settings_str(file_settings: dict[str, object], key: str) -> str | None:
    value = file_settings.get(key)
    return value if isinstance(value, str) else None


def _apply_settings_theme_env(file_settings: dict[str, object]) -> None:
    """Make a ``settings.json`` ``theme`` take effect via the theme env var.

    Settings is the source of truth over the persisted theme store, but an
    explicit ``PIPY_THEME`` in the environment is a final override and wins. So
    the file theme is injected into ``PIPY_THEME`` only when the env var is unset
    (the rest of the chrome already reads ``PIPY_THEME`` per render).
    """

    file_theme = _settings_str(file_settings, "theme")
    if file_theme and not os.environ.get(THEME_ENV_VAR):
        os.environ[THEME_ENV_VAR] = file_theme


def _fallback_default_selection(
    provider_state: NativeReplProviderState,
) -> NativeModelSelection:
    """Pick a real provider when the saved/initial selection is unavailable.

    Mirrors Pi's behavior of surfacing a real provider/model in the footer
    when one is configured, rather than showing the deterministic fake
    bootstrap. Falls back to the tool-capable fake only when no real provider
    is reachable, since the product REPL always builds the tool-loop session.
    """

    from pipy_harness.native.repl_state import (
        AUTO_DEFAULT_PROVIDER_PRIORITY,
        REPL_FAKE_FALLBACK_SELECTION,
    )

    for provider_name in AUTO_DEFAULT_PROVIDER_PRIORITY:
        if provider_state.provider_available(provider_name):
            return NativeModelSelection(
                provider_name=provider_name,
                model_id=DEFAULT_NATIVE_MODELS[provider_name],
            )
    return REPL_FAKE_FALLBACK_SELECTION


def _run_startup_resume_picker(args: Any) -> Path | None:
    """Open the interactive native-session picker for ``-r`` on a real TTY.

    Returns the chosen native session file to open, or ``None`` to fall back to
    continuing the most recent session when no interactive picker runs (non-TTY
    or no sessions to pick). When the picker *does* run and the user cancels it
    (Esc/Ctrl-C/Ctrl-D), this raises :class:`StartupSessionAborted` so the run
    exits cleanly like Pi's "No session selected" rather than silently
    continuing a different session. Shares the in-session ``/resume`` picker.
    """

    if not _startup_stdin_is_tty():
        return None
    cwd = args.cwd.expanduser().resolve()
    sessions_root = _native_sessions_root_override(args)
    from pipy_harness.native.session_tree import (
        default_native_session_dir,
        native_sessions_root,
    )
    from pipy_harness.native.session_tree_commands import (
        displayed_session_rows,
        list_all_native_sessions,
        list_workspace_sessions,
    )
    from pipy_harness.native.startup_selectors import run_startup_session_picker

    project_dir = default_native_session_dir(cwd, sessions_root=sessions_root)
    root = native_sessions_root(session_dir=sessions_root)
    project_sessions = list_workspace_sessions(project_dir, cwd)
    all_sessions = list_all_native_sessions(root)
    if not project_sessions and not all_sessions:
        return None
    picked = run_startup_session_picker(
        project_sessions=project_sessions,
        all_sessions=all_sessions,
        current_cwd=str(cwd),
    )
    if picked is None:
        # The interactive picker ran and the user cancelled it; abort cleanly
        # (exit 0) instead of falling through to continue-most-recent.
        raise StartupSessionAborted("")
    args.picked_native_session_id = displayed_session_rows(
        project_sessions, all_sessions
    )(picked).session_id
    return picked


def _startup_stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin) and sys.stdin.isatty() and sys.stdout.isatty()
    except (ValueError, OSError):
        return False


def _tool_repl_adapter_for(
    native_provider: str | None,
    native_model: str | None,
    *,
    cwd: Path,
    tool_budget: int,
    input_runtime: str = "auto",
    resume_context: Any = None,
    resume_branch_label: str | None = None,
    native_session: Any = None,
    thinking: str | None = None,
    cli_model_explicit: bool = False,
    api_key: str | None = None,
    settings_manager: SettingsManager | None = None,
    system_prompt_source: str | None = None,
    append_system_prompt_sources: list[str] | None = None,
    no_context_files: bool = False,
    resource_options: RuntimeResourceOptions | None = None,
    catalog_state: ProviderCatalogState | None = None,
    tool_filter_options: ToolFilterOptions | None = None,
    verbose_startup: bool = False,
    auto_trust_on_reload_cwd: Path | None = None,
    initial_extension_batch: ExtensionActivationBatch | None = None,
    tool_registry: dict[str, ToolPort] | None = None,
) -> CodingSessionAdapter:
    defaults_store = NativeDefaultsStore(default_native_defaults_path())
    if catalog_state is None:
        catalog_state = _build_catalog_state(
            runtime_api_key=api_key,
            cwd=cwd,
            settings_manager=settings_manager,
            resource_options=resource_options,
            extension_batch=initial_extension_batch,
        )
    from pipy_harness.native.repl_state import normalize_repl_fake_selection

    selection = default_selection_for(
        native_provider=native_provider,
        native_model=native_model,
        defaults_store=defaults_store
        if native_provider is None and native_model is None
        else None,
        rows=catalog_state.get_all(),
    )
    # The product REPL always builds the tool-loop session, so any ``fake``
    # selection (explicit ``--native-provider fake``, a stored fake default, or
    # the no-provider fallback) must use the tool-capable ``fake-tools`` model.
    selection = normalize_repl_fake_selection(selection)
    using_stored_default = native_provider is None and native_model is None
    cli_thinking = _validated_thinking_level(thinking)
    provider_state = NativeReplProviderState(
        selection=selection,
        construction_options=_construction_options_for(settings_manager),
        defaults_store=defaults_store,
        auth_manager_factory=OpenAICodexAuthManager,
        device_id_provider=(
            settings_manager.get_or_create_device_id
            if settings_manager is not None
            else None
        ),
        model_runtime=ModelRuntime(catalog=catalog_state),
        thinking_level=_startup_thinking_level(cli_thinking, settings_manager),
        cli_selection=selection if cli_model_explicit else None,
        cli_thinking_level=cli_thinking,
    )
    if using_stored_default and not provider_state.provider_available(
        selection.provider_name
    ):
        provider_state.selection = normalize_repl_fake_selection(
            _fallback_default_selection(provider_state)
        )
    if native_session is not None:
        _restore_startup_session_settings(
            provider_state, native_session, settings_manager
        )
    # Pi clamps the startup level to the startup model (sdk.ts:258-263).
    provider_state.thinking_level = provider_state.clamp_thinking_level(
        provider_state.selection, provider_state.thinking_level
    )
    # Pi main.ts: `--api-key` is the runtime key of the startup model's
    # provider, so a credential sent for another provider is never the key.
    catalog_state.runtime_api_key_provider = provider_state.selection.provider_name
    return CodingSessionAdapter(
        provider_state=provider_state,
        tool_budget=tool_budget,
        instruction_loader=(
            empty_workspace_instruction_loader
            if no_context_files
            else default_workspace_instruction_loader
        ),
        input_runtime=input_runtime,
        resume_context=resume_context,
        resume_branch_label=resume_branch_label,
        native_session=native_session,
        settings_manager=settings_manager,
        system_prompt_source=system_prompt_source,
        append_system_prompt_sources=append_system_prompt_sources,
        resource_options=resource_options,
        tool_filter_options=tool_filter_options,
        verbose_startup=verbose_startup,
        auto_trust_on_reload_cwd=auto_trust_on_reload_cwd,
        initial_extension_batch=initial_extension_batch,
        tool_registry=tool_registry,
    )


def _validate_native_session_flags(args: Any) -> None:
    """Enforce Pi's startup-flag mutual exclusion before resolving a session.

    Matches ``validateForkFlags``/``validateSessionIdFlags`` in Pi's
    ``main.ts``: ``--fork`` and ``--session-id`` each conflict with
    ``--session``, ``--continue``, ``--resume-session``, and ``--no-session``.
    ``--fork`` may be combined with ``--session-id`` (the id names the new
    forked session).
    """

    if (
        getattr(args, "retired_resume", None) is not None
        or getattr(args, "retired_branch", None) is not None
    ):
        raise ValueError(
            "--resume/--branch were retired; the native session tree is the "
            "product session source. Use -c/--continue, -r/--resume-session, "
            "--session, --session-id, or --fork (or /resume in-session). The "
            "metadata-only archive reader remains as 'pipy-session resume-info'."
        )

    # ``is not None`` (not truthiness) so an explicit empty ``--session ""`` /
    # ``--fork ""`` still counts as present for conflict + required-target
    # handling instead of being silently ignored.
    conflict_specs = (
        ("--session", getattr(args, "session_target", None) is not None),
        ("--continue", bool(getattr(args, "continue_recent", False))),
        ("--resume-session", bool(getattr(args, "resume_picker", False))),
        ("--no-session", bool(getattr(args, "no_session", False))),
    )
    if getattr(args, "fork_target", None) is not None:
        clashes = [name for name, present in conflict_specs if present]
        if clashes:
            raise ValueError("--fork cannot be combined with " + ", ".join(clashes))
    # Use ``is not None`` so an explicit empty ``--session-id ""`` is not
    # silently treated as absent (it bypasses validation/mutual exclusion);
    # an empty value is rejected downstream by ``validate_session_id``.
    if getattr(args, "session_id", None) is not None:
        clashes = [name for name, present in conflict_specs if present]
        if clashes:
            raise ValueError(
                "--session-id cannot be combined with " + ", ".join(clashes)
            )


def _native_sessions_root_override(args: Any) -> Path | None:
    """Resolve the Pi ``--session-dir`` native-store root override.

    Only the ``--session-dir`` flag (or Pi's own ``$PI_SESSION_DIR``) overrides
    the native session store root. ``$PIPY_SESSION_DIR`` is deliberately *not*
    honored here: it points at the separate ``pipy-session`` metadata archive,
    and reusing it would write native product transcripts into the archive's
    directory tree. The native store root otherwise comes from
    ``$PIPY_NATIVE_SESSIONS_ROOT`` via ``default_state_root()``.
    """

    flag = getattr(args, "session_dir", None)
    if flag:
        return Path(flag).expanduser()
    env_dir = os.environ.get("PI_SESSION_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    return None


def _confirm_cross_project_fork(other_cwd: str) -> bool:
    """Prompt to fork a session found in a different project (Pi behavior)."""

    from pipy_harness.native.session_tree_commands import sanitize_label_text

    # other_cwd is the header cwd of another project's session file; sanitize it
    # before printing so it cannot inject terminal escape sequences.
    print(
        f"pipy: session found in different project: {sanitize_label_text(other_cwd)}",
        file=sys.stderr,
    )
    print(
        "Fork this session into current directory? [y/N] ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    try:
        answer = sys.stdin.readline()
    except (OSError, ValueError):
        return False
    return answer.strip().lower() in ("y", "yes")


def _resolve_native_startup_session(args: Any) -> Any:
    """Build the native product session tree for a ``pipy repl`` run.

    Maps the Pi-style startup flags to a native session. Mutually exclusive
    flag combinations are rejected first (matching Pi). A ``--session`` partial
    id that resolves only in a *different* project prompts to fork it into the
    current workspace (Pi cross-project behavior). ``--name``/``-n`` is applied
    after the session is resolved, and ``--session-dir`` overrides the native
    session store root.
    """

    from pipy_harness.native.session_tree_commands import resolve_startup_session

    _validate_native_session_flags(args)

    cwd = args.cwd.expanduser().resolve()
    sessions_root = _native_sessions_root_override(args)
    name = getattr(args, "session_name", None)
    session_id = getattr(args, "session_id", None)

    if getattr(args, "no_session", False):
        mode, target = "none", None
    elif getattr(args, "session_target", None) is not None:
        mode, target = "session", args.session_target
    elif getattr(args, "fork_target", None) is not None:
        mode, target = "fork", args.fork_target
    elif session_id is not None:
        # An explicit (even empty) --session-id selects session-id mode; an
        # empty value is then rejected by the resolver / validate_session_id.
        mode, target = "session-id", session_id
    elif getattr(args, "continue_recent", False):
        mode, target = "continue", None
    elif getattr(args, "resume_picker", False):
        mode, target = _resolve_startup_resume_mode(args)
    else:
        mode, target = "new", None

    def confirm(ref: Any) -> bool:
        return _confirm_cross_project_fork(getattr(ref, "cwd", "") or "")

    tree = resolve_startup_session(
        cwd,
        mode=mode,
        target=target,
        name=name,
        session_id=session_id if mode in ("fork", "session") else None,
        expected_id=getattr(args, "picked_native_session_id", None),
        sessions_root=sessions_root,
        confirm_fork=confirm,
    )
    if tree is not None:
        tree.close_writer_with_session = True
    return tree


def _resolve_startup_resume_mode(args: Any) -> tuple[str, str | None]:
    """Resolve the ``-r``/``--resume-session`` startup mode.

    On a real TTY this opens the interactive native-session picker; otherwise
    (captured/non-TTY) it deterministically continues the most recent native
    session, matching the documented fallback.
    """

    picked = _run_startup_resume_picker(args)
    if picked is not None:
        return "session", str(picked)
    return "continue", None


def _select_repl_app_mode(args: Any) -> str:
    """Select the effective ``pipy repl`` app mode.

    One-shot/RPC modes are selected explicitly: ``--mode rpc`` -> rpc,
    ``--mode json`` -> json full-event stream, ``--print``/``-p`` -> one-shot
    final text; otherwise the interactive REPL. This is a deliberate pipy
    boundary over Pi's ``resolveAppMode`` (encoded/tested as ``resolve_app_mode``
    in ``automation/run_modes.py``): pipy's REPL consumes piped (non-TTY) stdin
    as live prompts, so a bare non-TTY stdin stays interactive rather than
    becoming a one-shot, and a positional prompt alone is not enough to switch
    modes (the caller must pass ``--print`` or ``--mode json|rpc``).
    """

    if args.mode == "rpc":
        return "rpc"
    if args.mode == "json":
        return "json"
    if args.print_mode:
        return "print"
    return "interactive"


def _run_repl_automation(
    app_mode: str,
    args: Any,
    *,
    repl_adapter: Any,
    native_session: Any,
) -> int:
    """Drive a headless automation run for the resolved ``app_mode``."""

    from pipy_harness.native.automation.run_modes import (
        run_json_mode,
        run_print_mode,
    )
    from pipy_harness.native.session_tree import NativeSessionTree

    if not isinstance(repl_adapter, CodingSessionAdapter):
        raise ValueError(
            "--mode json/rpc and --print require a tool-capable native provider "
            "(the automation event stream is produced by the tool loop)"
        )
    cwd = args.cwd.expanduser().resolve()

    if app_mode == "rpc":
        from pipy_harness.native.automation.rpc import run_rpc_mode

        if args.prompt is not None:
            # RPC reads prompt commands on stdin; a positional prompt would be
            # silently ignored, so reject it rather than lose user input.
            raise ValueError(
                "--mode rpc does not accept a positional prompt; send a "
                '{"type":"prompt","message":"..."} command on stdin'
            )
        if native_session is None:
            native_session = NativeSessionTree.create(cwd, persist=False)
        return run_rpc_mode(
            adapter=repl_adapter,
            cwd=cwd,
            native_session=native_session,
            stdin=sys.stdin,
            stdout_buffer=sys.stdout.buffer,
            error_stream=sys.stderr,
        )

    if app_mode == "json":
        prompt = args.prompt
        if prompt is None and not sys.stdin.isatty():
            # Read stdin as the prompt without stripping its content (a multiline
            # prompt is preserved verbatim as a single turn); only reject when it
            # is blank.
            prompt = sys.stdin.read()
        if not prompt or not prompt.strip():
            raise ValueError("--mode json requires a prompt argument")
        if native_session is None:
            native_session = NativeSessionTree.create(cwd, persist=False)
        return run_json_mode(
            adapter=repl_adapter,
            prompt=prompt,
            cwd=cwd,
            native_session=native_session,
            stdout_buffer=sys.stdout.buffer,
            error_stream=sys.stderr,
        )

    # print
    prompt = args.prompt
    if prompt is None and not sys.stdin.isatty():
        prompt = sys.stdin.read()
    if not prompt or not prompt.strip():
        raise ValueError("--print requires a prompt argument")
    if native_session is not None:
        repl_adapter.native_session = native_session
    return run_print_mode(
        adapter=repl_adapter,
        prompt=prompt,
        cwd=cwd,
        stdout=sys.stdout,
        error_stream=sys.stderr,
    )


class ExtensionLoadError(ValueError):
    """An extension named on the command line that cannot be loaded.

    As in Pi (``main.ts``), it ends the startup with status 1:
    ``Error: Failed to load extension "<path>": <error>`` and a hint.
    """

    def __init__(self, path: str, error: str) -> None:
        super().__init__(f'Failed to load extension "{path}": {error}')


_EXTENSION_LOAD_FAILURE_HINT = 'Hint: Start without extensions using "pipy -ne".'


def _resource_options_from_args(
    args: Any, *, report_load_errors: bool = True
) -> RuntimeResourceOptions:
    """Resolve Pi-shaped source-loading flags for one REPL run.

    An unknown ``builtin:<name>`` is an :class:`ExtensionLoadError`, as Pi's
    resource loader reports it (``Unknown built-in extension: <path>``).
    pipy has no ``builtin:llama.cpp``, so that one is unknown here too.
    Without ``report_load_errors`` it is left out instead, as
    ``--list-models`` in Pi ignores the load errors.
    """

    from pipy_harness.native.resource_enablement import (
        BUILTIN_EXTENSIONS,
        builtin_extension_name,
    )

    cwd = args.cwd.expanduser().resolve()
    extension_paths: list[str] = []
    builtin_extensions: list[str] = []
    for value in getattr(args, "extensions", None) or []:
        name = builtin_extension_name(value)
        if name is None:
            extension_paths.append(value)
        elif name not in BUILTIN_EXTENSIONS:
            if report_load_errors:
                raise ExtensionLoadError(value, f"Unknown built-in extension: {value}")
        elif name not in builtin_extensions:
            builtin_extensions.append(name)
    return RuntimeResourceOptions(
        extension_paths=_resolve_cli_resource_paths(cwd, extension_paths),
        skill_paths=_resolve_cli_resource_paths(cwd, getattr(args, "skills", None)),
        prompt_template_paths=_resolve_cli_resource_paths(
            cwd, getattr(args, "prompt_templates", None)
        ),
        theme_paths=_resolve_cli_resource_paths(cwd, getattr(args, "themes", None)),
        no_extensions=bool(getattr(args, "no_extensions", False)),
        no_skills=bool(getattr(args, "no_skills", False)),
        no_prompt_templates=bool(getattr(args, "no_prompt_templates", False)),
        no_themes=bool(getattr(args, "no_themes", False)),
        extension_flag_tokens=tuple(getattr(args, "extension_flag_tokens", ())),
        no_mcp=bool(getattr(args, "no_mcp", False)),
        builtin_extensions=tuple(builtin_extensions),
    )


def _resolve_cli_resource_paths(
    cwd: Path,
    values: list[str] | None,
) -> tuple[Path, ...]:
    """Resolve repeated source-loading path flags relative to ``cwd``."""

    resolved: list[Path] = []
    for value in values or []:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = cwd / path
        try:
            path = path.resolve(strict=False)
        except OSError:
            continue
        resolved.append(path)
    return tuple(resolved)


def _build_catalog_state(
    runtime_api_key: str | None = None,
    *,
    cwd: Path | None = None,
    settings_manager: SettingsManager | None = None,
    resource_options: RuntimeResourceOptions | None = None,
    extension_batch: ExtensionActivationBatch | None = None,
) -> ProviderCatalogState:
    """Build the shared provider/model catalog state for the REPL.

    Backs both ``/model`` selection and availability over the full catalog
    (built-in + models.json + ds4 env shim) with the same matcher and auth gate
    used by ``--list-models``. ``runtime_api_key`` is the ``--api-key`` override
    (highest auth priority; never archived).
    """

    state = ProviderCatalogState(
        auth_store=AuthStore(),
        openai_codex_auth_path=default_openai_codex_auth_path(),
        runtime_api_key=runtime_api_key,
    )
    if cwd is not None and settings_manager is not None:
        providers, unregistered = _extension_provider_contributions(
            cwd,
            settings_manager=settings_manager,
            resource_options=resource_options,
            extension_batch=extension_batch,
        )
        state.set_extension_provider_contributions(providers, unregistered)
    return state


def _startup_thinking_level(
    thinking: str | None, settings_manager: SettingsManager | None
) -> str:
    """Startup thinking level (subset of Pi ``sdk.ts:238-256``).

    ``--thinking`` wins, then the settings ``defaultThinkingLevel``, then Pi's
    ``DEFAULT_THINKING_LEVEL`` (``medium``). The caller clamps the result to
    the startup model (Pi ``sdk.ts:258-263``). The session-restore rung is
    :func:`_restore_startup_session_settings`; Pi's per-model thinking setting
    has no pipy input and is not ported.
    """

    explicit = _validated_thinking_level(thinking)
    if explicit is not None:
        return explicit
    if settings_manager is not None:
        configured = settings_manager.get_default_thinking_level()
        if configured is not None:
            return configured
    return DEFAULT_THINKING_LEVEL


def _restore_startup_session_settings(
    provider_state: NativeReplProviderState,
    native_session: Any,
    settings_manager: SettingsManager | None,
) -> None:
    """Start an opened session on its own model and thinking level.

    Pi ``createAgentSession`` (``core/sdk.ts:194-256``): a session with
    messages restores the branch's last ``model_change`` unless the CLI pinned
    a model, and its last ``thinking_level_change`` unless the CLI gave
    ``--thinking`` (the settings default or ``medium`` when it has none). An
    unrestorable model keeps the startup selection and prints Pi's fallback
    warning. Recording entries for new sessions happens once the session runs.
    """

    from pipy_harness.native.session_settings import resolve_session_settings

    if not native_session.build_context().messages:
        return
    configured = (
        settings_manager.get_default_thinking_level()
        if settings_manager is not None
        else None
    )
    decision = resolve_session_settings(
        native_session.get_branch(),
        has_messages=True,
        cli_selection=provider_state.cli_selection,
        cli_thinking=provider_state.cli_thinking_level,
        fallback_selection=provider_state.selection,
        current_thinking=provider_state.thinking_level or DEFAULT_THINKING_LEVEL,
        default_thinking=configured or DEFAULT_THINKING_LEVEL,
        usable=provider_state.restorable,
    )
    from pipy_harness.native.repl_state import normalize_repl_fake_selection

    provider_state.selection = normalize_repl_fake_selection(decision.selection)
    provider_state.thinking_level = decision.thinking_level
    if decision.fallback_message is not None:
        print(f"pipy: {decision.fallback_message}", file=sys.stderr)


def _validated_thinking_level(thinking: str | None) -> str | None:
    """Validate a ``--thinking`` value, warning (not failing) on invalid input."""

    if not thinking:
        return None
    from pipy_harness.native.thinking import validate_thinking_level

    level, warning = validate_thinking_level(thinking)
    if warning is not None:
        print(f"pipy: {warning}", file=sys.stderr)
    return level


def _handle_list_models(
    search: str | None,
    *,
    cwd: Path | None = None,
    settings_manager: SettingsManager | None = None,
    resource_options: RuntimeResourceOptions | None = None,
    api_key: str | None = None,
    extension_batch: ExtensionActivationBatch | None = None,
) -> int:
    """Print the available provider/models table and exit (Pi `--list-models`)."""

    state = _build_catalog_state(
        runtime_api_key=api_key,
        cwd=cwd,
        settings_manager=settings_manager,
        resource_options=resource_options,
        extension_batch=extension_batch,
    )
    output = format_list_models(
        state.get_available(), search=search, load_error=state.error
    )
    print(output)
    return 0


def _extension_provider_contributions(
    cwd: Path,
    *,
    settings_manager: SettingsManager,
    resource_options: RuntimeResourceOptions | None,
    extension_batch: ExtensionActivationBatch | None = None,
) -> tuple[tuple[Any, ...], tuple[str, ...]]:
    from pipy_harness.native.extensions.collectors import (
        extension_providers,
        extension_unregistered_providers,
    )

    if extension_batch is not None:
        return (
            extension_providers(extension_batch.activated),
            extension_unregistered_providers(extension_batch.activated),
        )
    batch = _build_extension_activation_batch(
        cwd,
        settings_manager=settings_manager,
        resource_options=resource_options,
    )
    return (
        extension_providers(batch.activated),
        extension_unregistered_providers(batch.activated),
    )


def _build_extension_activation_batch(
    cwd: Path,
    *,
    settings_manager: SettingsManager,
    resource_options: RuntimeResourceOptions | None,
    preloaded: ExtensionActivationBatch | None = None,
    pending: bool = False,
    reserved_tool_names: tuple[str, ...] = (),
    report: bool = False,
) -> ExtensionActivationBatch:
    """Discover and activate one reusable extension batch for ``cwd``.

    ``report`` names each package and extension that did not load on stderr,
    here already: a start that fails on the missing provider needs it."""

    options = resource_options or RuntimeResourceOptions.empty()
    package_roots = compose_package_runtime(
        settings_manager,
        cwd,
        install_theme_registry=False,
    )
    from pipy_harness.native.extension_provider_catalog import (
        extension_reserved_command_names,
        extension_reserved_tool_names,
    )
    from pipy_harness.native.extensions.activation import activate_extension_batch
    from pipy_harness.native.extensions.packages import discover_extensions
    from pipy_harness.native.resource_enablement import is_resource_enabled
    from pipy_harness.native.resources import WorkspaceResources

    workspace_resources = WorkspaceResources.discover(
        cwd,
        package_roots=package_roots,
        explicit_skill_paths=options.skill_paths,
        explicit_prompt_template_paths=options.prompt_template_paths,
        include_skills_defaults=not options.no_skills,
        include_prompt_template_defaults=not options.no_prompt_templates,
        include_workspace_defaults=settings_manager.project_trusted,
    ).with_enablement(
        skills_patterns=settings_manager.get_skills_patterns(),
        prompts_patterns=settings_manager.get_prompts_patterns(),
        enable_skill_commands=settings_manager.get_enable_skill_commands(),
    )

    descriptors = discover_extensions(
        cwd,
        package_roots=() if options.no_extensions else package_roots.extensions,
        explicit_paths=options.extension_paths,
        include_defaults=not options.no_extensions,
        include_workspace_defaults=settings_manager.project_trusted,
    )
    patterns = settings_manager.get_extensions_patterns()
    if patterns:
        descriptors = [
            descriptor
            for descriptor in descriptors
            if descriptor.source_kind == "cli"
            or is_resource_enabled(descriptor.name, patterns)
        ]
    batch = activate_extension_batch(
        descriptors,
        reserved_command_names=extension_reserved_command_names(
            workspace_resources.custom_command_slash_names()
        ),
        reserved_tool_names=extension_reserved_tool_names(reserved_tool_names),
        preloaded=preloaded,
        pending=pending,
        diagnostic=lambda message: print(message, file=sys.stderr),
    )
    if report:
        from pipy_harness.native.diagnostics import emit_diagnostic
        from pipy_harness.native.extension_hooks import report_not_loaded
        from pipy_harness.native.package_runtime import report_disabled_packages

        show = partial(emit_diagnostic, None, sys.stderr)
        report_disabled_packages(package_roots, show)
        report_not_loaded(batch.activated, cwd, options.extension_paths, show)
    return batch


def _construction_options_for(
    settings_manager: SettingsManager | None,
) -> ConstructionOptions:
    """Build the settings-derived :class:`ConstructionOptions` for a run.

    The ``retry.*`` settings feed the provider HTTP retry policy, the idle
    timeout feeds every adapter's requests and the transport and
    websocket-connect knobs feed the openai-codex adapter. In normal REPL startup a settings manager is always present, so the
    codex provider is built from the settings-derived ``RetryPolicy`` (its
    defaults honor the documented ``baseDelayMs``/``maxRetryDelayMs``). The
    ``None`` branch returns the default options (built-in provider field
    defaults) for direct or test callers that pass no settings manager. Explicit
    ``null`` timeout settings raise here, before any provider is instantiated.
    """

    if settings_manager is None:
        return ConstructionOptions()
    return ConstructionOptions(
        retry_policy=retry_policy_from_settings(settings_manager),
        idle_timeout_seconds=timeout_ms_to_seconds(
            settings_manager.get_effective_provider_timeout_ms()
        ),
        openai_codex_transport=settings_manager.get_transport(),
        openai_codex_websocket_connect_timeout_seconds=timeout_ms_to_seconds(
            settings_manager.get_websocket_connect_timeout_ms()
        ),
    )


if __name__ == "__main__":
    raise SystemExit(main())
