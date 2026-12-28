"""Closed DE08 tool intents and full-content receipts, without live registrations."""

from __future__ import annotations

from copy import copy
from datetime import datetime
from typing import Any, NoReturn, cast

from pipy_harness.native.agent.messages import AgentToolCall, AgentToolResultMessage
from pipy_harness.native.agent.tools import ToolExecutionOutcome
from pipy_harness.native.tools.base import ToolDefinition

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .generation_tasks import (
    any_tool_input,
    frame_version,
    generation_row,
)
from .records import shape
from .tool_output_values import check_ending, exceeds_bound, project_tool_output

Tree = dict[str, Any]


class DurableToolError(ValueError):
    """Fixed diagnostics: scheduler persists exception text."""


def refuse() -> NoReturn:
    raise DurableToolError("Durable tool execution is incompatible") from None


def _model_declaration(value: object) -> OwnedJson:
    """Compare a complete supported declaration in the codec's schema-list form."""
    if type(value) is not ToolDefinition:
        refuse()
    # Encode first: unsupported metadata/hooks must not disappear in projection.
    return OwnedJson(encode_canonical(decode_canonical(encode_canonical(value))))


def described(
    definition: ToolDefinition, description: str, schema_mode: str | None = None
) -> ToolDefinition:
    """``definition`` with another description (and, given, schema mode),
    its schemas as they are: a decoded declaration holds them in the
    codec's form, which a validating copy would refuse."""
    shown = copy(definition)
    object.__setattr__(shown, "description", description)
    if schema_mode is not None:
        object.__setattr__(shown, "schema_mode", schema_mode)
    return shown


def oversized(offered: ToolDefinition) -> bool:
    """``offered`` is the foreign copy the ordinary loadout declares a
    description over the strict cap as (``tool_capabilities._redescribed``):
    its calls are checked in the registered mode (DE44zb)."""
    return (
        offered.schema_mode == "foreign"
        and len(offered.description) > ToolDefinition.DESCRIPTION_MAX_LENGTH
    )


def _presented(*rows: Tree | None) -> bool:
    """Whether a support row among ``rows`` was bound ``presented``: the
    run's saved row (its requests were presented) or the live one (the
    generation presents the run's next requests, DE44zj)."""
    return any(row is not None and row.get("presented") is True for row in rows)


def same_mode(intended: object, offered: ToolDefinition, *rows: Tree | None) -> bool:
    """Whether a call's intent (its registered schema mode ``intended``)
    matches the ``offered`` declaration: the same mode, or the foreign copy
    of a description presented past the cap when one of ``rows`` was bound
    ``presented`` (DE44zj)."""
    return intended == offered.schema_mode or (oversized(offered) and _presented(*rows))


def unpresented(offered: ToolDefinition, own: object) -> ToolDefinition:
    """``offered`` with ``own``'s description when the two may differ only by
    the description the ordinary loadout presents in a round (DE44zj): the
    same schema mode, or the foreign copy an oversized description is
    declared as; else ``offered`` (also when ``own`` is no definition)."""
    if not isinstance(own, ToolDefinition) or (
        offered.description,
        offered.schema_mode,
    ) == (
        own.description,
        own.schema_mode,
    ):
        return offered
    if offered.schema_mode != own.schema_mode and not oversized(offered):
        return offered
    return described(offered, own.description, own.schema_mode)


def declares_alike(
    offered: ToolDefinition, row: Tree, live: Tree | None = None
) -> bool:
    """``offered`` declares the tool a support ``row`` advertises, a round's
    presented description aside when ``row`` or the ``live`` row of the
    same tool was bound ``presented`` (DE44zj, :func:`unpresented`)."""
    advertised = decode_canonical(row["advertised"])
    if _presented(row, live):
        offered = unpresented(offered, advertised)
    return _model_declaration(offered) == _model_declaration(advertised)


def same_tool(offered: ToolDefinition, row: Tree) -> bool:
    """``offered`` declares the tool a support ``row`` advertises but for a
    presented description (and its oversized foreign copy): the same name,
    schemas and annotations (DE44zj)."""
    advertised = decode_canonical(row["advertised"])
    return _model_declaration(unpresented(offered, advertised)) == _model_declaration(
        advertised
    )


def declaration(value: object) -> Tree:
    try:
        result = shape(
            value,
            {
                "implementation",
                "revision",
                "schema",
                "schema_mode",
                "output_schema",
                "execution_mode",
                "replay",
            },
        )
        if any(
            type(result[k]) is not str or not result[k]
            for k in ("implementation", "revision")
        ):
            refuse()
        if (
            result["replay"] not in ("safe", "unsafe")
            or type(result["replay"]) is not str
        ):
            refuse()
        if (
            result["schema_mode"] not in ("strict", "foreign")
            or type(result["schema"]) is not dict
        ):
            refuse()
        if (
            result["output_schema"] is not None
            and type(result["output_schema"]) is not dict
        ):
            refuse()
        if result["execution_mode"] not in (None, "parallel", "sequential"):
            refuse()
        return cast(Tree, OwnedJson(result).thaw())
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        refuse()


def intent(value: object) -> Tree:
    try:
        result = shape(
            value, {"call", "key", "definition", "arguments", "workspace"}, {"tool"}
        )
        call = any_tool_input(result["call"])
        if "tool" in result:
            # The tool of a pending namespace the call resolved to.
            prefix = f"{call['namespace']}__"
            if type(result["tool"]) is not str or not result["tool"].startswith(prefix):
                refuse()
        if (
            type(result["key"]) is not str
            or not result["key"]
            or type(result["workspace"]) is not str
            or not result["workspace"]
        ):
            refuse()
        if type(result["arguments"]) is not dict:
            refuse()
        declaration(result["definition"])
        return cast(Tree, OwnedJson(result).thaw())
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        refuse()


def _settle_frame(value: Tree) -> None:
    if "failure" in value:
        from .verified_failure import verified_frame

        verified_frame(value)
    else:
        shape(value, {"phase", "version", "key"})
        if type(value["key"]) is not str or not value["key"]:
            refuse()


def checkpoint(value: object) -> Tree:
    try:
        result = OwnedJson(value).thaw()
        if result == {"phase": "call"}:
            return result
        if (
            type(result) is not dict
            or result.get("version") != 1
            or type(result.get("version")) is not int
        ):
            refuse()
        phase = result.get("phase")
        if phase in ("execute", "parked"):
            # ``wake`` only on ``execute``: a run after a park (Pi 1.6).
            wake = {"wake"} if phase == "execute" else set()
            shape(
                result,
                {"phase", "version", "intent"},
                {"saved", "startedAt"} | wake,
            )
            intent(result["intent"])
        elif phase == "blocked":
            unresolved = result.get("intent") is None
            shape(
                result,
                {"phase", "version", "intent", "reason"}
                | ({"call"} if unresolved else set()),
            )
            if unresolved:
                any_tool_input(result["call"])
                if result["reason"] != "incompatible":
                    refuse()
            else:
                intent(result["intent"])
            if result["reason"] not in (
                "uncertain",
                "incompatible",
                "invalid_result",
            ):
                refuse()
        elif phase == "settle":
            _settle_frame(result)
        else:
            refuse()
        return result
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        refuse()


def native_tool_output(
    outcome: ToolExecutionOutcome,
    completed: datetime,
    *,
    diagnostics: list[Tree] | None = None,
    failure: str | None = None,
    interrupted: Tree | None = None,
    limits: Tree | None = None,
    rejection: Tree | None = None,
    ended: Tree | None = None,
) -> Tree:
    """The stored output of ``outcome``. ``rejection`` (a nested call's
    argument refusal or call-phase rejection) and ``ended`` (a nested call
    the Harness ended without a receipt) record the Harness's reason,
    ``{"code", "message"}``, beside the result for a calling codemode
    script (DE37 decision 6); the model never reads them."""
    tree: Tree = {
        "version": 1,
        "outcome": encode_canonical(outcome),
        "completedAt": encode_canonical(completed),
    }
    if failure is not None and interrupted is not None:
        refuse()
    # Text beyond the output bound (a hook's, or the tool's own) is stored
    # whole as version 2, whose projection bounds it: Pi bounds every result
    # after the hooks (DE24d). A tool's own output limits are stored with
    # it, so the bound holds without the registration (DE24e2).
    if (
        diagnostics
        or failure is not None
        or interrupted is not None
        or limits is not None
        or rejection is not None
        or ended is not None
        or exceeds_bound(outcome.result.content.value)
    ):
        tree.update(
            version=2,
            ending="completed" if failure is None else "failed",
            diagnostics=[] if diagnostics is None else diagnostics,
            recovery=None
            if failure is None
            else {"reason": "tool_error", "category": failure},
        )
        if interrupted is not None:
            tree.update(ending="interrupted", recovery=interrupted)
        if limits is not None:
            tree["limits"] = limits
        for name, cause in (("rejection", rejection), ("ended", ended)):
            if cause is not None:
                tree[name] = cause
    return read_native_tool_output(tree)[0]


# The codes of the Harness's reasons a stored output may record (DE37b).
HARNESS_CAUSES = {
    "rejection": frozenset(
        ("blocked", "tool_unavailable", "invalid_arguments", "invalid_park")
    ),
    "ended": frozenset(("aborted", "interrupted", "abandoned")),
}


def _check_cause(tree: Tree) -> None:
    for name, codes in HARNESS_CAUSES.items():
        if name in tree:
            cause = shape(tree[name], {"code", "message"})
            if cause["code"] not in codes or type(cause["message"]) is not str:
                refuse()
    if "rejection" in tree and "ended" in tree:
        refuse()


def read_native_tool_output(value: object) -> tuple[Tree, ToolExecutionOutcome]:
    try:
        tree = cast(Tree, OwnedJson(value).thaw())
        if type(tree.get("version")) is not int or tree["version"] not in (1, 2):
            refuse()
        shape(
            tree,
            {"version", "outcome", "completedAt"}
            | (
                {"ending", "diagnostics", "recovery"} if tree["version"] == 2 else set()
            ),
            {"limits", *HARNESS_CAUSES} if tree["version"] == 2 else set(),
        )
        outcome = decode_canonical(tree["outcome"])
        if (
            type(outcome) is not ToolExecutionOutcome
            or type(decode_canonical(tree["completedAt"])) is not datetime
        ):
            refuse()
        if tree["version"] == 2:
            _check_cause(tree)
            check_ending(tree, outcome)
            project_tool_output(tree, outcome)
        return tree, outcome
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        refuse()


def receipt(value: object) -> tuple[Tree, ToolExecutionOutcome]:
    try:
        tree = cast(Tree, OwnedJson(value).thaw())
        shape(tree, {"version", "intent", "call", "key", "nativeToolOutput"})
        if type(tree["version"]) is not int or tree["version"] not in (1, 2):
            refuse()
        any_tool_input(tree["call"])
        if type(tree["key"]) is not str or not tree["key"]:
            refuse()
        if tree["intent"] is not None:
            final = intent(tree["intent"])
            if final["call"] != tree["call"] or final["key"] != tree["key"]:
                refuse()
        output, outcome = read_native_tool_output(tree["nativeToolOutput"])
        if tree["version"] != output["version"]:
            refuse()
        # An interruption needs its intent; the restart limit can also end a
        # call in its call phase, before any intent exists (R15-2b).
        if (
            output.get("ending") == "interrupted"
            and tree["intent"] is None
            and output["recovery"]["reason"] != "restart_limit"
        ):
            refuse()
        return tree, outcome
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        refuse()


def match_result(message: AgentToolResultMessage, call: AgentToolCall) -> None:
    if (
        message.tool_name != call.tool_name
        or message.provider_correlation_id != call.provider_correlation_id
    ):
        refuse()


def entry_tool_output(value: object) -> tuple[Tree, ToolExecutionOutcome, Tree, str]:
    """Read the one final carrier, without reviving retired task documents.

    New entries retain the actual receipt2 read by settlement. Historical
    fact1 entries keep their old carrier and do not acquire a receipt duty.
    The private receipt/intent is never part of the returned public full fact.
    """
    try:
        if type(value) is not dict:
            refuse()
        if "nativeToolReceipt" in value:
            shape(value, {"nativeToolReceipt"})
            saved, outcome = receipt(value["nativeToolReceipt"])
            if saved["version"] != 2:
                refuse()
            return saved["nativeToolOutput"], outcome, saved["call"], saved["key"]
        full, outcome = read_native_tool_output(value["nativeToolOutput"])
        if full["version"] != 1:
            refuse()
        return full, outcome, value["call"], value["key"]
    except (ValueError, TypeError, KeyError, IndexError):
        refuse()


def blocked_record(record: Tree) -> bool:
    from .generation_tasks import GENERATION_NAME, tool_row

    if record["state"]["status"] not in ("pending", "running"):
        return False
    raw = record["state"]["checkpoint"]
    if type(raw) is not dict or raw.get("phase") != "blocked":
        return False
    if tool_row(record):
        try:
            value = checkpoint(raw)
            call = value["call"] if value["intent"] is None else value["intent"]["call"]
            return bool(call == record["input"])
        except DurableToolError:
            return False
    if generation_row(record):
        from .checkpoint_codec import decode_checkpoint

        try:
            decode_checkpoint(
                raw,
                name=GENERATION_NAME,
                version=frame_version(raw, record["version"]),
                phase="blocked",
                role="provider_outcome",
            )
            return True
        except ValueError:
            return False
    return False


def blocked_transition(current: Tree, state: object) -> bool:
    if type(state) is not dict or state.get("status") != "pending":
        return False
    candidate = {**current, "state": state}
    if not blocked_record(candidate):
        return False
    raw = state["checkpoint"]
    if raw.get("intent") is None and "call" in raw and raw["call"] != current["input"]:
        refuse()
    if (
        "intent" in raw
        and raw["intent"] is not None
        and raw["intent"]["call"] != current["input"]
    ):
        refuse()
    return True
