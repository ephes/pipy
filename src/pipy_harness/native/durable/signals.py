"""Typed JSON values delivered to a live task from outside (Pi 1.6 signals).

Adapted from Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``src/signals.ts``, MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A task sleeps on signal keys (``{"status": "sleeping", "signals": [...]}``)
without an invocation. ``tx.signal(task_id, token, key, value)`` stores the
value in the task's memos; the first listed key that holds a value no wake
used ends the sleep. A key serves one wait: its value is then consumed, or
the key expired because the sleep's ``until`` came first.

The functions here decide on plain record trees; the transaction, the
scheduler and the wake projection apply what they return.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, cast

from pipy_harness.native.tools.pi_schema import pi_schema_errors

from .codec import OwnedJson

Tree = dict[str, Any]
Memos = Mapping[str, Any]
SignalResult = Literal["delivered", "duplicate", "invalid", "closed", "not_found"]


@dataclass(frozen=True, slots=True)
class SignalState:
    """A key's state: the value delivered under it, or ``expired``."""

    kind: Literal["value", "expired"]
    value: Any = None


@dataclass(frozen=True, slots=True, eq=False)
class SignalToken:
    """A signal kind, built by :func:`define_signal`."""

    name: str
    version: int
    schema: Mapping[str, Any] = field(repr=False)
    migrate: Callable[[Any, int], object] | None = field(repr=False)

    def key(self, key: str) -> dict[str, str]:
        """The key of one wait, for a sleep's ``signals``."""
        if type(key) is not str or not key:
            raise TypeError(f"Signal {self.name} key must be non-empty")
        return {"signal": self.name, "key": key}

    def accepts(self, value: object) -> bool:
        try:
            return not pi_schema_errors(self.schema, value)
        except RecursionError:
            return False


def define_signal(
    name: str,
    version: int,
    schema: Mapping[str, Any],
    *,
    migrate: Callable[[Any, int], object] | None = None,
) -> SignalToken:
    """Define a signal kind: a unique name without ``/``, a positive integer
    version of the value's shape and the JSON schema deliveries must match.
    ``migrate(value, from_version)`` brings a value stored by an older
    version to the current shape."""
    if type(name) is not str or not name or "/" in name:
        raise TypeError(f'Signal name {name!r} must be non-empty, without "/"')
    if type(version) is not int or version < 1:
        raise TypeError(f"Signal {name} version must be a positive integer")
    if not isinstance(schema, Mapping):
        raise TypeError(f"Signal {name} schema must be a JSON schema object")
    if migrate is not None and not callable(migrate):
        raise TypeError(f"Signal {name} migrate must be callable")
    # Its own strict JSON copy: a later change of the caller's has no effect.
    owned = cast(Tree, OwnedJson(dict(schema)).thaw())
    return SignalToken(name, version, MappingProxyType(owned), migrate)


def _settled(kind: str, status: str, *required: str) -> Tree:
    number, string = {"type": "integer"}, {"type": "string"}
    notify = {
        "type": "object",
        "properties": {"taskId": number, "key": string},
        "required": ["taskId", "key"],
    }
    return {
        "type": "object",
        "properties": {
            "id": number,
            "conversationId": number,
            "requestId": string,
            "notify": notify,
            "type": {"const": kind},
            "status": {"const": status},
            "entry": number,
            "answer": number,
            "reason": string,
        },
        "required": ["id", "conversationId", "type", "status", *required],
    }


# Built in: delivered to a submission's ``notify`` when it settles, in the
# settling commit. The value is the settled record; the schema checks each
# variant's fields, so no other delivery takes the key with something else.
SUBMISSION_SETTLED = define_signal(
    "pi.submission-settled",
    1,
    {
        "anyOf": [
            _settled("input", "done", "entry", "answer"),
            _settled("write", "done", "entry"),
            _settled("continue", "done", "answer"),
            _settled("input", "unanswered", "reason"),
            _settled("write", "unanswered", "reason"),
            _settled("continue", "unanswered", "reason"),
        ]
    },
)


def _memo_name(signal: str, key: str) -> str:
    """The memo holding a key's state. Signal names have no ``/``, so the
    names never collide."""
    return f"pi.signal.{signal}/{key}"


def _listed(state: Tree) -> list[tuple[Tree, str]]:
    return [
        (each, _memo_name(each["signal"], each["key"]))
        for each in state.get("signals", ())
    ]


def deliver(
    row: Tree | None, token: SignalToken, key: object, value: object, now: float
) -> tuple[SignalResult, Tree | None]:
    """Decide a delivery to the task ``row``: the result, and the record to
    write when it changes. ``delivered`` means durably accepted, not
    necessarily consumed."""
    if type(token) is not SignalToken:
        raise TypeError("Expected a signal from define_signal()")
    if row is None:
        return "not_found", None
    state = row["state"]
    if state["status"] in ("terminal", "completing") or row["abortRequested"]:
        return "closed", None
    # Values come from outside: the trust boundary of the signal's schema.
    try:
        owned = OwnedJson(value).thaw()
    except Exception:  # noqa: BLE001 - whatever is not strict JSON
        return "invalid", None
    if type(key) is not str or not key or not token.accepts(owned):
        return "invalid", None
    name = _memo_name(token.name, key)
    memos = row.get("memos", {})
    if name in memos:
        return ("closed" if "expired" in memos[name] else "duplicate"), None
    # Unlike Pi, not once another key holds a value: that sleep ended with a
    # signal, not at its deadline, and a later sleep may wait for this key.
    if (
        state["status"] == "sleeping"
        and state.get("until", now + 1) <= now
        and any(listed == name for _, listed in _listed(state))
        and _ready_key(state, memos) is None
    ):
        return "closed", {**row, "memos": {**memos, name: {"expired": True}}}
    memo = {"version": token.version, "value": owned}
    return "delivered", {**row, "memos": {**memos, name: memo}}


def read_signal(memos: Memos, token: SignalToken, key: str) -> SignalState | None:
    """A key's state in ``memos``, its value migrated to the token's version;
    ``None`` while nothing came."""
    if type(token) is not SignalToken:
        raise TypeError("Expected a signal from define_signal()")
    stored = memos.get(_memo_name(token.name, key))
    if stored is None:
        return None
    if "expired" in stored:
        return SignalState("expired")
    version, value = stored["version"], OwnedJson(stored["value"]).thaw()
    if version == token.version:
        return SignalState("value", value)
    if version > token.version:
        raise ValueError(
            f"Signal {token.name} value has version {version}, "
            f"newer than {token.version}"
        )
    if token.migrate is None:
        raise ValueError(f"Signal {token.name} has no migration from version {version}")
    try:
        migrated = OwnedJson(token.migrate(value, version)).thaw()
        valid = token.accepts(migrated)
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError(
            f"Signal {token.name} migration from version {version} failed: {error}"
        ) from error
    if not valid:
        raise ValueError(
            f"Signal {token.name} migration from version {version} "
            "returned an invalid value"
        )
    return SignalState("value", migrated)


def check_sleep(state: Tree, memos: Memos, task_id: int) -> None:
    """Refuse a sleep that waits for nothing, or on a key that already served
    a wait."""
    if "until" not in state and not state.get("signals"):
        raise ValueError(f"Task {task_id} cannot sleep without until or signals")
    for each, name in _listed(state):
        stored = memos.get(name, {})
        used = "it expired" if "expired" in stored else "it already woke a wait"
        if "expired" in stored or "consumed" in stored:
            raise ValueError(
                f"Task {task_id} cannot sleep on signal {each['signal']} "
                f"key {each['key']}: {used}"
            )


def _ready_key(state: Tree, memos: Memos) -> tuple[Tree, str] | None:
    """The first listed key holding a value no wake used."""
    for each, name in _listed(state):
        stored = memos.get(name)
        if stored is not None and not stored.keys() & {"expired", "consumed"}:
            return each, name
    return None


def expired(state: Tree, now: float) -> bool:
    """Whether a wait's own deadline came. Only a parked timed script has one
    (``tool_parks``); Pi creates a deadline task and waits for it."""
    return "until" in state and bool(state["until"] <= now)


def asleep(row: Tree, now: float) -> bool:
    """A sleeping record that cannot wake yet: no abort mark, no listed key
    with an unused value, ``until`` not reached."""
    state = row["state"]
    return (
        state["status"] == "sleeping"
        and not row["abortRequested"]
        and _ready_key(state, row.get("memos", {})) is None
        and ("until" not in state or bool(state["until"] > now))
    )


def sleep_wake(state: Tree, memos: Memos, now: float) -> tuple[Tree, Tree] | None:
    """The wake of a sleep that can wake now, and the memos its reservation
    writes: the first ready key, consumed; else the deadline, with every
    listed key that holds nothing expired."""
    ready = _ready_key(state, memos)
    if ready is not None:
        each, name = ready
        wake = {"reason": "signal", "signal": each["signal"], "key": each["key"]}
        return wake, {name: {**memos[name], "consumed": True}}
    if "until" not in state or state["until"] > now:
        return None
    if not state.get("signals"):
        return {"reason": "time"}, {}
    expired = {
        name: {"expired": True} for _, name in _listed(state) if name not in memos
    }
    return {"reason": "expired"}, expired


__all__ = [
    "SUBMISSION_SETTLED",
    "SignalResult",
    "SignalState",
    "SignalToken",
    "define_signal",
]
