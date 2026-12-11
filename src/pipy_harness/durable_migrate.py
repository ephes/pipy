"""``pipy durable migrate``: user-invoked legacy migration and reversal (DE44b).

One action per call, for one native session of one workspace: ``stage``,
``validate``, ``activate`` or ``reverse``. The session is resolved passively
through the DE44a selector (ID, unique prefix or tree path in the workspace
bucket); each action is the DE41 operation of the same name, run
synchronously under its own fences, so its idempotence and refusals are
DE41's. The output names the session's identity, the store kind its route
selects, the route generation and the store path; never session content.
A refusal prints a fixed code and, for a DE41 refusal, DE41's fixed reason.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .native.automation.durable_args import (
    DurableCLIError,
    DurableCommand,
    DurableHelp,
    MigrateCommand,
    parse_migrate_args,
)

if TYPE_CHECKING:
    from .native.session_routes import Route
    from .native.session_selection import LegacySession

REFUSED = "Durable migration refused: "
# DE41's one refusal whose message carries a detail from the tree.
STRICT = "native session is not strictly valid"


class MigrationRefused(Exception):
    """A refusal with a fixed ``code`` and an optional fixed ``reason``."""

    def __init__(self, code: str, reason: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason

    def line(self) -> str:
        detail = "" if self.reason is None else ": " + self.reason
        return REFUSED + self.code + detail + "\n"


def migrate_main(argv: list[str]) -> int:
    try:
        command = parse_migrate_args(argv)
    except DurableHelp:
        return 0
    except DurableCLIError as error:
        sys.stderr.write(str(error) + "\n")
        return error.exit_code
    try:
        value = run_migration(command)
    except MigrationRefused as refused:
        sys.stderr.write(refused.line())
        return 1
    except DurableCLIError as error:
        sys.stderr.write(str(error) + "\n")
        return error.exit_code
    except KeyboardInterrupt:
        # DE41 leaves the complete old or new state; the command can be
        # repeated.
        sys.stderr.write("Durable command unavailable: cancelled\n")
        return 130
    except Exception:  # noqa: BLE001 - raw private failures stay private
        sys.stderr.write("Durable command unavailable: unavailable\n")
        return 1
    try:
        sys.stdout.write(render(command, value))
        sys.stdout.flush()
    except BrokenPipeError:
        return 141
    return 0


def render(command: MigrateCommand, value: dict[str, Any]) -> str:
    if command.format == "json":
        envelope = {
            "format": "pipy-durable-output",
            "version": 1,
            "operation": "migrate-" + command.action,
            **value,
        }
        return json.dumps(envelope, ensure_ascii=False) + "\n"
    generation = value["generation"]
    text = (
        f"migrate {command.action}: session {value['session_id']} "
        f"selected {value['selected']} "
        f"generation {'-' if generation is None else generation} "
        f"store {'-' if value['store'] is None else value['store']}"
    )
    if "entries" in value:
        text += f" entries {value['entries']}"
    return text + "\n"


def _destination(command: MigrateCommand, found: LegacySession) -> Path:
    """``--store``; else the store the route selects; else the tree's name
    with the ``.sqlite`` suffix beside it (the bucket's store naming), so a
    repeated command after a lost acknowledgement finds the same stage."""
    if command.store is not None:
        path = command.store
    elif found.store is not None:
        path = found.store
    else:
        path = found.tree.with_suffix(".sqlite")
    # As DE41 normalizes it: directory aliases resolve, the basename stays.
    expanded = path.expanduser().absolute()
    return expanded.parent.resolve() / expanded.name


def run_migration(command: MigrateCommand) -> dict[str, Any]:
    from .native.session_routes import read_route
    from .native.session_selection import (
        SessionSelectionRefused,
        select_legacy_session,
    )

    workspace = command.workspace.expanduser().absolute()
    try:
        found = select_legacy_session(
            workspace, command.session, sessions_root=command.session_dir
        )
    except SessionSelectionRefused as refused:
        # The selector's messages may echo the reference: the code only.
        raise MigrationRefused(refused.reason) from None
    store = _destination(command, found)
    value: dict[str, Any] = {"session_id": found.session_id}
    route: Route | None = None
    try:
        if command.action == "stage":
            _stage(command, found, store, workspace)
        elif command.action == "validate":
            from .native.session_migration import validate_staged_session

            validated = validate_staged_session(
                found.tree,
                store,
                workspace=workspace,
                expected_identity=found.session_id,
                # The route must record the bucket's tree itself.
                exact_source=True,
            )
            value["entries"] = validated.entries
        elif command.action == "activate":
            from .native.session_migration import activate_staged_session

            route = activate_staged_session(
                found.tree,
                store,
                workspace=workspace,
                expected_identity=found.session_id,
                # The route must record the bucket's tree itself.
                exact_source=True,
            )
        else:
            from .native.session_migration import reverse_migration

            route = reverse_migration(
                found.tree,
                store,
                workspace=workspace,
                expected_identity=found.session_id,
            )
        if route is None:
            # Stage and validate change no route: report the current one.
            route = read_route(found.session_id, repair=False)
    except Exception as error:
        mapped = _refusal(error)
        if mapped is None:
            raise
        raise mapped from None
    value["selected"] = "jsonl" if route is None else route.store
    value["generation"] = None if route is None else route.generation
    # A reverse of a session whose route already selects its tree acts on
    # no store, and the route no longer names the one it left: no guess.
    known = (
        command.action != "reverse"
        or found.store is not None
        or command.store is not None
    )
    value["store"] = str(store) if known else None
    return {
        key: value[key]
        for key in ("session_id", "selected", "generation", "store", "entries")
        if key in value
    }


def _stage(
    command: MigrateCommand, found: LegacySession, store: Path, workspace: Path
) -> None:
    """Stage with the execution profile ``pipy durable start`` binds (the
    provider, model and thinking level) and the tool catalog the ordinary
    routes bind with their default flags (DE44l): the built-in tools, the
    workspace's extension tools and its MCP servers' tools, as an ordinary
    reopen of the migrated session binds them (none with ``--no-tools``).
    What the ordinary binding refuses (an extension with hooks, a
    ``defaultTools`` setting with ``codemode``) refuses the stage."""
    from . import durable_cli
    from .native.resource_loading import RuntimeResourceOptions
    from .native.session_migration import stage_legacy_session
    from .native.tool_capabilities import ToolFilterOptions
    from .ordinary_catalog import bind_catalog

    profiled = DurableCommand(
        "start",
        store,
        workspace,
        command.provider,
        command.model,
        command.thinking,
        command.no_tools,
        "json",
        None,
        False,
        None,
        None,
        None,
    )
    profile = durable_cli.build_profile(profiled)
    catalog = bind_catalog(
        workspace,
        durable_cli.workspace_settings(profiled, dict(os.environ)),
        ToolFilterOptions(no_tools=command.no_tools),
        RuntimeResourceOptions(),
        "stage again without them",
        offer_tool_search=True,
    )
    try:
        if catalog.agent is not None and _system_state(found.tree):
            raise MigrationRefused(
                "unsupported",
                "extension and MCP tools are not bound to a session whose "
                "history carries system prompt sections or tool declarations "
                "yet (an agent would replace them); stage with --no-tools",
            )
        stage_legacy_session(
            found.tree,
            store,
            workspace=workspace,
            profile=profile,
            tools=catalog.tools,
            expected_identity=found.session_id,
            agent=catalog.agent,
        )
    finally:
        catalog.close()


def _system_state(tree: Path) -> bool:
    """Whether the tree's active branch carries a system message (prompt
    sections or tool declarations the ordinary loop recorded). With an
    agent the durable generation plans the agent's sections and tools
    against that replay and would remove what the branch holds (DE44l
    limit: a DE44h blocker)."""
    from .native.agent.messages import AgentSystemMessage
    from .native.session_tree import MessageEntry, NativeSessionTree

    branch = NativeSessionTree.open(tree, persist=False).get_branch()
    return any(
        isinstance(entry, MessageEntry)
        and isinstance(entry.message, AgentSystemMessage)
        for entry in branch
    )


def _refusal(error: Exception) -> MigrationRefused | None:
    """DE41's refusal as a fixed code; its messages hold no paths."""
    from .native.session_migration import LegacyMigrationError
    from .native.session_routes import RouteRecoveryRequired, SessionMigrated
    from .native.session_writer_fence import LegacyWriterBusy, WriterFenceUnavailable
    from .product_durable import DurableOrdinaryUnsupported

    if isinstance(error, DurableOrdinaryUnsupported):
        return MigrationRefused("unsupported", str(error))
    if isinstance(error, LegacyWriterBusy):
        return MigrationRefused("busy", str(error))
    if isinstance(error, LegacyMigrationError):
        reason = str(error)
        if reason.startswith(STRICT):
            # The strict reader's detail can quote the tree's records.
            reason = STRICT
        if "in use" in reason:
            return MigrationRefused("busy", reason)
        if reason.startswith("session route needs recovery"):
            return MigrationRefused("recovery_required", reason)
        return MigrationRefused("refused", reason)
    if isinstance(error, RouteRecoveryRequired):
        return MigrationRefused("recovery_required", str(error))
    if isinstance(error, SessionMigrated):
        return MigrationRefused("refused", "session is already migrated")
    if isinstance(error, WriterFenceUnavailable):
        # Its message names the lock directory: a fixed reason instead.
        return MigrationRefused(
            "unavailable", "the native writer lock directory is unavailable"
        )
    return None
