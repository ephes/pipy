"""Opt-in headless composition of the existing native durable SDK authority."""

from __future__ import annotations

import asyncio
import functools
import os
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pipy_harness.durable_product_api import (
    create_reporting_product_session,
    open_reporting_product_session,
)
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.generation_transport import owned_call
from pipy_harness.native.durable.inspection import inspect_store, inspect_store_task
from pipy_harness.native.durable.inspection_values import InspectionError
from pipy_harness.native.durable.report_lines import report_sink
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.sdk import (
    DurableProductError,
    DurableProductSession,
    DurableProviderProfile,
    DurableRunResult,
    DurableRunSelection,
    create_durable_product_session,
    open_durable_product_session,
)

from .native.automation.durable_args import (
    OPERATOR_ACTIONS,
    DurableCLIError,
    DurableCommand,
    DurableHelp,
    input_message,
    parse_args,
)
from .native.automation.durable_lifetime import (
    CommandInterrupted,
    CommandOwner,
    SignalOwner,
    read_input,
    signal_domain,
    stdin_fd,
    write_output,
)
from .native.automation.durable_output import final_text, json_output, run_output

if TYPE_CHECKING:
    from pipy_harness.durable_host_agent import HostAgent
    from pipy_harness.native.settings import SettingsManager


def build_profile(
    command: DurableCommand, settings: "SettingsManager | None" = None
) -> DurableProviderProfile:
    """The provider profile of ``command``; ``settings`` are the workspace
    settings it reads (default: :func:`workspace_settings`; the ordinary
    routes pass the ones their catalog was bound under, DE44l)."""
    # Called only on the CLI owner thread for explicitly profiled execution.
    # Passive inspection/terminal reopening never constructs this catalog.
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.provider_construction import ConstructionOptions
    from pipy_harness.native.repl.turn_leaves import pricing_from_cost

    environment = dict(os.environ)
    catalog = ProviderCatalogState(env=environment)
    spec = catalog.find(command.provider or "", command.model or "")
    if catalog.error is not None or spec is None:
        raise DurableCLIError("incompatible", exit_code=1)
    assert catalog.auth_store is not None
    if settings is None:
        settings = workspace_settings(command, environment)
    return DurableProviderProfile(
        spec,
        auth_path=catalog.auth_store.path.absolute(),
        env=environment,
        runtime_api_key=None,
        config=catalog._models_json_auth(spec.provider_name),
        thinking=command.thinking,
        options=ConstructionOptions(),
        pricing=pricing_from_cost(spec.cost),
        # Read per request, as the ordinary loop reads images.blockImages.
        block_images=settings.get_block_images,
    )


def workspace_settings(
    command: DurableCommand, environment: dict[str, str]
) -> "SettingsManager":
    """The workspace's layered settings as a headless ordinary run reads them:
    global, plus the project's when the saved or default trust admits it
    (headless, nothing asks)."""
    from pipy_harness.native.project_trust import (
        ProjectTrustStore,
        default_project_trust_path,
        resolve_project_trust,
    )
    from pipy_harness.native.settings import SettingsManager

    assert command.workspace is not None
    workspace = command.workspace.absolute()
    # Global settings only: project settings cannot choose their own gate.
    bootstrap = SettingsManager.for_workspace(
        workspace, env=environment, project_trusted=False
    )
    trusted = resolve_project_trust(
        workspace,
        trust_store=ProjectTrustStore(default_project_trust_path(env=environment)),
        default_project_trust=bootstrap.get_default_project_trust(),
    ).trusted
    return SettingsManager.for_workspace(
        workspace, env=environment, project_trusted=trusted
    )


def _notice(line: str) -> None:
    """A host notice on stderr, as the host agent's (``pipy: <line>``)."""
    sys.stderr.write(f"pipy: {line}\n")
    sys.stderr.flush()


def _openers(command: DurableCommand, agent: Any) -> tuple[Any, Any]:
    """The product's create and open. DE39f: in text output, each report is
    one content-free line with the host's notices; ``--format json`` writes
    nothing to stderr on success (the headless contract headless-cli-v1
    pins), and DE43 decides a machine-readable one."""
    if command.format != "text":
        return create_durable_product_session, open_durable_product_session
    on_report = report_sink(_notice, None if agent is None else agent.registry)
    return (
        functools.partial(create_reporting_product_session, on_report),
        functools.partial(open_reporting_product_session, on_report),
    )


def open_agent(
    command: DurableCommand, notify: Callable[[str], None] | None = None
) -> "HostAgent":
    """The agent source of a profiled run (DE24e2c): the workspace's
    extensions and MCP servers as an ordinary session loads them, none with
    ``--no-tools``. Their diagnostics and notifications go to ``notify``
    (default: stderr). The caller closes it after the product session."""
    from pipy_harness.durable_host_agent import HostAgent, open_host_agent

    if command.no_tools:
        return HostAgent()
    assert command.workspace is not None
    settings = workspace_settings(command, dict(os.environ))
    return open_host_agent(command.workspace.absolute(), settings, notify=notify)


def inspect_metadata(command: DurableCommand) -> dict[str, Any]:
    path = str(command.store.absolute())
    if command.task_id is not None:
        value = inspect_store_task(
            path, command.task_id, restart_limit=command.restart_limit
        )
        return {"tasks": [] if value is None else [value.to_tree()]}
    cursor = None
    tasks: list[dict[str, Any]] = []
    while True:
        page = inspect_store(
            path,
            conversation_id=command.conversation_id,
            cursor=cursor,
            restart_limit=command.restart_limit,
        )
        tasks.extend(t.to_tree() for t in page.tasks)
        cursor = page.next
        if cursor is None:
            return {"tasks": tasks}


async def _inspect(command: DurableCommand, owner: CommandOwner) -> int:
    value = await owner.stage(
        owner.accept(owned_call(lambda: inspect_metadata(command)))
    )
    envelope = {
        "format": "pipy-durable-output",
        "version": 1,
        "operation": "inspect",
        **value,
    }
    await owner.stage(
        owner.accept(
            write_output(
                json_output(envelope),
                owner,
            )
        )
    )
    return 0


async def _content(
    command: DurableCommand, owner: CommandOwner, fd: int | None
) -> str | None:
    content = command.prompt
    if fd is not None:
        content = await read_input(fd, owner, AgentUserMessage.CONTENT_MAX_LENGTH * 4)
        input_message(content)
    return content


async def _execute(
    command: DurableCommand,
    owner: CommandOwner,
    fd: int | None,
    hosts: list["HostAgent"],
) -> int:
    owner.check()
    if command.action == "inspect":
        return await _inspect(command, owner)
    assert command.workspace is not None
    content = await _content(command, owner, fd)
    owner.check()
    profile = None if command.provider is None else build_profile(command)
    owner.check()
    tools: dict[str, ToolRegistration] | None = (
        {} if command.no_tools or profile is None else None
    )
    agent = None
    if profile is not None:
        # Passive reopening (no profile) binds no tools and loads none. An
        # operator decision opens the configured agent like a run does: its
        # extension and MCP tools belong to the catalog the decision checks.
        hosts.append(open_agent(command))
        agent = hosts[-1].agent
        owner.check()
    create, reopen = _openers(command, agent)
    if command.action == "start":
        assert profile is not None and content is not None
        offered = create(
            command.store,
            workspace=command.workspace,
            profile=profile,
            tools=tools,
            restart_limit=command.restart_limit,
            agent=agent,
        )
    else:
        offered = reopen(
            command.store,
            workspace=command.workspace,
            profile=profile,
            tools=tools,
            restart_limit=command.restart_limit,
            agent=agent,
        )
    owner.factory = owner.accept(offered)
    owner.product = await owner.stage(owner.factory)
    product = owner.product
    if command.action == "start":
        assert content is not None
        await owner.stage(owner.accept(product.submit(content)))
    if command.action in OPERATOR_ACTIONS:
        output = await _operator(command, owner, product)
        code = 0
    else:
        if command.nonce is not None:
            assert command.task_id is not None
            selection = DurableRunSelection(command.task_id, command.nonce)
        else:
            selection = None
        result = await owner.stage(owner.accept(product.resume(selection)))
        output = run_output(result)
        unanswered = (
            await owner.stage(owner.accept(product._run_unanswered(result.task_id)))
            if result.status == "terminal"
            else None
        )
        code = run_exit_code(result, unanswered)
    text = json_output(output)
    if command.format == "text" and command.action not in OPERATOR_ACTIONS:
        text = final_text(result) + "\n" if code == 0 else ""
    if text:
        await owner.stage(owner.accept(write_output(text, owner)))
    if code:
        sys.stderr.write(
            "Durable command unavailable: " + ("held" if code == 3 else "failed") + "\n"
        )
    return code


def run_exit_code(result: DurableRunResult, unanswered: str | None) -> int:
    """0 only for an answered run: a completed generation whose run ended
    ``unanswered`` (a queued reset after tools) fails; 3 for a held run."""
    if result.status == "held":
        return 3
    if (
        result.status == "terminal"
        and result.inspection.outcome == "completed"
        and unanswered is None
    ):
        return 0
    return 1


async def _operator(
    command: DurableCommand, owner: CommandOwner, product: DurableProductSession
) -> dict[str, Any]:
    assert command.task_id is not None and command.nonce is not None
    payload: dict[str, Any]
    if command.action == "adjudicate-interrupted":
        decision = await owner.stage(
            owner.accept(
                product.adjudicate_interrupted(command.task_id, nonce=command.nonce)
            )
        )
        payload = decision.to_tree()
    elif command.action == "verify-blocked":
        decision = await owner.stage(
            owner.accept(
                product.verify_blocked(
                    command.task_id, nonce=command.nonce, witness=command.witness
                )
            )
        )
        payload = decision.to_tree()
    else:
        authorization = await owner.stage(
            owner.accept(product.authorize_retry(command.task_id, nonce=command.nonce))
        )
        payload = authorization.to_tree()
    return {
        "format": "pipy-durable-output",
        "version": 1,
        "operation": command.action,
        **payload,
    }


async def _finish(owner: CommandOwner) -> None:
    cleanup = owner.accept(owner.cleanup())
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            continue
    cleanup.result()


async def _run(command: DurableCommand, owner: CommandOwner, fd: int | None) -> int:
    hosts: list[HostAgent] = []
    try:
        return await _execute(command, owner, fd, hosts)
    finally:
        try:
            await _finish(owner)
        finally:
            # After the product session closed: its tools stop with it.
            for host in hosts:
                host.close()


def _drive(
    runner: asyncio.Runner, command: DurableCommand, owner: CommandOwner, fd: int | None
) -> int:
    try:
        return runner.run(_run(command, owner, fd))
    except CommandInterrupted:
        return owner.signals.exit_code or 1
    except BrokenPipeError:
        return 141
    except asyncio.CancelledError:
        sys.stderr.write("Durable command unavailable: cancelled\n")
    except DurableCLIError as error:
        sys.stderr.write(str(error) + "\n")
        return error.exit_code
    except (DurableProductError, InspectionError) as error:
        sys.stderr.write("Durable command unavailable: " + error.detail + "\n")
    except Exception:  # noqa: BLE001 - raw private provider/backend failures stay private
        sys.stderr.write("Durable command unavailable: unavailable\n")
    return 1


def durable_main(argv: list[str]) -> int:
    if argv[:1] == ["migrate"]:
        # DE44b: synchronous DE41 operations; no store is opened as a writer.
        from pipy_harness.durable_migrate import migrate_main

        return migrate_main(argv[1:])
    try:
        command = parse_args(argv)
        if command.action == "tui" and command.read_only:
            # DE43d2: paint a store another process drives; never writes.
            from pipy_harness.durable_tui_viewer import run_durable_tui_viewer

            return run_durable_tui_viewer(command)
        if command.action == "tui":
            # The terminal owns its keys and signals: no headless signal domain.
            from pipy_harness.durable_tui import run_durable_tui

            return run_durable_tui(command)
        if command.action == "rpc" and command.read_only:
            from pipy_harness.durable_rpc_viewer import run_durable_rpc_viewer

            return run_durable_rpc_viewer(command)
        if command.action == "rpc":
            # The RPC owns stdin and stdout; EOF ends it, as `--mode rpc`.
            from pipy_harness.durable_rpc import run_durable_rpc

            return run_durable_rpc(command)
        prior = signal_domain()
        fd = stdin_fd() if command.stdin else None
    except DurableHelp:
        return 0
    except DurableCLIError as error:
        sys.stderr.write(str(error) + "\n")
        return error.exit_code
    signals = SignalOwner(prior)
    runner = asyncio.Runner()
    owner = CommandOwner(signals)
    code = 1
    try:
        signals.install()
        signals.loop = runner.get_loop()
        code = _drive(runner, command, owner, fd)
    except Exception:  # noqa: BLE001 - setup diagnostics are fixed and payload-free
        sys.stderr.write("Durable command unavailable: unavailable\n")
        code = 1
    finally:
        try:
            runner.close()
        except Exception:  # noqa: BLE001 - loop cleanup failure can never mean success
            sys.stderr.write("Durable command unavailable: unavailable\n")
            code = 1
        finally:
            signals.restore()
    # A notification during Runner.close still owns the process disposition.
    return signals.exit_code if signals.exit_code is not None else code
