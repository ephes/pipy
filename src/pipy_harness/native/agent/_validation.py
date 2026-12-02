"""Small fail-closed validators shared by canonical agent value objects."""

from __future__ import annotations


def require_bool(value: object, field_name: str) -> None:
    if type(value) is not bool:
        raise TypeError(f"{field_name} must be a bool")


def require_non_empty_string(value: object, field_name: str) -> None:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a string")
    if not value:
        raise ValueError(f"{field_name} must not be empty")


def require_non_negative_int(value: object, field_name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{field_name} must be an integer")
    if value < 0:
        raise ValueError(f"{field_name} must not be negative")


def validate_controls(add_tools: object, handoff: object, owner: str) -> None:
    """A tool result's durable controls (DE25b2): ``add_tools`` a tuple of
    non-empty names, ``handoff`` a string or ``None``."""
    if type(add_tools) is not tuple or any(
        type(name) is not str or not name for name in add_tools
    ):
        raise ValueError(f"{owner}.add_tools must be a tuple of non-empty names")
    if handoff is not None and type(handoff) is not str:
        raise ValueError(f"{owner}.handoff must be a string or None")
    # The handoff becomes a user message: bounded as one when accepted, so
    # an oversized one fails the call instead of every settling commit.
    if handoff is not None and len(handoff) > HANDOFF_MAX_LENGTH:
        raise ValueError(f"{owner}.handoff exceeds {HANDOFF_MAX_LENGTH} characters")


# AgentUserMessage.CONTENT_MAX_LENGTH, which a handoff's reset message holds.
HANDOFF_MAX_LENGTH = 256 * 1024
