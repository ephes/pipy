"""The durable product settings document (DE43c5).

One session document, ``pipy.product.settings``, holds the configuration a
host set through the product's ``configure``: the queue modes, the
auto-compaction and auto-retry switches and the thinking level. An absent
field follows the host (the profile and the ``settings`` source). Pi keeps
the same choices in ``pi.agent`` (model, thinking level) and in its
``HarnessSettings``, read at every resolution; here they are durable so a
reopened RPC or SDK process keeps them.

Queue modes are read inside each inbox boundary's commit
(:func:`boundary_modes`); the product reads the document at open, adopts each
committed change before that commit releases the line (:func:`follow`) and
hands the rest to its definitions through getters (:func:`overlay`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from .agent_settings import HarnessSettings, SettingsSource
from .documents import Doc, define_doc
from .product_values import DurableProductError

if TYPE_CHECKING:
    from .inbox import QueueModes
    from .session_core import AsyncTx, CommitPublication, Session
    from .storage import Storage

Tree = dict[str, Any]

SETTINGS: Doc[Tree] = define_doc(
    "pipy.product.settings",
    1,
    "session",
    lambda: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)
QUEUE_MODES = ("all", "one-at-a-time")
# Pi's thinking levels (``ModelThinkingLevel``) plus native ``max``.
THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
# SDK option -> stored field.
FIELDS = {
    "steering_mode": "steeringMode",
    "follow_up_mode": "followUpMode",
    "auto_compaction": "autoCompaction",
    "auto_retry": "autoRetry",
    "thinking": "thinkingLevel",
}


def _valid(name: str, value: object) -> bool:
    if name in ("steeringMode", "followUpMode"):
        return value in QUEUE_MODES and type(value) is str
    if name in ("autoCompaction", "autoRetry"):
        return type(value) is bool
    return type(value) is str and value in THINKING_LEVELS


def change(options: Mapping[str, object]) -> Tree:
    """The stored fields ``options`` set (``None`` keeps one); a bad value
    refuses ``invalid_request``."""
    fields: Tree = {}
    for option, value in options.items():
        if value is None:
            continue
        name = FIELDS[option]
        if not _valid(name, value):
            raise DurableProductError("invalid_request")
        fields[name] = value
    return fields


def checked(value: object) -> Tree:
    """A stored document's value; anything else refuses ``incompatible``."""
    if type(value) is not dict or any(
        name not in FIELDS.values() or not _valid(name, field)
        for name, field in value.items()
    ):
        raise DurableProductError("incompatible")
    return cast(Tree, value)


def stored(storage: Storage) -> Tree:
    """The committed document (empty when none is stored)."""
    from .inspection_read import peek_document

    found = peek_document(storage, SETTINGS, None)  # type: ignore[arg-type]
    return {} if found is None else dict(checked(found["value"]))


async def boundary_modes(tx: AsyncTx, modes: QueueModes) -> QueueModes:
    """The queue modes an inbox boundary uses: the stored ones over the
    host's (read in the boundary's own commit, so every process and every
    recovery uses the committed modes)."""
    from .inspection_read import peek_document

    storage = cast("Storage", tx._core._storage)
    found = peek_document(storage, SETTINGS, None)  # type: ignore[arg-type]
    if found is None:
        return modes
    value = checked(found["value"])
    return cast(
        "QueueModes",
        (
            value.get("steeringMode", modes[0]),
            value.get("followUpMode", modes[1]),
        ),
    )


def overlay(
    source: SettingsSource, values: Callable[[], Tree]
) -> Callable[[], HarnessSettings]:
    """``source`` with the stored ``autoCompaction``/``autoRetry`` over its
    ``compaction.enabled``/``retry.enabled``, read at every call."""

    def current() -> HarnessSettings:
        given = source() if callable(source) else source
        settings = HarnessSettings() if given is None else given
        if type(settings) is not HarnessSettings:
            raise TypeError("Host settings must be HarnessSettings")
        fields = values()
        if "autoCompaction" in fields:
            compaction = {**(settings.compaction or {})}
            compaction["enabled"] = fields["autoCompaction"]
            # The switch is the whole conversation's (Pi's setAutoCompaction):
            # a model override's ``enabled`` no longer decides.
            overrides = compaction.get("modelOverrides")
            if isinstance(overrides, Mapping):
                compaction["modelOverrides"] = {
                    model: (
                        {**override, "enabled": None}
                        if isinstance(override, Mapping)
                        else override
                    )
                    for model, override in overrides.items()
                }
            settings = replace(settings, compaction=compaction)
        if "autoRetry" in fields:
            retry = {**(settings.retry or {})}
            retry["enabled"] = fields["autoRetry"]
            settings = replace(settings, retry=retry)
        return settings

    return current


def follow(
    session: Session, adopt: Callable[[Tree], None], kind: str = SETTINGS.kind
) -> Callable[[], None]:
    """Hand each committed ``kind`` document (the settings by default) to
    ``adopt`` while its commit still holds the line, so no read after the
    commit sees the older value."""
    from .tx import DocumentChanged

    def stored(publication: CommitPublication) -> None:
        for change in publication.changes:
            if (
                type(change) is DocumentChanged
                and change.record.to_tree().get("kind") == kind
            ):
                value = change.value.thaw()
                if type(value) is dict:
                    adopt(dict(value))

    return session._follow_commits(stored)
