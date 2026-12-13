"""The operator switch between the legacy and the durable session policy (DE44).

``PIPY_DURABLE_DEFAULT`` is read once when an ordinary entry point constructs
its session selection. ``1`` creates new ordinary sessions as durable stores
(SQLite on disk, Memory when ephemeral); ``0`` creates them with the legacy
executor. Existing identities follow their own binding under either value.
Absent, the released default applies. Any other value is refused before a
file is opened.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

DURABLE_DEFAULT_ENV = "PIPY_DURABLE_DEFAULT"
# The released default since DE44h: new ordinary sessions are durable.
RELEASED_DURABLE_DEFAULT = True


class DurableDefaultInvalid(ValueError):
    """``PIPY_DURABLE_DEFAULT`` holds a value other than ``0`` or ``1``."""


def read_durable_default(environ: Mapping[str, str] | None = None) -> bool:
    """Return whether new ordinary sessions use the durable policy.

    The value is read from ``environ`` (the process environment by default)
    and must be exactly ``0`` or ``1``; an empty or other value raises
    :class:`DurableDefaultInvalid` without echoing it.
    """

    source = os.environ if environ is None else environ
    value = source.get(DURABLE_DEFAULT_ENV)
    if value is None:
        return RELEASED_DURABLE_DEFAULT
    if value == "1":
        return True
    if value == "0":
        return False
    raise DurableDefaultInvalid(f"{DURABLE_DEFAULT_ENV} must be 0 or 1")


__all__ = [
    "DURABLE_DEFAULT_ENV",
    "RELEASED_DURABLE_DEFAULT",
    "DurableDefaultInvalid",
    "read_durable_default",
]
