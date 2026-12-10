"""Ordinary print, stdin and ``--mode json`` on the durable product (DE44d).

``pipy -p``/``--print`` and ``--mode json`` (with the prompt as an argument
or on stdin) read ``PIPY_DURABLE_DEFAULT`` once and ask the DE44a selector
(``select_session``) which session the run binds, before any executor or
session file exists:

* a SQLite selection (a new session under ``1``, or an existing durable
  store under either value) runs on the durable product: a new session is
  published with ``create_session_store`` and opened like any store, with
  ``expected_binding`` checked under the writer lease;
* ``--no-session`` under ``1`` runs on Memory;
* a JSONL selection, ``--no-session`` under ``0`` and, under ``0``, a request
  the selector refuses keep the ordinary executor unchanged
  (:func:`run_headless_durable` returns ``None``).

The run uses the DE44c product binding (``DurableBackedProductSession``):
one input is admitted and driven until it settles. Print writes the final
answer to stdout; JSON writes the session header, the committed events
through the ordinary automation serializer and one ``agent_settled``.
Diagnostics go to stderr.

Tools (DE44i): the run binds the seven built-in tools (``--no-tools``:
none) and the store keeps the ordinary loop's tool stops (``tool_stops``);
another tool selection (``--tools``, ``--exclude-tools``,
``--no-builtin-tools``, a ``defaultTools`` setting other than the built-ins)
and a ``--tool-budget`` other than 50 refuse ``tools``/``tool_budget``.

What the binding cannot keep is refused by name before any session write
or provider call (:class:`DurableOrdinaryUnsupported`, status 2):
extensions (``-ne`` is required),
``--api-key``, ``--name``, the TTY picker of ``-r``, forks, a foreign
session copy, commands or file references in the prompt, and prompt flags
when continuing a store. JSON for a store whose history the event
projection cannot show refuses ``json_events`` once the writer has applied
its open-time repairs, before the activity marker, any admission or
provider call. Limits are listed in the DE44 work order.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness.durable_product_api import HistoryNotProjectable
from pipy_harness.native.agent.messages import AgentAssistantMessage
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.product_values import (
    DurableProductError,
    DurableProviderProfile,
)
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_policy import read_durable_default
from pipy_harness.native.session_selection import (
    Selection,
    SessionSelectionRefused,
    select_session,
    session_request,
)
from pipy_harness.native.session_tree import CURRENT_SESSION_VERSION
from pipy_harness.product_durable import (
    DurableBackedProductSession,
    DurableOrdinaryUnsupported,
    refuse_unbound_text,
)

if TYPE_CHECKING:
    from pipy_harness.native.settings import SettingsManager

_NEXT = "or set PIPY_DURABLE_DEFAULT=0 for a legacy session"

# Selector refusals the ordinary executor reports itself under ``0``.
_ORDINARY_REASONS = frozenset({"not_found", "ambiguous", "aborted", "invalid"})


def _refuse(capability: str, action: str) -> DurableOrdinaryUnsupported:
    return DurableOrdinaryUnsupported(capability, f"{action}, {_NEXT}")


def run_headless_durable(
    args: Any,
    *,
    app_mode: str,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> int | None:
    """Run one print/JSON invocation durably, or ``None`` for the ordinary
    executor. Raises ``ValueError`` (status 2) for every refusal before any
    session write."""
    durable = read_durable_default()
    selection = _select(args, durable, sessions_root, stdin_is_tty)
    if selection is None or selection.kind in ("jsonl", "none"):
        return None
    if selection.action == "fork":
        raise _refuse(
            "fork", "it waits for the DE44a2 child builder; continue the source"
        )
    _refuse_unbound_flags(args)
    if selection.action == "open":
        _refuse_prompt_flags(args)
    _check_tool_budget(args)
    if not selection.workspace.is_dir():
        raise ValueError(f"cwd is not a directory: {selection.workspace}")
    _check_input_runtime(args, selection.workspace.resolve())
    prompt = _prompt(args, app_mode)
    refuse_unbound_text(prompt, _NEXT)
    return _run(args, app_mode, selection, prompt)


def _select(
    args: Any,
    durable: bool,
    sessions_root: Path | None,
    stdin_is_tty: Callable[[], bool],
) -> Selection | None:
    """The selector's choice; ``None`` where the ordinary executor decides
    (under ``0``: the terminal picker and refusals it reports itself)."""
    foreign: list[object] = []

    def decline(candidate: object) -> bool:
        foreign.append(candidate)
        return False

    try:
        request = session_request(
            session=getattr(args, "session_target", None),
            fork=getattr(args, "fork_target", None),
            session_id=getattr(args, "session_id", None),
            continue_recent=bool(getattr(args, "continue_recent", False)),
            resume=bool(getattr(args, "resume_picker", False)),
            no_session=bool(getattr(args, "no_session", False)),
        )
        if request.mode == "resume" and stdin_is_tty():
            # The ordinary ``-r`` on a terminal opens its picker.
            if not durable:
                return None
            raise _refuse(
                "resume_picker",
                "pass --session with the session's id or path (the picker over "
                "both session kinds waits for DE44a2)",
            )
        return select_session(
            args.cwd.expanduser().resolve(),
            request,
            durable=durable,
            sessions_root=sessions_root,
            confirm_fork=decline,
        )
    except SessionSelectionRefused as refused:
        if foreign and (durable or getattr(foreign[0], "kind", "") != "jsonl"):
            raise _refuse(
                "fork",
                "open the session in its own workspace (copying it here "
                "waits for the DE44a2 child builder)",
            ) from None
        if not durable and refused.reason in _ORDINARY_REASONS:
            return None
        raise


def bound_tools(
    args: Any, settings: SettingsManager | None
) -> dict[str, ToolRegistration] | None:
    """The tools of the ordinary binding (DE44i): ``None`` for the seven
    built-in tools, ``{}`` with ``--no-tools``. Another selection (tool
    flags, or a ``defaultTools`` setting other than the built-ins) refuses
    ``tools``: the durable store binds its catalog once."""
    from pipy_harness.cli import _tool_filter_options_from_args
    from pipy_harness.native.tool_capabilities import (
        DEFAULT_TOOL_NAMES,
        ToolFilterOptions,
    )

    options = _tool_filter_options_from_args(args)
    # The flags themselves, not only their normalized options: ``--tools ''``
    # or ``--no-tools --no-builtin-tools`` normalize to a plain selection.
    filtered = (
        getattr(args, "tools", None) is not None
        or getattr(args, "exclude_tools", None) is not None
        or bool(getattr(args, "no_builtin_tools", False))
    )
    if not filtered and options == ToolFilterOptions(no_tools=True):
        return {}
    if filtered or options != ToolFilterOptions():
        raise _refuse(
            "tools",
            "omit --tools, --exclude-tools and --no-builtin-tools (pass "
            "--no-tools for none; another tool selection is not bound yet)",
        )
    selected = None if settings is None else settings.get_default_tools()
    if selected is not None and set(selected) != set(DEFAULT_TOOL_NAMES):
        raise _refuse(
            "tools",
            "remove the defaultTools setting or pass --no-tools (another "
            "default tool selection is not bound yet)",
        )
    return None


def _refuse_unbound_flags(args: Any) -> None:
    if (
        not getattr(args, "no_extensions", False)
        or getattr(args, "extensions", None)
        or getattr(args, "extension_flag_tokens", ())
    ):
        raise _refuse(
            "extensions",
            "pass -ne without -e (extension commands, hooks, providers and "
            "events wait for DE36-DE38)",
        )
    if getattr(args, "api_key", None) is not None:
        raise _refuse(
            "api_key",
            "store the key with the provider's auth (durable recovery "
            "reconstructs the provider without a runtime key)",
        )
    if getattr(args, "session_name", None) is not None:
        raise _refuse("name", "omit --name (naming a durable session waits for DE44a2)")


def _refuse_prompt_flags(args: Any) -> None:
    """An existing store keeps the request template its creator bound
    (DE44c limit 3), so flags that would change this run's system prompt
    cannot apply to it."""
    for flag, given in (
        ("system_prompt", getattr(args, "system_prompt", None) is not None),
        ("append_system_prompt", bool(getattr(args, "append_system_prompt", None))),
        ("no_context_files", bool(getattr(args, "no_context_files", False))),
        ("no_skills", bool(getattr(args, "no_skills", False))),
    ):
        if given:
            raise _refuse(
                flag,
                "omit it when continuing a durable session (the store keeps "
                "the system prompt it was created with)",
            )


def _check_tool_budget(args: Any) -> None:
    """The ordinary range check, so an invalid value fails as it does there;
    the stored stops keep the ordinary default (DE44i)."""
    from pipy_harness.native.agent.loop_policy import MAX_AGENT_TOOL_BUDGET
    from pipy_harness.native.durable.tool_stops import ORDINARY_BUDGET

    if args.tool_budget < 1 or args.tool_budget > MAX_AGENT_TOOL_BUDGET:
        raise ValueError(
            "--tool-budget must be in "
            f"[1, {MAX_AGENT_TOOL_BUDGET}]; got {args.tool_budget}"
        )
    if args.tool_budget != ORDINARY_BUDGET:
        raise _refuse(
            "tool_budget",
            f"omit --tool-budget (a durable store keeps the ordinary budget "
            f"of {ORDINARY_BUDGET})",
        )


def _check_input_runtime(args: Any, workspace: Path) -> None:
    """The ordinary startup check of an explicit ``--input-runtime``, against
    the selected session's workspace."""
    from pipy_harness.native.repl_input import validate_native_repl_input_runtime

    validate_native_repl_input_runtime(
        input_stream=sys.stdin,
        error_stream=sys.stderr,
        input_runtime=args.input_runtime,
        workspace=workspace,
    )


def _prompt(args: Any, app_mode: str) -> str:
    prompt = args.prompt
    if prompt is None and not sys.stdin.isatty():
        # Verbatim, as the ordinary modes read it: one multiline input.
        prompt = sys.stdin.read()
    if not prompt or not prompt.strip():
        flag = "--mode json" if app_mode == "json" else "--print"
        raise ValueError(f"{flag} requires a prompt argument")
    return str(prompt)


def _settings(args: Any, workspace: Path) -> SettingsManager:
    """The layered settings an ordinary headless run reads (no prompt asks
    for trust)."""
    from pipy_harness.cli import _build_runtime_settings, _resolve_runtime_project_trust

    trusted = _resolve_runtime_project_trust(args, workspace)
    return _build_runtime_settings(workspace, project_trusted=trusted)


def headless_profile(
    args: Any, workspace: Path, settings: SettingsManager
) -> DurableProviderProfile:
    """The durable provider profile of the ordinary selection: the CLI's
    provider and model, else the settings' defaults; the thinking level as
    the ordinary startup resolves and clamps it. Tests replace this
    function to inject an offline transport."""
    from pipy_harness.cli import (
        _construction_options_for,
        _settings_str,
        _startup_thinking_level,
        _validated_thinking_level,
    )
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.repl.turn_leaves import pricing_from_cost
    from pipy_harness.native.thinking import clamp_thinking_level

    file_settings = settings.merged_file_settings()
    provider = args.native_provider or _settings_str(file_settings, "defaultProvider")
    model = args.native_model or _settings_str(file_settings, "defaultModel")
    environment = dict(os.environ)
    catalog = ProviderCatalogState(env=environment)
    spec = None
    if provider and model and provider != "fake":
        spec = catalog.find(provider, model)
    if catalog.error is not None or spec is None:
        raise _refuse(
            "provider",
            "pass --native-provider and --native-model of a catalog model, or "
            "set defaultProvider and defaultModel (the stored /model default "
            "and the fake provider are not bound)",
        )
    assert catalog.auth_store is not None
    level = _startup_thinking_level(_validated_thinking_level(args.thinking), settings)
    return DurableProviderProfile(
        spec,
        auth_path=catalog.auth_store.path.absolute(),
        env=environment,
        runtime_api_key=None,
        config=catalog._models_json_auth(spec.provider_name),
        thinking=clamp_thinking_level(spec, level),
        options=_construction_options_for(settings),
        retry=_generation_retry(settings),
        pricing=pricing_from_cost(spec.cost),
        block_images=settings.get_block_images,
    )


def _generation_retry(settings: SettingsManager) -> GenerationRetry:
    """The ordinary run's resolved retry policy (``retry_policy_from_settings``:
    ``retry.enabled``, ``retry.provider.maxRetries`` over
    ``retry.maxRetries``, the base delay and its cap, with the ordinary
    bounds) as the durable generation's. The durable transport makes one
    attempt per request and leaves retries to the generation, so both make
    the same number of attempts."""
    from pipy_harness.native.settings import retry_policy_from_settings

    policy = retry_policy_from_settings(settings)
    retries = policy.max_attempts - 1
    return GenerationRetry(
        retries > 0,
        retries,
        round(policy.initial_delay_seconds * 1000),
        round(policy.max_delay_seconds * 1000),
    )


def _system_prompt(
    args: Any,
    workspace: Path,
    profile: DurableProviderProfile,
    settings: SettingsManager,
    tools: dict[str, ToolRegistration] | None,
) -> str:
    from pipy_harness.product_durable import ordinary_system_prompt

    return ordinary_system_prompt(
        workspace,
        profile,
        not getattr(args, "no_context_files", False),
        tools=tools,
        settings=settings,
        system_prompt_source=getattr(args, "system_prompt", None),
        append_sources=getattr(args, "append_system_prompt", None),
        no_skills=bool(getattr(args, "no_skills", False)),
    )


def _open(
    args: Any,
    selection: Selection,
    profile: DurableProviderProfile,
    settings: SettingsManager,
    observer: Any,
) -> DurableBackedProductSession:
    from pipy_harness.durable_sync_api import create_memory_sync_session
    from pipy_harness.product_durable import open_store

    workspace = selection.workspace.resolve()
    tools = bound_tools(args, settings)
    if selection.kind == "memory":
        prompt = _system_prompt(args, workspace, profile, settings, tools)
        sync = create_memory_sync_session(
            workspace=workspace,
            profile=profile,
            tools=tools,
            system_prompt=prompt,
            tool_stops=True,
        )
        return DurableBackedProductSession(sync, profile, observer, _stderr)
    if selection.action == "new":
        from pipy_harness.native.session_discovery import create_session_store

        assert selection.session_id is not None and selection.path is not None
        create_session_store(
            selection.bucket,
            selection.session_id,
            workspace=workspace,
            profile=profile,
            path=selection.path,
            tools=tools,
            system_prompt=_system_prompt(args, workspace, profile, settings, tools),
            tool_stops=True,
        )
    session = open_store(
        selection,
        workspace=workspace,
        provider=profile,
        tools=tools,
        settings=None,
        resources=None,
        observer=observer,
        diagnostic_sink=_stderr,
        codemode=None,
        tool_search=False,
        mcp=None,
        require_projection=observer is not None,
    )
    assert isinstance(session, DurableBackedProductSession)
    return session


def _stderr(message: str) -> None:
    sys.stderr.write(message)


class _JsonEvents:
    """Committed ``AgentEvent`` values through the ordinary automation
    serializer, one JSON line each."""

    def __init__(self, writer: Any) -> None:
        from pipy_harness.native.automation.agent_events import (
            AutomationAgentEventAdapter,
        )
        from pipy_harness.native.automation.run_modes import JsonlEventSink

        self.sink = JsonlEventSink(writer)
        self._adapter = AutomationAgentEventAdapter(self.sink)

    def emit(self, event: Any) -> None:
        self._adapter.emit(event)


def _header(selection: Selection) -> dict[str, Any]:
    """The ordinary first JSON line. ``id`` is the outer session ID (a fresh
    one on Memory, ``None`` for a path-bound store); ``timestamp`` is when
    this run started."""
    session_id = selection.session_id
    if selection.kind == "memory":
        session_id = str(uuid.uuid4())
    return {
        "type": "session",
        "version": CURRENT_SESSION_VERSION,
        "id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "cwd": str(selection.workspace.resolve()),
    }


def _answer(messages: tuple[Any, ...]) -> str | None:
    for message in reversed(messages):
        if type(message) is AgentAssistantMessage:
            return message.content.value or None
    return None


def _run(args: Any, app_mode: str, selection: Selection, prompt: str) -> int:
    workspace = selection.workspace.resolve()
    settings = _settings(args, workspace)
    profile = headless_profile(args, workspace, settings)
    writer = None
    events: _JsonEvents | None = None
    if app_mode == "json":
        from pipy_harness.native.automation.jsonl import JsonlWriter

        writer = JsonlWriter(sys.stdout.buffer)
        events = _JsonEvents(writer)
    try:
        session = _open(args, selection, profile, settings, events)
    except HistoryNotProjectable:
        raise _refuse(
            "json_events",
            "use --print for this session (its committed history has a shape "
            "the event projection cannot show yet, so no events would be "
            "written)",
        ) from None
    except DurableProductError as error:
        return _unavailable(error)
    try:
        with session:
            result = _submit(session, prompt, selection, writer, events)
    except DurableProductError as error:
        return _unavailable(error)
    except RuntimeError as error:
        print(f"pipy: {error}", file=sys.stderr)
        return 1
    if events is not None and not session.observing:
        # The projection refused a later committed shape: the stream is
        # incomplete although the input ran.
        print(
            "pipy: the committed events could not all be written; "
            "pipy durable resume --format json shows the run",
            file=sys.stderr,
        )
        return 1
    return _report(result, app_mode)


def _submit(
    session: DurableBackedProductSession,
    prompt: str,
    selection: Selection,
    writer: Any,
    events: _JsonEvents | None,
) -> CodingSessionResultSnapshot:
    if writer is not None:
        writer.write_line(_header(selection))
    try:
        return session.submit(prompt)
    finally:
        if writer is not None and events is not None and events.sink.run_started:
            writer.write_line({"type": "agent_settled"})


def _unavailable(error: DurableProductError) -> int:
    print(f"pipy: durable session unavailable: {error.detail}", file=sys.stderr)
    return 1


def _report(result: CodingSessionResultSnapshot, app_mode: str) -> int:
    failure = result.provider_failure
    if failure is not None:
        print(
            f"pipy: run failed with {failure.error_type}: {failure.message.value}",
            file=sys.stderr,
        )
        return 1
    if app_mode == "print":
        text = _answer(result.messages)
        if text is not None:
            print(text, file=sys.stdout)
    return 0


__all__ = ["bound_tools", "headless_profile", "run_headless_durable"]
