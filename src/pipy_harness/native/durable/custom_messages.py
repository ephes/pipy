"""Extension custom messages as durable records (DE44zf).

An ordinary extension's ``send_message`` delivers a custom message: the
ordinary session appends a ``custom_message`` entry to its tree, which every
later request carries as user context (Pi ``convertToLlm`` maps a ``custom``
message to a user message), and draws it with the extension's message
renderer when it is displayed.

The durable record is one entry of kind ``pipy.custom-message``: its
``model`` is that user message, so the context derivation (``context.py``)
sends it as the ordinary request does without a conversion of its own; its
``data`` keeps what the renderers draw (``customType``, ``display``,
``details``). The completed projection shows it as a display at its place,
never as an agent message, so it starts no turn and no run.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage

from .canonical_codec import CanonicalCodecError, decode_canonical, encode_canonical

CUSTOM_MESSAGE_KIND = "pipy.custom-message"


@dataclass(frozen=True, slots=True)
class CustomMessageRecord:
    """One stored custom message: what the request sends (``content``) and
    what its renderer is given (Pi's ``CustomMessage`` fields)."""

    custom_type: str
    content: str
    display: bool
    details: object | None = None

    def payload(self) -> dict[str, object]:
        """The Pi-shaped payload a message renderer is given."""
        return {
            "customType": self.custom_type,
            "content": self.content,
            "display": self.display,
            "details": self.details,
        }


def custom_message_entry(record: CustomMessageRecord) -> dict[str, Any]:
    """The entry draft of ``record``: its user message and its data."""
    message = AgentUserMessage(ProductContent(record.content))
    data: dict[str, Any] = {
        "customType": record.custom_type,
        "display": record.display,
    }
    if record.details is not None:
        data["details"] = record.details
    return {
        "kind": CUSTOM_MESSAGE_KIND,
        "model": [encode_canonical(message)],
        "data": data,
    }


def custom_message_record(tree: Mapping[str, Any]) -> CustomMessageRecord | None:
    """The record an entry tree stores, ``None`` for another kind; a
    malformed one raises ``ValueError``."""
    if tree.get("kind") != CUSTOM_MESSAGE_KIND:
        return None
    model, data = tree.get("model"), tree.get("data")
    if (
        type(model) is not list
        or len(model) != 1
        or type(data) is not dict
        or type(data.get("customType")) is not str
        or type(data.get("display")) is not bool
        or not data.keys() <= {"customType", "display", "details"}
        or "head" in tree
        or "edits" in tree
    ):
        raise ValueError("custom message entry is malformed")
    try:
        message = decode_canonical(model[0])
    except (CanonicalCodecError, TypeError) as error:
        raise ValueError("custom message entry is malformed") from error
    if type(message) is not AgentUserMessage or message.images:
        raise ValueError("custom message entry is malformed")
    return CustomMessageRecord(
        data["customType"],
        message.content.value,
        data["display"],
        data.get("details"),
    )


def shown_record(kind: str, data: object) -> CustomMessageRecord | None:
    """The record a completed display shows (its kind and payload, as
    ``completed_values`` projects it), ``None`` for another display."""
    if kind != CUSTOM_MESSAGE_KIND or type(data) is not dict:
        return None
    return CustomMessageRecord(
        data["customType"], data["content"], data["display"], data.get("details")
    )


__all__ = [
    "CUSTOM_MESSAGE_KIND",
    "CustomMessageRecord",
    "custom_message_entry",
    "custom_message_record",
    "shown_record",
]
