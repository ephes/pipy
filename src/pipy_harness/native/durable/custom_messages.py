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

A record a run takes as its input (DE44zg: a ``steer`` or ``followUp``
message, a ``triggerTurn`` one) also keeps how it entered (``data.input``:
``"steer"``, ``"followUp"`` or ``"prompt"``): it is placed as the run's
input entry (Pi ``appendInput`` under the application kind), so the
projections read it as the run's user message.

A command's ``ctx.append_entry`` (DE44zi) is an entry of kind
``pipy.custom-entry``: Pi's ``custom`` entry (``customType`` and optional
``data``), display-only (no model message), so no request carries it, as
the ordinary tree's ``custom`` entry; the completed view lists it as a
display and the terminal draws it with the extension's entry renderer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage

from .canonical_codec import CanonicalCodecError, decode_canonical, encode_canonical

CUSTOM_MESSAGE_KIND = "pipy.custom-message"
CUSTOM_ENTRY_KIND = "pipy.custom-entry"
# How a record that is a run's input entered it (DE44zg).
INPUT_MODES = frozenset({"steer", "followUp", "prompt"})


@dataclass(frozen=True, slots=True)
class CustomMessageRecord:
    """One stored custom message: what the request sends (``content``) and
    what its renderer is given (Pi's ``CustomMessage`` fields)."""

    custom_type: str
    content: str
    display: bool
    details: object | None = None
    # ``None``: next-turn context (DE44zf); else the run input it is (DE44zg).
    input: str | None = None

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
    entry = input_entry_of(record)
    return {
        "kind": entry["kind"],
        "model": [encode_canonical(custom_user_message(record))],
        "data": entry["data"],
    }


def custom_user_message(record: CustomMessageRecord) -> AgentUserMessage:
    """The user message the ordinary ``convertToLlm`` makes of ``record``."""
    return AgentUserMessage(ProductContent(record.content))


def input_entry_of(record: CustomMessageRecord) -> dict[str, Any]:
    """The application kind and data ``record`` is placed under (Pi
    ``InputEntry``), without its model message."""
    data: dict[str, Any] = {
        "customType": record.custom_type,
        "display": record.display,
    }
    if record.details is not None:
        data["details"] = record.details
    if record.input is not None:
        data["input"] = record.input
    return {"kind": CUSTOM_MESSAGE_KIND, "data": data}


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
        or not data.keys() <= {"customType", "display", "details", "input"}
        or ("input" in data and data["input"] not in INPUT_MODES)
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
        data.get("input"),
    )


def shown_record(kind: str, data: object) -> CustomMessageRecord | None:
    """The record a completed display shows (its kind and payload, as
    ``completed_values`` projects it), ``None`` for another display."""
    if kind != CUSTOM_MESSAGE_KIND or type(data) is not dict:
        return None
    return CustomMessageRecord(
        data["customType"], data["content"], data["display"], data.get("details")
    )


@dataclass(frozen=True, slots=True)
class CustomEntryRecord:
    """One stored ``ctx.append_entry`` (DE44zi): Pi's ``custom`` entry."""

    custom_type: str
    data: object | None = None

    def payload(self) -> dict[str, Any]:
        """The display data the entry stores (``data`` only when given)."""
        value: dict[str, Any] = {"customType": self.custom_type}
        if self.data is not None:
            value["data"] = self.data
        return value


def custom_entry_draft(record: CustomEntryRecord) -> dict[str, Any]:
    """The display-only entry draft of ``record`` (no model message)."""
    return {"kind": CUSTOM_ENTRY_KIND, "data": record.payload()}


def custom_entry_record(kind: object, data: object) -> CustomEntryRecord | None:
    """The record a display of ``kind`` with ``data`` stores, ``None`` for
    another kind; a malformed one raises ``ValueError``."""
    if kind != CUSTOM_ENTRY_KIND:
        return None
    if (
        type(data) is not dict
        or type(data.get("customType")) is not str
        or not data.keys() <= {"customType", "data"}
        or ("data" in data and data["data"] is None)
    ):
        raise ValueError("custom entry is malformed")
    return CustomEntryRecord(data["customType"], data.get("data"))


def custom_entry_row(tree: Mapping[str, Any]) -> bool:
    """Whether an entry tree is a well-formed ``pipy.custom-entry``: its
    kind and data, nothing else (no model message, head or task owner)."""
    if tree.get("kind") != CUSTOM_ENTRY_KIND or "data" not in tree:
        return False
    if not set(tree) <= {"id", "conversationId", "kind", "data"}:
        return False
    try:
        custom_entry_record(CUSTOM_ENTRY_KIND, tree["data"])
    except ValueError:
        return False
    return True


__all__ = [
    "CUSTOM_ENTRY_KIND",
    "CUSTOM_MESSAGE_KIND",
    "CustomEntryRecord",
    "INPUT_MODES",
    "CustomMessageRecord",
    "custom_entry_draft",
    "custom_entry_record",
    "custom_entry_row",
    "custom_message_entry",
    "custom_message_record",
    "custom_user_message",
    "input_entry_of",
    "shown_record",
]
