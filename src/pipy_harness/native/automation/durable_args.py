"""Closed, effect-free argument admission for the opt-in durable command."""

from __future__ import annotations

import argparse
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.catalog import THINKING_LEVELS
from pipy_harness.native.durable.product_values import DurableRunSelection

# The explicit operator decisions: each takes ``--task`` and ``--nonce``.
OPERATOR_ACTIONS = ("authorize-retry", "adjudicate-interrupted", "verify-blocked")


class DurableCLIError(ValueError):
    """Only fixed codes cross the process output boundary."""

    def __init__(self, code: str = "invalid_request", *, exit_code: int = 2):
        self.code = code
        self.exit_code = exit_code
        super().__init__("Durable command unavailable: " + code)


class DurableHelp(Exception):
    pass


class _Dispatched(argparse.Action):
    """``migrate`` is no store command: ``parse_migrate_args`` parses it."""

    def __call__(self, *_args: object, **_kwargs: object) -> NoReturn:
        raise DurableCLIError


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's diagnostic contains arbitrary caller values. Never echo it.
        raise DurableCLIError from None

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if status == 0:
            raise DurableHelp
        raise DurableCLIError from None


@dataclass(frozen=True, slots=True)
class DurableCommand:
    action: str
    store: Path
    workspace: Path | None
    provider: str | None
    model: str | None
    thinking: str | None
    no_tools: bool
    format: str
    prompt: str | None
    stdin: bool
    task_id: int | None
    conversation_id: int | None
    nonce: str | None
    restart_limit: float = 5.0
    # ``tui`` / ``rpc --read-only`` (DE43d2): the viewer, without a profile.
    read_only: bool = False
    witness: Path | None = None


def _profile(parser: argparse.ArgumentParser, *, required: bool) -> None:
    parser.add_argument("--provider", required=required)
    parser.add_argument("--model", required=required)
    parser.add_argument("--thinking", choices=tuple(THINKING_LEVELS))
    parser.add_argument("--no-tools", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="pipy durable", allow_abbrev=False)
    subs = parser.add_subparsers(dest="action", required=True)
    for action in (
        "start",
        "resume",
        "inspect",
        "authorize-retry",
        "adjudicate-interrupted",
        "verify-blocked",
        "tui",
        "rpc",
    ):
        sub = subs.add_parser(action, allow_abbrev=False)
        sub.add_argument("--store", required=True)
        sub.add_argument("--restart-limit")
        if action not in ("tui", "rpc"):
            sub.add_argument("--format", choices=("text", "json"), default="text")
        else:
            # DE43d2: open the store through the read-only viewer instead.
            sub.add_argument("--read-only", action="store_true")
        if action == "inspect":
            select = sub.add_mutually_exclusive_group()
            select.add_argument("--task")
            select.add_argument("--conversation")
        else:
            sub.add_argument("--workspace", required=True)
            # ``tui`` and ``rpc`` require a profile unless ``--read-only``
            # (checked in ``parse_args``).
            _profile(
                sub,
                required=action
                not in (
                    "resume",
                    "adjudicate-interrupted",
                    "verify-blocked",
                    "tui",
                    "rpc",
                ),
            )
        if action == "start":
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument("--prompt")
            source.add_argument("--stdin", action="store_true")
        if action == "resume":
            sub.add_argument("--task")
            sub.add_argument("--resolution-nonce", dest="nonce")
        if action == "verify-blocked":
            sub.add_argument("--witness")
        if action in OPERATOR_ACTIONS:
            sub.add_argument("--task", required=True)
            sub.add_argument("--nonce", required=True)
    # Listed for help only: ``durable_main`` dispatches ``migrate`` to
    # ``parse_migrate_args`` (DE44b) before this parser runs.
    subs.add_parser(
        "migrate",
        add_help=False,
        help="stage|validate|activate|reverse a native session "
        "(pipy durable migrate <action> --help)",
    ).add_argument("rest", nargs=argparse.REMAINDER, action=_Dispatched)
    return parser


def _restart_limit(value: str) -> float:
    if value == "Infinity":
        return math.inf
    if (
        re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value)
        is None
    ):
        raise DurableCLIError
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise DurableCLIError from None
    if not math.isfinite(number):
        raise DurableCLIError
    return number


def _id(value: str | None) -> int | None:
    if value is None:
        return None
    if re.fullmatch("[0-9]{1,16}", value) is None or int(value) > 2**53 - 1:
        raise DurableCLIError
    return int(value)


def input_message(value: str) -> AgentUserMessage:
    if not value:
        raise DurableCLIError
    try:
        return AgentUserMessage(ProductContent(value))
    except (TypeError, ValueError):
        raise DurableCLIError from None


def parse_args(argv: list[str]) -> DurableCommand:
    values = vars(build_parser().parse_args(argv))
    provider, model = values.get("provider"), values.get("model")
    read_only = bool(values.get("read_only"))
    if values["action"] in ("tui", "rpc") and (
        # A viewer runs nothing: a profile or run option would mislead.
        any(
            values.get(name)
            for name in ("provider", "model", "thinking", "no_tools", "restart_limit")
        )
        if read_only
        else provider is None
    ):
        raise DurableCLIError
    if bool(provider) != bool(model) or (
        provider is None and (values.get("thinking") or values.get("no_tools"))
    ):
        raise DurableCLIError
    task, nonce = _id(values.get("task")), values.get("nonce")
    if values["action"] == "resume" and (task is None) != (nonce is None):
        raise DurableCLIError
    if nonce is not None:
        if task is None:
            raise DurableCLIError
        try:
            DurableRunSelection(task, nonce)
        except ValueError:
            raise DurableCLIError from None
    prompt = values.get("prompt")
    if prompt is not None:
        input_message(prompt)
    store = values["store"]
    workspace = values.get("workspace")
    if (
        not store
        or "\0" in store
        or workspace is not None
        and (not workspace or "\0" in workspace)
    ):
        raise DurableCLIError
    witness = values.get("witness")
    if witness is not None and (not witness or "\0" in witness):
        raise DurableCLIError
    return DurableCommand(
        values["action"],
        Path(store),
        None if workspace is None else Path(workspace),
        provider,
        model,
        values.get("thinking"),
        bool(values.get("no_tools")),
        values.get("format", "text"),
        prompt,
        bool(values.get("stdin")),
        task,
        _id(values.get("conversation")),
        nonce,
        _restart_limit(
            "5" if values["restart_limit"] is None else values["restart_limit"]
        ),
        read_only,
        None if witness is None else Path(witness),
    )


# DE44b: ``pipy durable migrate <action>`` over one native session.
MIGRATE_ACTIONS = ("stage", "validate", "activate", "reverse")


@dataclass(frozen=True, slots=True)
class MigrateCommand:
    """One user-invoked DE41 operation; ``session`` is an ID, unique prefix
    or tree path resolved in ``workspace``'s bucket (DE44a)."""

    action: str
    session: str
    workspace: Path
    store: Path | None
    session_dir: Path | None
    format: str
    # ``stage`` only: the execution profile the store binds.
    provider: str | None = None
    model: str | None = None
    thinking: str | None = None
    no_tools: bool = False


def build_migrate_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="pipy durable migrate", allow_abbrev=False)
    subs = parser.add_subparsers(dest="action", required=True)
    for action in MIGRATE_ACTIONS:
        sub = subs.add_parser(action, allow_abbrev=False)
        sub.add_argument("--session", required=True)
        sub.add_argument("--workspace", required=True)
        sub.add_argument("--store")
        sub.add_argument("--session-dir")
        sub.add_argument("--format", choices=("text", "json"), default="text")
        if action == "stage":
            _profile(sub, required=True)
    return parser


def _path_value(value: str | None) -> Path | None:
    if value is None:
        return None
    if not value or "\0" in value:
        raise DurableCLIError
    return Path(value)


def parse_migrate_args(argv: list[str]) -> MigrateCommand:
    values = vars(build_migrate_parser().parse_args(argv))
    session = values["session"]
    if not session.strip() or "\0" in session:
        raise DurableCLIError
    workspace = _path_value(values["workspace"])
    assert workspace is not None
    return MigrateCommand(
        values["action"],
        session,
        workspace,
        _path_value(values.get("store")),
        _path_value(values.get("session_dir")),
        values["format"],
        values.get("provider"),
        values.get("model"),
        values.get("thinking"),
        bool(values.get("no_tools")),
    )
