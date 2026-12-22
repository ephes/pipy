"""Closed diagnostic/failure facts and their deterministic model projection."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

from pipy_harness.native.agent.content import ProductContent, TextContent
from pipy_harness.native.agent.messages import AgentToolResultMessage
from pipy_harness.native.agent.tools import (
    ToolExecutionInterruption,
    ToolExecutionOutcome,
)
from pipy_harness.native.tools.truncate import (
    truncate_head,
    truncate_tail,
)

from .records import safe_integer, shape
from .restart_policy import cut_off_count
from .tool_progress_values import (
    FAILURE_CATEGORIES,
    OUTPUT_BYTES,
    OUTPUT_LINES,
    diagnostics,
)


@dataclass(frozen=True, slots=True)
class OutputLimits:
    """A tool's own output limits (Pi ``ToolRegistration.outputLimits``,
    DE24e2): what the model and a calling tool read of a result's text. An
    unset field keeps the native bound (50 KiB, 2000 lines, the tail).
    Limits may lower the bound, not raise it: the stored-progress and
    diagnostic budgets are sized to it.

    ``pi=True`` asks for Pi's reporting (DE33f): the retained output while
    the tool runs follows these limits (``retain`` defaults to Pi's
    ``head``), only a tail window goes to the environment, the bound is
    Pi's ``boundOutput`` and a cut result gets the ``truncated`` diagnostic
    instead of the ``[tool output truncated]`` notice."""

    max_bytes: int | None = None
    max_lines: int | None = None
    retain: Literal["head", "tail"] | None = None
    pi: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        for value, top in (
            (self.max_bytes, OUTPUT_BYTES),
            (self.max_lines, OUTPUT_LINES),
        ):
            if value is not None and (type(value) is not int or not 0 < value <= top):
                raise ValueError(f"Tool output limits are 1 to {top}")
        if self.retain not in (None, "head", "tail"):
            raise ValueError("Tool output limits retain 'head' or 'tail'")
        if type(self.pi) is not bool:
            raise ValueError("Tool output limits take pi as a bool")

    def tree(self) -> dict[str, Any] | None:
        """The stored limits; ``None`` when they are the native bound."""
        tree: dict[str, Any] = {
            "maxBytes": OUTPUT_BYTES if self.max_bytes is None else self.max_bytes,
            "maxLines": OUTPUT_LINES if self.max_lines is None else self.max_lines,
            "retain": self.retain or ("head" if self.pi else "tail"),
        }
        if self.pi:
            return {**tree, "bound": "pi"}
        return None if tree == DEFAULT_LIMITS else tree


DEFAULT_LIMITS: dict[str, Any] = {
    "maxBytes": OUTPUT_BYTES,
    "maxLines": OUTPUT_LINES,
    "retain": "tail",
}


def check_limits(value: object) -> dict[str, Any]:
    """Stored limits, refused unless ``OutputLimits`` could have made them."""
    tree = cast(
        dict[str, Any], shape(value, {"maxBytes", "maxLines", "retain"}, {"bound"})
    )
    if "bound" in tree and tree["bound"] != "pi":
        raise ValueError("Unsupported durable tool output limits")
    limits = OutputLimits(
        tree["maxBytes"], tree["maxLines"], tree["retain"], pi="bound" in tree
    )
    if limits.tree() != tree:
        raise ValueError("Unsupported durable tool output limits")
    return tree


@dataclass(frozen=True, slots=True)
class Bounded:
    """What a reader sees of a result's text, and whether that cut it."""

    content: str
    truncated: bool
    dropped_bytes: int = 0
    dropped_lines: int = 0


# The built-in tools cut their output to the bound and then append notice lines
# ("Showing lines 1-2000 of N ..."). Without room for those, the tail projection
# would drop the first lines of the page the notice says it shows.
NOTICE_LINES = 4
NOTICE_BYTES = 1024


def exceeds_bound(text: str) -> bool:
    """Whether a result without limits of its own is bounded at all: only past
    the native bound plus the room for a tool's own notice."""
    return truncate_tail(
        text,
        max_bytes=OUTPUT_BYTES + NOTICE_BYTES,
        max_lines=OUTPUT_LINES + NOTICE_LINES,
    ).truncated


def bound_text(text: str, limits: dict[str, Any] | None) -> Bounded:
    """The text a reader sees under ``limits`` (``None``: the native bound);
    Pi's limits bound by Pi's ``boundOutput`` (DE33f)."""
    limits = DEFAULT_LIMITS if limits is None else limits
    if limits.get("bound") == "pi":
        from .tool_output_window import bound_output

        cut = bound_output(
            text, limits["maxBytes"], limits["maxLines"], limits["retain"]
        )
        return Bounded(
            cut.text, cut.dropped_bytes > 0, cut.dropped_bytes, cut.dropped_lines
        )
    window = truncate_head if limits["retain"] == "head" else truncate_tail
    cut_native = window(
        text, max_bytes=limits["maxBytes"], max_lines=limits["maxLines"]
    )
    return Bounded(cut_native.content, cut_native.truncated)


def failure_text(category: object) -> str:
    if type(category) is not str or category not in FAILURE_CATEGORIES:
        raise ValueError("Unsupported durable tool failure")
    return "Tool failed (" + category + ")."


INTERRUPTED_TEXT = "Tool execution interrupted; result is uncertain."


def restart_limit_text(restarts: int) -> str:
    return (
        "Tool execution was interrupted "
        + cut_off_count(restarts)
        + "; it is not run again."
    )


def ending_text(tree: dict[str, Any]) -> str:
    """The same closed cause determines projection and raw terminal failure."""
    if tree["ending"] == "interrupted":
        if tree["recovery"]["reason"] == "restart_limit":
            return restart_limit_text(tree["recovery"]["restarts"])
        return INTERRUPTED_TEXT
    return failure_text(tree["recovery"]["category"])


def ending_error(tree: dict[str, Any]) -> dict[str, Any]:
    """The failed task's error for a failed or interrupted ending."""
    error: dict[str, Any] = {"message": ending_text(tree)}
    if (
        tree["ending"] == "interrupted"
        and tree["recovery"]["reason"] == "restart_limit"
    ):
        # Release 1.5 marks a call the restart limit ended (bridge U01).
        error["detail"] = {"reason": "restart_limit"}
    return error


def check_ending(tree: dict[str, Any], outcome: ToolExecutionOutcome) -> None:
    """Validate the entire cause before any projection or reader acceptance."""
    diagnostics(tree["diagnostics"], harness=True)
    ending, recovery = tree["ending"], tree["recovery"]
    if type(ending) is not str or ending not in ("completed", "failed", "interrupted"):
        raise ValueError("Unsupported durable tool ending")
    if ending == "completed":
        if recovery is not None:
            raise ValueError("Completed output cannot have a failure cause")
        return
    if ending == "interrupted":
        _interrupted(recovery, outcome)
    else:
        cause = shape(recovery, {"reason", "category"})
        if cause["reason"] != "tool_error":
            raise ValueError("Unsupported durable tool failure cause")
        failure_text(cause["category"])
    if (
        not outcome.result.is_error
        or outcome.result.terminate
        or outcome.result.add_tools
        or outcome.result.handoff is not None
        or outcome.cancelled
        or outcome.malformed_arguments
        or outcome.interruption is not ToolExecutionInterruption.SETTLED
    ):
        raise ValueError("Unsupported failed tool controls")


def _interrupted(recovery: object, outcome: ToolExecutionOutcome) -> None:
    cause = shape(recovery, {"reason", "attempts", "restarts"})
    if (
        cause["reason"] not in ("interrupted", "restart_limit")
        or outcome.execution_seconds is not None
    ):
        raise ValueError("Unsupported durable interrupted cause")
    for key in ("attempts", "restarts"):
        if cause[key] is not None and safe_integer(cause[key], positive=False) < 0:
            raise ValueError("Unsupported durable interrupted counter")
    if cause["reason"] == "restart_limit":
        # The limit ends a call only once it was cut off at least once.
        safe_integer(cause["restarts"])


def _projected_blocks(
    message: AgentToolResultMessage, retained: str, suffix: str, head: bool = False
) -> tuple[Any, ...]:
    if not message.blocks:
        return ()
    if head:
        start = 0
    else:
        start = (
            message.content.value.rfind(retained)
            if retained
            else len(message.content.value)
        )
    if start < 0:
        raise ValueError("Invalid durable output projection")
    end, position, seen_text = start + len(retained), 0, False
    result = []
    for block in message.blocks:
        if type(block) is not TextContent:
            result.append(block)
            continue
        if seen_text:
            position += 1
        seen_text = True
        left, right = max(0, start - position), min(len(block.text), end - position)
        # Empty edge blocks can own a retained separator (leading/trailing
        # newline). Dropping them changes the model text even though their
        # own text slice is empty. An entirely empty tail owns no separator.
        if retained and right >= left:
            text = block.text[left:right]
            # A truncated slice keeps its block's signature, as Pi's
            # boundContent spreads the item (P15); the suffix never has one.
            result.append(block if text == block.text else replace(block, text=text))
        position += len(block.text)
    if suffix:
        result.append(TextContent(suffix))
    return tuple(result)


def project_tool_output(
    tree: dict[str, Any], outcome: ToolExecutionOutcome
) -> AgentToolResultMessage:
    """Full fact owns originals; bounded derived text owns only valid signatures."""
    if tree["version"] == 1:
        return outcome.result
    check_ending(tree, outcome)
    notices = [item.render() for item in diagnostics(tree["diagnostics"], harness=True)]
    limits = check_limits(tree["limits"]) if "limits" in tree else None
    tail = bound_text(outcome.result.content.value, limits)
    if tail.truncated and (limits is None or "bound" not in limits):
        # Pi's limits report the cut as the stored ``truncated`` diagnostic.
        notices.insert(0, "[tool output truncated]")
    if tree["ending"] in ("failed", "interrupted"):
        notices.append(ending_text(tree))
    suffix = "<harness>\n" + "\n".join(notices) + "\n</harness>" if notices else ""
    text = tail.content + ("\n" if tail.content and suffix else "") + suffix
    return replace(
        outcome.result,
        content=ProductContent(text),
        blocks=_projected_blocks(
            outcome.result,
            tail.content,
            suffix,
            limits is not None and limits["retain"] == "head",
        ),
    )
